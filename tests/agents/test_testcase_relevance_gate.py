"""Relevance gate + retrieval safety net for the testcase pipeline.

Regression coverage for the 2026-10-10 incident: an explore loop that never
queried the mounted knowledge base anchored on an unrelated wiki briefing and
the modeler (correctly, given that trace) judged the material unrelated to
the objective. Two behaviours are pinned:

* the modeler's "unrelated" verdict short-circuits extraction with zero
  points and a visible notice;
* when the KB was never searched, that verdict is untrustworthy — the
  pipeline re-explores once with an explicit retrieval directive before
  accepting it.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import pytest

from deeptutor.agents.testcase import pipeline as pipeline_module
from deeptutor.agents.testcase.models import ScenarioOutline
from deeptutor.agents.testcase.pipeline import TestCasePipeline
from deeptutor.core.context import UnifiedContext


class _FakeStream:
    """StreamBus stand-in: records progress/content, provides stage scopes."""

    def __init__(self) -> None:
        self.progress_messages: list[str] = []
        self.contents: list[str] = []

    @asynccontextmanager
    async def stage(self, *_args: Any, **_kwargs: Any):
        yield

    async def progress(self, message: str, **_kwargs: Any) -> None:
        self.progress_messages.append(message)

    async def content(self, text: str, **_kwargs: Any) -> None:
        self.contents.append(text)

    async def error(self, message: str, **_kwargs: Any) -> None:  # pragma: no cover
        raise AssertionError(f"unexpected stream error: {message}")


def _make_pipeline(monkeypatch: pytest.MonkeyPatch, kb_names: list[str]) -> TestCasePipeline:
    pipeline = TestCasePipeline(language="zh", kb_names=kb_names, enabled_tools=[])
    monkeypatch.setattr(pipeline_module, "build_openai_client", lambda _cfg: object())

    async def _no_pageindex() -> None:
        pipeline._pageindex_tool_context = None

    monkeypatch.setattr(pipeline, "_prepare_pageindex_tools", _no_pageindex)
    monkeypatch.setattr(pipeline_module, "validate_test_points", lambda *a, **kw: None)
    return pipeline


def _context() -> UnifiedContext:
    return UnifiedContext(session_id="t1", user_message="针对购物车管理提取测试点", language="zh")


@pytest.mark.asyncio
async def test_unrelated_verdict_skips_extraction_and_returns_zero_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch, kb_names=[])
    stream = _FakeStream()

    async def _fake_explore(**_kwargs: Any) -> tuple[str, str]:
        return ("finish", "trace")

    async def _fake_model(**_kwargs: Any):
        return ("overview", [], {"status": "unrelated", "reason": "素材只讲登录"})

    extract_called = False

    async def _fake_extract(**_kwargs: Any):
        nonlocal extract_called
        extract_called = True
        return []

    monkeypatch.setattr(pipeline, "_explore", _fake_explore)
    monkeypatch.setattr(pipeline, "_model_scenarios", _fake_model)
    monkeypatch.setattr(pipeline, "_extract_points", _fake_extract)

    result = await pipeline.run_analysis(
        context=_context(), objective="针对购物车管理提取测试点", stream=stream
    )

    assert result["points"] == []
    assert result["scenarios"] == []
    assert result["relevance"]["status"] == "unrelated"
    assert extract_called is False
    assert any("无关" in m for m in stream.progress_messages)
    assert any("无关" in c for c in stream.contents)


@pytest.mark.asyncio
async def test_unrelated_verdict_retries_explore_when_kb_never_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KB mounted + unrelated verdict + zero retrieval → one forced re-explore
    with the retrieval directive; the second verdict stands."""
    pipeline = _make_pipeline(monkeypatch, kb_names=["reqs_docs"])
    stream = _FakeStream()
    calls = {"explore": 0, "model": 0}
    directives: list[str] = []

    async def _fake_explore(**kwargs: Any) -> tuple[str, str]:
        calls["explore"] += 1
        directives.append(kwargs.get("extra_directive") or "")
        if calls["explore"] == 2:
            pipeline._retrieval_used = True  # the retry actually searched
        return ("finish", "trace")

    async def _fake_model(**_kwargs: Any):
        calls["model"] += 1
        if calls["model"] == 1:
            return ("overview", [], {"status": "unrelated", "reason": "trace 只有登录素材"})
        return (
            "overview",
            [ScenarioOutline(scenario_key="sc_1", name="购物车管理", flow_kind="main")],
            {"status": "relevant", "reason": ""},
        )

    monkeypatch.setattr(pipeline, "_explore", _fake_explore)
    monkeypatch.setattr(pipeline, "_model_scenarios", _fake_model)

    emitted_maps: list[int] = []

    async def _fake_emit_map(_stream: Any, scenarios: list[ScenarioOutline]) -> None:
        emitted_maps.append(len(scenarios))

    monkeypatch.setattr(pipeline, "_emit_scenario_map", _fake_emit_map)

    async def _fake_extract(**_kwargs: Any):
        return []

    monkeypatch.setattr(pipeline, "_extract_points", _fake_extract)

    result = await pipeline.run_analysis(
        context=_context(), objective="针对购物车管理提取测试点", stream=stream
    )

    assert calls == {"explore": 2, "model": 2}
    # The retry carries the server directive; the first attempt does not.
    assert directives[0] == ""
    assert directives[1]
    assert result["relevance"]["status"] == "relevant"
    assert result["scenarios"] and result["scenarios"][0]["name"] == "购物车管理"
    assert any("重试" in m for m in stream.progress_messages)


@pytest.mark.asyncio
async def test_unrelated_verdict_stands_when_kb_was_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retrieval happened and the material is still unrelated → no retry;
    the verdict is trustworthy and extraction is skipped."""
    pipeline = _make_pipeline(monkeypatch, kb_names=["reqs_docs"])
    stream = _FakeStream()
    calls = {"explore": 0, "model": 0}

    async def _fake_explore(**_kwargs: Any) -> tuple[str, str]:
        calls["explore"] += 1
        pipeline._retrieval_used = True  # rag was actually called
        return ("finish", "trace")

    async def _fake_model(**_kwargs: Any):
        calls["model"] += 1
        return ("overview", [], {"status": "unrelated", "reason": "库里只有订单文档"})

    monkeypatch.setattr(pipeline, "_explore", _fake_explore)
    monkeypatch.setattr(pipeline, "_model_scenarios", _fake_model)

    result = await pipeline.run_analysis(
        context=_context(), objective="针对购物车管理提取测试点", stream=stream
    )

    assert calls == {"explore": 1, "model": 1}
    assert result["points"] == []
    assert result["relevance"]["status"] == "unrelated"
