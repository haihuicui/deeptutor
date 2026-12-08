"""Pytest bootstrap for the eval harness.

IMPORT ORDER IS LOAD-BEARING: ``evals._env.eval_home()`` pins
``DEEPTUTOR_HOME`` to an isolated directory *before* any deeptutor module is
imported anywhere in the process (``deeptutor.services.config.loader``
freezes its PROJECT_ROOT from that variable at import time). Do not add
top-level deeptutor imports to this file or to any module it imports.
"""

from __future__ import annotations

import asyncio
import json
import os

import pytest

# --- must run before any deeptutor import ---------------------------------
from evals import _env

_env.eval_home()
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
# ---------------------------------------------------------------------------


def pytest_configure(config: pytest.Config) -> None:
    # The repo's addopts include --strict-markers; register ours at runtime
    # instead of editing pyproject.toml (zero-intrusion).
    config.addinivalue_line(
        "markers",
        "eval_llm: live-LLM eval test; needs DEEPTUTOR_EVAL_* credentials and network",
    )


def load_dataset(name: str) -> list[dict]:
    path = _env.datasets_root() / name
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    items = list(data["items"])
    limit = _env.max_items()
    return items[:limit] if limit else items


@pytest.fixture(scope="session")
def eval_catalog():
    """Seed the isolated model catalog and smoke-check LLM resolution."""
    try:
        creds = _env.require_env()
    except RuntimeError as exc:
        pytest.skip(str(exc))

    from evals.settings_seed import seed_model_catalog

    catalog_path = seed_model_catalog()

    from deeptutor.services.llm.config import get_llm_config

    cfg = get_llm_config()
    assert cfg.model, f"seeded catalog at {catalog_path} resolved no model"
    return {"path": str(catalog_path), "creds": creds}


@pytest.fixture(scope="session")
def eval_kb(eval_catalog):
    """Build (or reuse) the chat-RAG knowledge base from evals/corpus.

    Indexing runs once per eval home; pin DEEPTUTOR_EVAL_HOME (or keep the
    default evals/.eval-home) to reuse the index across runs. A sentinel
    file marks a completed index so an interrupted run rebuilds.
    """
    kb_root = _env.knowledge_bases_root()
    sentinel = kb_root / _env.EVAL_KB_NAME / ".eval_indexed"
    if sentinel.exists():
        return _env.EVAL_KB_NAME

    corpus_files = sorted(_env.corpus_root().rglob("*.md"))
    if not corpus_files:
        pytest.skip("evals/corpus holds no markdown documents")

    async def _build() -> int:
        from deeptutor.knowledge.add_documents import add_documents
        from deeptutor.knowledge.manager import KnowledgeBaseManager

        kb_root.mkdir(parents=True, exist_ok=True)
        (kb_root / _env.EVAL_KB_NAME).mkdir(parents=True, exist_ok=True)
        manager = KnowledgeBaseManager(base_dir=str(kb_root))
        if _env.EVAL_KB_NAME not in manager.config.get("knowledge_bases", {}):
            manager.register_knowledge_base(
                _env.EVAL_KB_NAME, description="DeepEval chat-RAG corpus"
            )
        return await add_documents(
            _env.EVAL_KB_NAME,
            [str(p) for p in corpus_files],
            base_dir=str(kb_root),
        )

    try:
        indexed = asyncio.run(_build())
    except Exception as exc:
        pytest.skip(
            "KB indexing failed (check DEEPTUTOR_EVAL_EMBEDDING_MODEL / "
            f"embedding endpoint reachability): {exc}"
        )
    if indexed <= 0:
        pytest.skip(f"KB indexing indexed {indexed} document(s)")
    sentinel.touch()
    return _env.EVAL_KB_NAME
