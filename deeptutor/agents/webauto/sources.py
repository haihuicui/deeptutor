"""Resolution of the ``web_exploration`` generation source.

One exploration run (``webauto_runs`` row) renders into a prompt-ready
briefing block — the standard seam between the explore and generate phases:
the explore phase persists the record; generate references it like any other
generation source. Kept beside the webauto pipeline so the testcase
``sources.py`` stays untouched (its pipeline skips unknown kinds by design).
"""

from __future__ import annotations

import logging
from typing import Any

from deeptutor.agents.webauto.models import ExplorationRecord

logger = logging.getLogger(__name__)

_EXPLORATION_BRIEFING_MAX_CHARS = 24_000


def render_exploration_source(payload: Any, *, zh: bool = False) -> str:
    """Render an exploration run as a briefing block.

    ``payload`` is a run id (str) or ``{"run_id": ...}``. Unknown or failed
    runs resolve to "" (skipped with a log — a deleted run must not take
    down the whole generation run).
    """
    if isinstance(payload, dict):
        run_id = str(payload.get("run_id") or payload.get("id") or "").strip()
    else:
        run_id = str(payload or "").strip()
    if not run_id:
        return ""
    try:
        from deeptutor.services.webauto import get_webauto_store

        run = get_webauto_store().get_run(run_id)
        if run is None:
            logger.warning("web_exploration source skipped: run not found (%s)", run_id)
            return ""
        record = ExplorationRecord.from_dict(run.get("exploration") or {})
        if not record.pages and not record.flows:
            logger.warning("web_exploration source skipped: run %s has no record", run_id)
            return ""
        heading = "Web 页面探索记录" if zh else "Web exploration record"
        briefing = record.render_briefing(max_chars=_EXPLORATION_BRIEFING_MAX_CHARS)
        return f"## {heading}\n\n{briefing}"
    except Exception as exc:
        logger.warning("web_exploration source resolution failed (%s): %s", run_id, exc)
        return ""


__all__ = ["render_exploration_source"]
