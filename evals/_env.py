"""Environment bootstrap — MUST be imported before any ``deeptutor`` module.

``deeptutor.services.config.loader`` freezes ``PROJECT_ROOT`` from
``DEEPTUTOR_HOME`` at import time, so the runtime home has to be pinned
before the first deeptutor import anywhere in the process. Both
``evals/conftest.py`` (pytest path) and ``evals/run.py`` (CLI path) import
this module first; runners and judges import deeptutor lazily inside
functions for the same reason.

Resolution order for the eval runtime home:
1. ``DEEPTUTOR_EVAL_HOME`` — pin a reusable home (skips KB re-indexing
   between runs; the KB fixture detects an existing index and reuses it).
2. ``<repo>/evals/.eval-home`` — persistent default so repeat local runs
   stay cheap while remaining gitignored.
"""

from __future__ import annotations

import os
from pathlib import Path

EVALS_ROOT = Path(__file__).resolve().parent
REPO_ROOT = EVALS_ROOT.parent

# ---- eval credential / model env vars (documented in README) ----
ENV_API_KEY = "DEEPTUTOR_EVAL_API_KEY"
ENV_BASE_URL = "DEEPTUTOR_EVAL_BASE_URL"
ENV_MODEL = "DEEPTUTOR_EVAL_MODEL"
ENV_EMBEDDING_MODEL = "DEEPTUTOR_EVAL_EMBEDDING_MODEL"
ENV_EMBEDDING_API_KEY = "DEEPTUTOR_EVAL_EMBEDDING_API_KEY"
ENV_EMBEDDING_BASE_URL = "DEEPTUTOR_EVAL_EMBEDDING_BASE_URL"
ENV_JUDGE_MODEL = "DEEPTUTOR_EVAL_JUDGE_MODEL"
ENV_EVAL_HOME = "DEEPTUTOR_EVAL_HOME"
ENV_MAX_ITEMS = "DEEPTUTOR_EVAL_MAX_ITEMS"

DEFAULT_BASE_URL = "https://api.openai.com/v1"

# Name of the knowledge base built from evals/corpus for chat RAG evals.
EVAL_KB_NAME = "eval_kb"


def eval_home() -> Path:
    """Resolve (and pin via env) the isolated DEEPTUTOR_HOME for this run."""
    raw = os.environ.get(ENV_EVAL_HOME)
    home = Path(raw).expanduser() if raw else EVALS_ROOT / ".eval-home"
    home = home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    # The content-workspace service refuses to run unless the default
    # workspace root exists (deeptutor/services/workspace/service.py).
    (home / "data" / "user" / "workspace").mkdir(parents=True, exist_ok=True)
    # This is the single most important line of the harness: everything
    # deeptutor writes from here on lands under the eval home, never in the
    # developer's real data tree.
    os.environ["DEEPTUTOR_HOME"] = str(home)
    return home


def data_root() -> Path:
    """``<eval-home>/data`` — mirrors deeptutor.runtime.home layout."""
    return eval_home() / "data"


def knowledge_bases_root() -> Path:
    return data_root() / "knowledge_bases"


def settings_dir() -> Path:
    return data_root() / "user" / "settings"


def corpus_root() -> Path:
    return EVALS_ROOT / "corpus"


def datasets_root() -> Path:
    return EVALS_ROOT / "datasets"


def reports_root() -> Path:
    root = EVALS_ROOT / "reports"
    root.mkdir(exist_ok=True)
    return root


def recordings_root() -> Path:
    root = EVALS_ROOT / ".recordings"
    root.mkdir(exist_ok=True)
    return root


def require_env() -> dict[str, str]:
    """Return the resolved eval credentials or raise with clear guidance.

    Sources, in priority order:
    1. ``DEEPTUTOR_EVAL_*`` environment variables (explicit, CI-friendly).
    2. The developer's existing catalog at ``<repo>/data/user/settings/
       model_catalog.json`` — read-only convenience fallback so a working
       local DeepTutor install needs zero extra setup. The eval runtime
       still writes only into the isolated eval home.
    """
    missing = [
        name
        for name in (ENV_API_KEY, ENV_MODEL, ENV_EMBEDDING_MODEL)
        if not os.environ.get(name, "").strip()
    ]
    if missing:
        fallback = _creds_from_existing_catalog()
        if fallback is not None:
            return fallback
        raise RuntimeError(
            "Missing required eval environment variables: "
            + ", ".join(missing)
            + ". See evals/README.md — point them at any OpenAI-compatible "
            "endpoint (the same provider the app uses is fine)."
        )
    return {
        "api_key": os.environ[ENV_API_KEY].strip(),
        "base_url": os.environ.get(ENV_BASE_URL, DEFAULT_BASE_URL).strip(),
        "model": os.environ[ENV_MODEL].strip(),
        "binding": "openai",
        "embedding_model": os.environ[ENV_EMBEDDING_MODEL].strip(),
        # Embedding credentials default to the LLM ones (same provider).
        "embedding_api_key": os.environ.get(ENV_EMBEDDING_API_KEY, "").strip()
        or os.environ[ENV_API_KEY].strip(),
        "embedding_base_url": os.environ.get(ENV_EMBEDDING_BASE_URL, "").strip()
        or os.environ.get(ENV_BASE_URL, DEFAULT_BASE_URL).strip(),
        "embedding_binding": "openai",
        "judge_model": os.environ.get(ENV_JUDGE_MODEL, "").strip()
        or os.environ[ENV_MODEL].strip(),
    }


def _creds_from_existing_catalog() -> dict[str, str] | None:
    """Derive eval credentials from the repo's real model catalog (read-only)."""
    import json

    path = REPO_ROOT / "data" / "user" / "settings" / "model_catalog.json"
    if not path.exists():
        return None
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

    def active(service: str) -> tuple[dict, dict] | None:
        svc = catalog.get("services", {}).get(service, {})
        profiles = svc.get("profiles", [])
        profile = next(
            (p for p in profiles if p.get("id") == svc.get("active_profile_id")),
            profiles[0] if profiles else None,
        )
        if not profile:
            return None
        models = profile.get("models", [])
        model = next(
            (m for m in models if m.get("id") == svc.get("active_model_id")),
            models[0] if models else None,
        )
        if not model:
            return None
        return profile, model

    def key_of(profile: dict) -> str:
        raw = profile.get("api_key")
        if isinstance(raw, list):
            return str(raw[0]) if raw else ""
        return str(raw or "")

    llm = active("llm")
    embedding = active("embedding")
    if llm is None or embedding is None:
        return None
    llm_profile, llm_model = llm
    emb_profile, emb_model = embedding
    if not key_of(llm_profile) or not llm_model.get("model"):
        return None
    return {
        "api_key": key_of(llm_profile),
        "base_url": str(llm_profile.get("base_url") or DEFAULT_BASE_URL),
        "model": str(llm_model["model"]),
        "binding": str(llm_profile.get("binding") or "openai"),
        "embedding_model": str(emb_model["model"]),
        "embedding_api_key": key_of(emb_profile) or key_of(llm_profile),
        "embedding_base_url": str(emb_profile.get("base_url") or DEFAULT_BASE_URL),
        "embedding_binding": str(emb_profile.get("binding") or "openai"),
        "judge_model": os.environ.get(ENV_JUDGE_MODEL, "").strip()
        or str(llm_model["model"]),
    }


def max_items() -> int | None:
    raw = os.environ.get(ENV_MAX_ITEMS, "").strip()
    return int(raw) if raw.isdigit() else None
