"""Unit tests for the registry-owned testcase task lifecycle.

The registry decouples runs from sockets: tasks run to completion with no
subscriber, late subscribers replay the full bus history, and finished tasks
stay listed until evicted.
"""

from __future__ import annotations

import asyncio

import pytest

from deeptutor.services.testcase.tasks import (
    TestcaseTaskRegistry,
    get_testcase_task_registry,
    reset_testcase_task_registry,
)


@pytest.fixture(autouse=True)
def _reset_registry():
    reset_testcase_task_registry()
    yield
    reset_testcase_task_registry()


def _make_event(bus, call_kind: str, index: int):
    from deeptutor.runtime.stream_bus import StreamEvent, StreamEventType

    return StreamEvent(
        type=StreamEventType.CONTENT,
        source="test_design",
        stage="generating",
        metadata={"call_kind": call_kind, "case_index": index},
    )


class TestRegistryLifecycle:
    @pytest.mark.asyncio
    async def test_task_completes_without_any_subscriber(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            await entry.bus.emit(_make_event(entry.bus, "test_case_emitted", 0))
            await entry.bus.emit(_make_event(entry.bus, "test_point_emitted", 0))
            return {"final_type": "batch_summary", "payload": {"completed": 1}}

        entry = await registry.start("t1", kind="generate", objective="obj", runner=runner)
        assert entry.status == "running"
        await entry._task
        assert entry.status == "completed"
        assert entry.summary["payload"]["completed"] == 1
        assert entry.progress == {"cases": 1, "points": 1}

    @pytest.mark.asyncio
    async def test_late_subscriber_replays_history(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            for i in range(3):
                await entry.bus.emit(_make_event(entry.bus, "test_case_emitted", i))
            return {"final_type": "batch_summary", "payload": {}}

        entry = await registry.start("t2", kind="generate", objective="obj", runner=runner)
        await entry._task  # finished before anyone subscribes

        seen = []
        async for event in entry.bus.subscribe():
            seen.append((event.metadata or {}).get("case_index"))
        assert seen == [0, 1, 2]

    @pytest.mark.asyncio
    async def test_failure_is_recorded(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            raise RuntimeError("boom")

        entry = await registry.start("t3", kind="analyze", objective="obj", runner=runner)
        await entry._task
        assert entry.status == "failed"
        assert "boom" in entry.error
        assert entry.finished_at is not None

    @pytest.mark.asyncio
    async def test_concurrent_tasks(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            await asyncio.sleep(0.01)
            return {"final_type": "batch_summary", "payload": {"id": entry.id}}

        entries = [
            await registry.start(f"t{i}", kind="analyze", objective="o", runner=runner)
            for i in range(4, 9)
        ]
        # The gate (3 concurrent) queues the overflow; wait until all drain.
        deadline = asyncio.get_running_loop().time() + 5
        while any(e.status in ("queued", "running") for e in entries):
            assert asyncio.get_running_loop().time() < deadline, "queue never drained"
            await asyncio.sleep(0.02)
        assert all(e.status == "completed" for e in entries)
        listing = registry.list_recent()
        assert len(listing) >= 5

    @pytest.mark.asyncio
    async def test_concurrency_gate_queues_overflow(self):
        registry = get_testcase_task_registry()
        started: list[str] = []

        async def runner(entry):
            started.append(entry.id)
            await asyncio.sleep(0.05)
            return {}

        entries = [
            await registry.start(f"g{i}", kind="analyze", objective="o", runner=runner)
            for i in range(5)
        ]
        # 3 running, 2 queued
        assert sorted(e.status for e in entries) == ["queued", "queued", "running", "running", "running"]
        assert registry.queued_count() == 2
        deadline = asyncio.get_running_loop().time() + 5
        while any(e.status in ("queued", "running") for e in entries):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.02)
        assert len(started) == 5
        assert registry.queued_count() == 0

    @pytest.mark.asyncio
    async def test_cancel_queued_task(self):
        registry = get_testcase_task_registry()
        gate_open = asyncio.Event()

        async def blocker(entry):
            await gate_open.wait()
            return {}

        async def quick(entry):
            return {}

        blockers = [
            await registry.start(f"b{i}", kind="analyze", objective="o", runner=blocker)
            for i in range(3)
        ]
        queued = await registry.start("q1", kind="analyze", objective="o", runner=quick)
        assert queued.status == "queued"
        assert registry.cancel("q1") is True
        assert queued.status == "cancelled"
        assert registry.queued_count() == 0
        gate_open.set()
        await asyncio.gather(*(e._task for e in blockers))

    @pytest.mark.asyncio
    async def test_finished_eviction_by_count(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            return {}

        for i in range(60):
            entry = await registry.start(f"evict_{i}", kind="analyze", objective="o", runner=runner)
            await entry._task
        listing = registry.list_recent(limit=100)
        assert len(listing) <= 50

    @pytest.mark.asyncio
    async def test_cancel_running_task(self):
        registry = get_testcase_task_registry()

        async def runner(entry):
            await asyncio.sleep(60)  # would run forever without cancellation
            return {}

        entry = await registry.start("cancel_me", kind="analyze", objective="o", runner=runner)
        await asyncio.sleep(0)  # let the runner reach its first await
        assert registry.cancel("cancel_me") is True
        await asyncio.sleep(0.05)
        assert entry.status == "cancelled"
        assert entry.finished_at is not None
        # cancelling twice / unknown ids is a clean no-op
        assert registry.cancel("cancel_me") is False
        assert registry.cancel("missing") is False
        # the bus closed, so a subscriber sees the terminal state immediately
        async for _ in entry.bus.subscribe():
            pass
