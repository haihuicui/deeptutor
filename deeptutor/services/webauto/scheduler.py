"""Scheduled suite runs (定时巡检) — S3.

Runs only on the elected background leader (started from the same
``BackgroundLeaderSupervisor`` callbacks as the built-in cron service), so a
multi-worker deployment never double-fires a suite.

Every tick (30 s) it discovers the per-user web-automation databases under the
runtime data root, fires suites whose ``next_run_at`` has passed, and computes
the following fire time with ``croniter`` (server local time). It also purges
expired artefacts once an hour.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import os
from pathlib import Path
import time
from typing import Any

logger = logging.getLogger(__name__)

_TICK_S = 30
_SKIP_DIRS = {"knowledge_bases", "parse_cache", "node_modules", ".git", "artifacts", "sandbox", "workspaces", "runner"}


def next_fire_time(expr: str, base: float | None = None) -> float | None:
    """Next fire epoch for a 5-field cron expression (None when invalid)."""
    expr = (expr or "").strip()
    if not expr:
        return None
    try:
        from croniter import croniter

        start = datetime.fromtimestamp(base or time.time())
        return croniter(expr, start).get_next(datetime).timestamp()
    except Exception:
        return None


def validate_cron(expr: str) -> bool:
    return next_fire_time(expr) is not None


def discover_databases(data_root: Path, max_depth: int = 6) -> list[Path]:
    found: list[Path] = []
    data_root = Path(data_root)
    base_depth = len(data_root.parts)
    for current, dirs, files in os.walk(data_root):
        depth = len(Path(current).parts) - base_depth
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and depth < max_depth]
        if Path(current).name == "webauto" and "webauto.db" in files:
            found.append(Path(current) / "webauto.db")
    return found


class SuiteScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task[Any] | None = None
        self._last_purge = 0.0

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._recover()
        self._task = asyncio.create_task(self._loop(), name="webauto-scheduler")
        logger.info("[webauto] suite scheduler started")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    def _stores(self) -> list[Any]:
        from deeptutor.runtime.home import get_runtime_data_root
        from deeptutor.services.webauto.store import get_store_for_path

        return [get_store_for_path(db) for db in discover_databases(get_runtime_data_root())]

    def _recover(self) -> None:
        """Runs left queued/running by a previous process can never finish."""
        try:
            for store in self._stores():
                count = store.recover_interrupted_runs()
                if count:
                    logger.warning("[webauto] marked %d interrupted run(s) as error in %s", count, store.db_path)
        except Exception:
            logger.exception("[webauto] recovery failed")

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("[webauto] scheduler tick failed")
            await asyncio.sleep(_TICK_S)

    async def tick(self, now: float | None = None) -> list[str]:
        from deeptutor.services.webauto.executor import get_execution_engine, purge_old_artifacts
        from deeptutor.services.webauto.settings import load_settings

        now = now or time.time()
        fired: list[str] = []
        engine = get_execution_engine()
        for store in self._stores():
            root = store.db_path.parent
            for suite in store.due_suites(now):
                nxt = next_fire_time(suite["schedule_cron"], now)
                store.update_suite(suite["id"], {"next_run_at": nxt})
                scripts = store.resolve_suite_scripts(suite)
                if not scripts:
                    continue
                if suite.get("last_run_id") and engine.is_active(suite["last_run_id"]):
                    logger.info("[webauto] suite %s still running — skip this fire", suite["id"])
                    continue
                run_id = engine.submit(
                    store,
                    root,
                    scripts=scripts,
                    env_id=suite.get("env_id"),
                    credential_id=suite.get("credential_id"),
                    kind="suite",
                    title=suite["name"],
                    suite_id=suite["id"],
                    trigger="schedule",
                    triggered_by="scheduler",
                    retries=int(suite.get("retries") or 0),
                )
                fired.append(run_id)
            if now - self._last_purge > 3600:
                purge_old_artifacts(root, load_settings()["artifacts_keep_days"])
        if now - self._last_purge > 3600:
            self._last_purge = now
        return fired


_scheduler: SuiteScheduler | None = None


def get_suite_scheduler() -> SuiteScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = SuiteScheduler()
    return _scheduler


__all__ = ["SuiteScheduler", "discover_databases", "get_suite_scheduler", "next_fire_time", "validate_cron"]
