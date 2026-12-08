"""LLM plumbing for API automation (design §5.8): JSON-only calls through the
platform model catalogue, token accounting, budget checks and masking of
everything that is sent to the model."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from deeptutor.services.apiauto.engine import mask_obj, mask_text

logger = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    pass


class AiUnavailable(RuntimeError):
    pass


_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_IDCARD = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)")
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_BEARER = re.compile(r"(?i)(bearer|basic|token|access[-_]token|authorization)([\"'\s:=]+)([A-Za-z0-9._\-+/=]{6,})")
_SENSITIVE_KEY = re.compile(r"(?i)^(password|passwd|pwd|secret|client[-_]?secret|token|access[-_]?token|refresh[-_]?token|"
                            r"authorization|cookie|set-cookie|api[-_]?key|x-api-key|private[-_]?key)$")


def mask_for_llm(value: Any, secrets: list[str] | None = None, *, limit: int = 4000) -> Any:
    """Secrets → ***, PII → partial masks, long texts truncated."""
    value = mask_obj(value, secrets or [])

    def scrub(text: str) -> str:
        text = mask_text(text, secrets or [])
        text = _PHONE.sub(r"\1****\2", text)
        text = _IDCARD.sub(r"\1********\2", text)
        text = _EMAIL.sub(r"\1***\2", text)
        text = _BEARER.sub(r"\1\2***", text)
        return text if len(text) <= limit else text[:limit] + "…"

    def walk(v: Any, depth: int = 0) -> Any:
        if depth > 8:
            return "…"
        if isinstance(v, str):
            return scrub(v)
        if isinstance(v, dict):
            out = {}
            for i, (k, x) in enumerate(v.items()):
                if i >= 60:
                    out["…"] = f"{len(v) - 60} more keys"
                    break
                out[k] = "***" if isinstance(k, str) and _SENSITIVE_KEY.match(k) and x not in (None, "") else walk(x, depth + 1)
            return out
        if isinstance(v, list):
            items = [walk(x, depth + 1) for x in v[:5]]
            if len(v) > 5:
                items.append(f"… {len(v) - 5} more items")
            return items
        return v

    return walk(value)


def ai_available() -> bool:
    try:
        from deeptutor.services.llm import get_llm_config

        cfg = get_llm_config()
        return bool(getattr(cfg, "model", None))
    except Exception:  # noqa: BLE001
        return False


def _task_kind(name: str) -> Any:
    try:
        from deeptutor.services.model_selection.tasks import TaskKind

        return TaskKind(name)
    except Exception:  # noqa: BLE001
        return None


def _parse_json(text: str) -> Any:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        from deeptutor.utils.json_parser import parse_json_response

        return parse_json_response(text)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


class TokenMeter:
    """Accumulates tokens of a job and enforces the job + daily budgets."""

    def __init__(self, store: Any, job_budget: int, daily_budget: int) -> None:
        self.store = store
        self.job_budget = int(job_budget)
        self.daily_budget = int(daily_budget)
        self.used = 0
        self.calls = 0
        self.cache_hits = 0

    def daily_used(self) -> int:
        start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        try:
            return int(self.store.api_tokens_since(start))
        except Exception:  # noqa: BLE001
            return 0

    def check(self, estimate: int = 0) -> None:
        if self.used + estimate > self.job_budget:
            raise BudgetExceeded(f"job token budget reached ({self.used}/{self.job_budget})")
        if self.daily_used() + self.used + estimate > self.daily_budget:
            raise BudgetExceeded(f"daily token budget reached ({self.daily_budget})")


async def llm_json(prompt: str, *, system: str, meter: TokenMeter | None, kind: str = "apiauto_generate",
                   max_tokens: int = 4000, temperature: float = 0.2) -> Any:
    """One JSON-object completion. Raises :class:`BudgetExceeded` before the call
    when the estimated cost would exceed the budget."""
    from deeptutor.services.llm import complete
    from deeptutor.services.llm.metrics import TurnUsage, current_usage

    estimate = int((len(prompt) + len(system)) / 2.2) + max_tokens // 2
    if meter is not None:
        meter.check(estimate)
    usage = TurnUsage(source="apiauto")
    token = current_usage.set(usage)
    try:
        task = _task_kind(kind)
        if task is not None:
            from deeptutor.services.model_selection.tasks import task_llm_scope

            with task_llm_scope(task):
                text = await complete(prompt=prompt, system_prompt=system, temperature=temperature, max_tokens=max_tokens,
                                      max_retries=1, response_format={"type": "json_object"})
        else:
            text = await complete(prompt=prompt, system_prompt=system, temperature=temperature, max_tokens=max_tokens,
                                  max_retries=1, response_format={"type": "json_object"})
    except Exception as exc:  # noqa: BLE001
        raise AiUnavailable(f"LLM call failed: {type(exc).__name__}: {exc}"[:500]) from exc
    finally:
        current_usage.reset(token)
    summary = usage.summary() or {}
    used = int(summary.get("total_tokens") or 0) or int((len(prompt) + len(system) + len(text or "")) / 2.2)
    if meter is not None:
        meter.used += used
        meter.calls += 1
    try:
        return _parse_json(text)
    except Exception as exc:  # noqa: BLE001
        raise AiUnavailable(f"model returned invalid JSON: {str(text)[:200]}") from exc


__all__ = ["AiUnavailable", "BudgetExceeded", "TokenMeter", "ai_available", "llm_json", "mask_for_llm"]
