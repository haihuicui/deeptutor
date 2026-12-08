"""Seed a minimal model catalog into the isolated eval runtime home.

The app's LLM/embedding resolution reads
``<DEEPTUTOR_HOME>/data/user/settings/model_catalog.json`` (see
``deeptutor/services/config/model_catalog.py``). We write a catalog whose
profiles point at the OpenAI-compatible endpoint given via the
``DEEPTUTOR_EVAL_*`` environment variables, so both the agents under test
and the DeepEval judge resolve exactly the credentials the operator chose —
without touching the developer's real settings.
"""

from __future__ import annotations

import json
from pathlib import Path

from evals._env import require_env, settings_dir


def build_catalog(creds: dict[str, str]) -> dict:
    def profile(
        profile_id: str,
        model_id: str,
        model: str,
        api_key: str,
        base_url: str,
        binding: str = "openai",
    ) -> dict:
        return {
            "active_profile_id": profile_id,
            "active_model_id": model_id,
            "profiles": [
                {
                    "id": profile_id,
                    "binding": binding,
                    "api_key": api_key,
                    "base_url": base_url,
                    "models": [{"id": model_id, "model": model}],
                }
            ],
        }

    return {
        "version": 1,
        "connections": [],
        "services": {
            "llm": profile(
                "eval-llm",
                "m1",
                creds["model"],
                creds["api_key"],
                creds["base_url"],
                creds.get("binding", "openai"),
            ),
            # Internal "task" calls (titles, summaries) reuse the llm profile.
            "task": {
                "mode": "inherit",
                "active_profile_id": None,
                "active_model_id": None,
                "profiles": [],
            },
            "embedding": profile(
                "eval-emb",
                "e1",
                creds["embedding_model"],
                creds["embedding_api_key"],
                creds["embedding_base_url"],
                creds.get("embedding_binding", "openai"),
            ),
            "search": {"active_profile_id": None, "profiles": []},
            "tts": {"active_profile_id": None, "active_model_id": None, "profiles": []},
            "stt": {"active_profile_id": None, "active_model_id": None, "profiles": []},
            "imagegen": {"active_profile_id": None, "active_model_id": None, "profiles": []},
            "videogen": {"active_profile_id": None, "active_model_id": None, "profiles": []},
        },
    }


def seed_model_catalog() -> Path:
    """Write the eval catalog; returns its path. Idempotent."""
    creds = require_env()
    target_dir = settings_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "model_catalog.json"
    path.write_text(
        json.dumps(build_catalog(creds), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _reset_resolution_caches()
    return path


def _reset_resolution_caches() -> None:
    """Defensively drop any cached path/config resolution.

    Normally unnecessary (the catalog is seeded before the first deeptutor
    import), but cheap insurance when a runner script imports deeptutor
    earlier than intended.
    """
    try:
        from deeptutor.services.path_service import PathService

        PathService.reset_instance()
    except Exception:
        pass
    try:
        from deeptutor.services.llm.config import _LLM_CONFIG_CACHE

        _LLM_CONFIG_CACHE.clear()
    except Exception:
        pass
