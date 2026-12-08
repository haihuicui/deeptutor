"""DeepEval judge model backed by the project's own configured LLM.

Implements ``DeepEvalBaseLLM`` over any OpenAI-compatible endpoint resolved
through ``deeptutor.services.llm.get_llm_config()`` (i.e. the catalog seeded
by ``evals.settings_seed``). Every metric in this harness is constructed
with ``model=DeepTutorJudgeLLM()``, so no ``deepeval login`` / Confident AI
account / ``OPENAI_API_KEY`` is needed.

Schema contract (deepeval 3.x): metrics call
``model.generate_with_schema(prompt, schema=...)``, whose base
implementation delegates to ``generate(prompt, schema=...)``. When a
pydantic schema is supplied we ask the endpoint for JSON output and append
the schema to the prompt; deepeval falls back to ``trimAndLoadJson`` on the
returned text, so a plain string result is always acceptable.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from deepeval.models.base_model import DeepEvalBaseLLM

logger = logging.getLogger(__name__)


class DeepTutorJudgeLLM(DeepEvalBaseLLM):
    def __init__(self, model: str | None = None):
        # Lazy deeptutor import: this module may be imported before the
        # eval home is seeded; resolution happens at construction time,
        # which is always after conftest/run.py bootstrapping.
        from openai import AsyncOpenAI, OpenAI

        from evals._env import require_env

        creds = require_env()
        model_name = model or creds["judge_model"]
        base_url = creds["base_url"]
        api_key = creds["api_key"]
        try:
            # Preferred: let the app's own resolver settle binding-specific
            # URL/key details against the seeded eval catalog.
            from deeptutor.services.llm.config import get_llm_config

            cfg = get_llm_config()
            base_url = cfg.effective_url or cfg.base_url or base_url
            api_key = cfg.get_api_key() or api_key
            if model is None and cfg.model:
                model_name = creds["judge_model"] or cfg.model
        except Exception as exc:
            logger.debug("judge falling back to env creds: %s", exc)
        self._model_name = model_name
        self._sync = OpenAI(api_key=api_key, base_url=base_url, timeout=300.0)
        self._async = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=300.0)
        super().__init__(model=self._model_name)

    # -- deepeval contract -------------------------------------------------
    def load_model(self) -> Any:
        return self._sync

    def get_model_name(self) -> str:
        return f"deeptutor-judge ({self._model_name})"

    def generate(self, prompt: str, schema: Any = None) -> str:
        return self._complete(self._sync.chat.completions.create, prompt, schema)

    async def a_generate(self, prompt: str, schema: Any = None) -> str:
        return await self._acomplete(prompt, schema)

    # -- helpers -----------------------------------------------------------
    def _messages(self, prompt: str, schema: Any) -> list[dict[str, str]]:
        if schema is None:
            return [{"role": "user", "content": prompt}]
        try:
            schema_doc = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        except Exception:
            schema_doc = str(schema)
        return [
            {
                "role": "user",
                "content": (
                    f"{prompt}\n\nRespond with a single valid JSON object that "
                    f"matches this JSON schema (no prose, no markdown fences):\n{schema_doc}"
                ),
            }
        ]

    def _complete(self, create, prompt: str, schema: Any) -> str:
        kwargs: dict[str, Any] = {
            "model": self._model_name,
            "messages": self._messages(prompt, schema),
            "temperature": 0,
        }
        if schema is not None:
            try:
                resp = create(**kwargs, response_format={"type": "json_object"})
                return resp.choices[0].message.content or ""
            except Exception as exc:  # provider without JSON mode: retry plain
                logger.debug("judge json_object mode unsupported, retrying plain: %s", exc)
        return self._call_with_retry(create, kwargs)

    @staticmethod
    def _call_with_retry(create, kwargs: dict, attempts: int = 2) -> str:
        import time

        from evals.capture import is_transient_llm_error

        for attempt in range(1, attempts + 1):
            try:
                resp = create(**kwargs)
                return resp.choices[0].message.content or ""
            except Exception as exc:
                if not is_transient_llm_error(exc) or attempt == attempts:
                    raise
                logger.warning("judge call transient error, retrying: %s", exc)
                time.sleep(10)
        return ""

    async def _acomplete(self, prompt: str, schema: Any) -> str:
        kwargs: dict[str, Any] = {
            "model": self._model_name,
            "messages": self._messages(prompt, schema),
            "temperature": 0,
        }
        create = self._async.chat.completions.create
        if schema is not None:
            try:
                resp = await create(**kwargs, response_format={"type": "json_object"})
                return resp.choices[0].message.content or ""
            except Exception as exc:
                logger.debug("judge json_object mode unsupported, retrying plain: %s", exc)
        import asyncio

        from evals.capture import is_transient_llm_error

        for attempt in range(1, 3):
            try:
                resp = await create(**kwargs)
                return resp.choices[0].message.content or ""
            except Exception as exc:
                if not is_transient_llm_error(exc) or attempt == 2:
                    raise
                logger.warning("judge async call transient error, retrying: %s", exc)
                await asyncio.sleep(10)
        return ""
