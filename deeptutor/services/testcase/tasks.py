"""Server-side registry for long-running test-design tasks.

The WebSocket handlers used to own the pipeline run: navigating away from
the page killed the socket and orphaned (or silently dropped) the run. This
registry decouples the two — a task is an ``asyncio.Task`` + ``StreamBus``
owned by the process, and sockets only *subscribe* to the bus (attach /
reattach with full history replay). Any number of tasks run concurrently;
finished tasks stay listed for a while so the task center can show their
outcome.

Lifecycle: ``register`` (running) → runner finishes → ``completed`` /
``failed`` → evicted after ``_FINISHED_TTL_SECONDS`` or beyond
``_MAX_FINISHED``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import time
from typing import Any

from deeptutor.runtime.stream_bus import StreamBus

logger = logging.getLogger(__name__)

_FINISHED_TTL_SECONDS = 3600
_MAX_FINISHED = 50
DEFAULT_MAX_CONCURRENT = 3


class TestcaseTask:
    """One queued/running/finished analysis or generation task."""

    def __init__(self, task_id: str, *, kind: str, objective: str, meta: dict[str, Any] | None = None):
        self.id = task_id
        self.kind = kind  # "analyze" | "generate" | "wiki"
        self.objective = objective
        self.meta = dict(meta or {})
        self.bus = StreamBus()
        # queued → running → completed / failed / cancelled
        self.status = "queued"
        self.created_at = time.time()
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.summary: dict[str, Any] = {}
        self.error = ""
        self.progress: dict[str, int] = {"cases": 0, "points": 0, "scripts": 0}
        self._task: asyncio.Task | None = None
        self._runner: Callable[[TestcaseTask], Awaitable[dict[str, Any]]] | None = None

    def cancel(self) -> bool:
        """Request cooperative cancellation (queued tasks drop out of the
        queue; running tasks abort at their next await)."""
        if self.status == "queued":
            self.status = "cancelled"
            self.error = "cancelled by user"
            self.finished_at = time.time()
            try:
                asyncio.get_running_loop().create_task(self.bus.close())
            except RuntimeError:
                pass
            return True
        if self.status != "running" or self._task is None:
            return False
        self._task.cancel()
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "objective": self.objective,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "summary": self.summary,
            "error": self.error,
            "progress": dict(self.progress),
            "meta": dict(self.meta),
        }


class TestcaseTaskRegistry:
    """Process-wide registry. Sockets subscribe; tasks outlive them.

    A concurrency gate caps simultaneous runs (LLM quota protection): tasks
    beyond the cap wait in a FIFO queue and launch as slots free up.
    """

    def __init__(self, *, max_concurrent: int = DEFAULT_MAX_CONCURRENT) -> None:
        self._tasks: dict[str, TestcaseTask] = {}
        self._queue: list[TestcaseTask] = []
        self._lock = asyncio.Lock()
        self._max_concurrent = max(1, int(max_concurrent))

    async def start(
        self,
        task_id: str,
        *,
        kind: str,
        objective: str,
        runner: Callable[[TestcaseTask], Awaitable[dict[str, Any]]],
        meta: dict[str, Any] | None = None,
    ) -> TestcaseTask:
        entry = TestcaseTask(task_id, kind=kind, objective=objective, meta=meta)
        entry._runner = runner
        async with self._lock:
            self._tasks[task_id] = entry
            self._evict_finished()
            if self._running_count_unlocked() >= self._max_concurrent:
                self._queue.append(entry)
                return entry
        self._launch(entry)
        return entry

    def _launch(self, entry: TestcaseTask) -> None:
        entry.status = "running"
        entry.started_at = time.time()

        async def tap() -> None:
            # Lightweight progress tap: counts emitted cards without
            # forwarding anything (the page-facing forwarder is separate).
            try:
                async for event in entry.bus.subscribe():
                    if event.type.value != "content":
                        continue
                    call_kind = (event.metadata or {}).get("call_kind")
                    if call_kind == "test_case_emitted":
                        entry.progress["cases"] += 1
                    elif call_kind == "test_point_emitted":
                        entry.progress["points"] += 1
                    elif call_kind == "script_emitted":
                        entry.progress["scripts"] = entry.progress.get("scripts", 0) + 1
            except Exception:
                pass

        async def run() -> None:
            try:
                assert entry._runner is not None
                entry.summary = await entry._runner(entry) or {}
                entry.status = "completed"
            except asyncio.CancelledError:
                entry.status = "cancelled"
                entry.error = "cancelled by user"
                raise
            except Exception as exc:
                entry.status = "failed"
                entry.error = str(exc)
                logger.exception("testcase task %s failed: %s", entry.id, exc)
            finally:
                entry.finished_at = time.time()
                await entry.bus.close()
                async with self._lock:
                    self._evict_finished()
                    self._pump_queue_unlocked()

        entry._task = asyncio.create_task(run())
        asyncio.create_task(tap())

    def _pump_queue_unlocked(self) -> None:
        while self._queue and self._running_count_unlocked() < self._max_concurrent:
            nxt = self._queue.pop(0)
            if nxt.status != "queued":  # cancelled while waiting
                continue
            self._launch(nxt)

    def get(self, task_id: str) -> TestcaseTask | None:
        return self._tasks.get(task_id)

    def cancel(self, task_id: str) -> bool:
        """Cancel a queued/running task (cooperative: the runner aborts at
        its next await). Returns False when the task is unknown or already
        finished."""
        entry = self._tasks.get(task_id)
        if entry is None:
            return False
        was_queued = entry.status == "queued"
        if not entry.cancel():
            return False
        if was_queued and entry in self._queue:
            self._queue.remove(entry)
        return True

    def list_recent(self, *, limit: int = 20) -> list[dict[str, Any]]:
        entries = sorted(self._tasks.values(), key=lambda e: e.created_at, reverse=True)
        return [e.to_dict() for e in entries[:limit]]

    def running_count(self) -> int:
        return self._running_count_unlocked()

    def queued_count(self) -> int:
        return len(self._queue)

    def _running_count_unlocked(self) -> int:
        return sum(1 for e in self._tasks.values() if e.status == "running")

    def _evict_finished(self) -> None:
        now = time.time()
        finished = [
            e
            for e in self._tasks.values()
            if e.status not in ("running", "queued") and e.finished_at is not None
        ]
        for entry in finished:
            if now - (entry.finished_at or now) > _FINISHED_TTL_SECONDS:
                self._tasks.pop(entry.id, None)
        remaining = [
            e for e in self._tasks.values() if e.status not in ("running", "queued")
        ]
        if len(remaining) > _MAX_FINISHED:
            remaining.sort(key=lambda e: e.finished_at or 0)
            for entry in remaining[: len(remaining) - _MAX_FINISHED]:
                self._tasks.pop(entry.id, None)


_registry: TestcaseTaskRegistry | None = None


def get_testcase_task_registry() -> TestcaseTaskRegistry:
    global _registry
    if _registry is None:
        _registry = TestcaseTaskRegistry()
    return _registry


def reset_testcase_task_registry() -> None:
    global _registry
    _registry = None


__all__ = [
    "TestcaseTask",
    "TestcaseTaskRegistry",
    "get_testcase_task_registry",
    "reset_testcase_task_registry",
]
