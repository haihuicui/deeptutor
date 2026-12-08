"""Run the testcase pipeline in-process and capture eval signals.

Seam: ``TestCasePipeline.run_analysis`` (cheap: requirement -> test points)
and ``TestCasePipeline.run`` (full: points -> generated cases), mirroring
the direct-mode wiring in ``deeptutor/api/routers/testcase.py``. The
``requirement_text`` source kind needs no knowledge base, so the pipeline
runs with ``kb_names=[]`` and ``enabled_tools=[]``.

The returned structures already carry the pipeline's own quality signals —
every point has ``quote_status`` / ``source_quotes[].match`` from the
server-side validator, and every case lists ``metadata.issues``. The eval
reads these; it never re-runs validation.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from evals.capture import collect_events, with_transient_retry


@dataclass
class CapturedTestCaseRun:
    item_id: str
    objective: str
    requirement_text: str
    language: str
    mode: str  # "analysis" | "full"
    points: list[dict[str, Any]] = field(default_factory=list)
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    cases: list[dict[str, Any]] = field(default_factory=list)
    overview: str = ""
    relevance: dict[str, Any] = field(default_factory=dict)
    event_log: list[dict[str, Any]] = field(default_factory=list)

    def rendered_output(self) -> str:
        """Compact text rendering of points + cases for LLM judges."""
        import json

        parts: list[str] = []
        if self.overview:
            parts.append(f"## Analysis overview\n{self.overview}")
        if self.scenarios:
            parts.append("## Scenarios\n" + json.dumps(self.scenarios, ensure_ascii=False, indent=2))
        if self.points:
            parts.append("## Test points\n" + json.dumps(self.points, ensure_ascii=False, indent=2))
        if self.cases:
            parts.append("## Generated test cases\n" + json.dumps(self.cases, ensure_ascii=False, indent=2))
        return "\n\n".join(parts)


async def run_testcase_item(item: dict[str, Any]) -> CapturedTestCaseRun:
    """One pipeline run; retried once (fresh bus) on transient provider
    errors such as mid-stream read timeouts."""
    return await with_transient_retry(lambda: _run_testcase_item_once(item))


async def _run_testcase_item_once(item: dict[str, Any]) -> CapturedTestCaseRun:
    from deeptutor.agents.testcase.pipeline import TestCasePipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.stream_bus import StreamBus

    language = item.get("language", "en")
    mode = item.get("mode", "analysis")
    turn_id = f"eval-{item['id']}"
    objective = item["objective"]
    requirement_text = item["requirement_text"]
    num_cases = int(item.get("num_cases", 5))

    bus = StreamBus()
    events: list = []
    collector = asyncio.create_task(collect_events(bus, events))

    context = UnifiedContext(
        session_id=turn_id,
        user_message=objective,
        language=language,
        metadata={"turn_id": turn_id},
    )
    pipeline = TestCasePipeline(language=language, kb_names=[], enabled_tools=[])

    captured = CapturedTestCaseRun(
        item_id=item["id"],
        objective=objective,
        requirement_text=requirement_text,
        language=language,
        mode=mode,
    )
    try:
        if mode == "full":
            result = await pipeline.run(
                context=context,
                objective=objective,
                source_briefing=requirement_text,
                num_cases=num_cases,
                stream=bus,
            )
            batch = result.get("analysis_batch") or {}
            captured.scenarios = list(batch.get("scenarios") or [])
            captured.points = list(batch.get("points") or [])
            summary = result.get("summary") or {}
            captured.cases = list(summary.get("results") or [])
        else:
            result = await pipeline.run_analysis(
                context=context,
                objective=objective,
                source_briefing=requirement_text,
                num_points=num_cases,
                stream=bus,
            )
            captured.scenarios = list(result.get("scenarios") or [])
            captured.points = list(result.get("points") or [])
        captured.overview = str(result.get("overview") or "")
        captured.relevance = dict(result.get("relevance") or {})
    finally:
        await bus.close()
        await collector

    captured.event_log = [e.to_dict() for e in events]
    return captured
