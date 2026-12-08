"""Regression: bare native tool-call turns (empty content, no protocol label)
must dispatch as the tool label instead of burning an iteration on a
``missing_label`` repair — some providers emit exactly that on tool rounds."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.runtime.agentic.loop import LabelProtocol, run_agentic_loop
from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
from deeptutor.runtime.stream_bus import StreamBus


def _content_chunk(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text, tool_calls=None))]
    )


def _tool_call_chunk(name: str, arguments: str = "{}") -> SimpleNamespace:
    delta = SimpleNamespace(
        index=0,
        id="call_1",
        function=SimpleNamespace(name=name, arguments=arguments),
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=[delta]))]
    )


async def _stream(chunks: list[SimpleNamespace]):
    for chunk in chunks:
        yield chunk


class _ScriptedClient:
    def __init__(self, scripts: list[list[SimpleNamespace]]) -> None:
        self._scripts = list(scripts)

        class _Completions:
            def __init__(self, parent: "_ScriptedClient") -> None:
                self.parent = parent

            async def create(self, **kwargs: Any):
                if not self.parent._scripts:
                    raise RuntimeError("scripted client exhausted")
                return _stream(self.parent._scripts.pop(0))

        class _Chat:
            def __init__(self, parent: "_ScriptedClient") -> None:
                self.completions = _Completions(parent)

        self.chat = _Chat(self)


class _ToolHost:
    def __init__(self) -> None:
        self.dispatched: list[list[str]] = []
        self.repairs: list[str] = []

    async def guard_context_window(self, messages) -> None:
        return None

    def build_iteration_trace_meta(self, iteration):
        return {}, {}

    async def dispatch_tools(self, *, iteration, tool_calls):
        self.dispatched.append([tc["name"] for tc in tool_calls])
        return DispatchOutcome(
            tool_messages=[
                {"role": "tool", "tool_call_id": tc["id"], "name": tc["name"], "content": "ok"}
                for tc in tool_calls
            ]
        )

    async def resolve_pause(self, dispatch) -> bool:
        return False

    async def emit_terminator(self, payload) -> None:
        return None

    async def emit_final(self, text, final_meta) -> None:
        return None

    def protocol_retry_notice(self) -> str:
        return "retry"

    def protocol_repair_message(self, violation: str) -> str:
        self.repairs.append(violation)
        return f"fix: {violation}"

    async def force_finalize(self, *, messages, start_iteration):
        return ("", False, 0)


_PROTOCOL = LabelProtocol(
    allowed=("THINK", "TOOL", "FINISH"),
    terminal=frozenset({"FINISH"}),
    intermediate=frozenset({"THINK"}),
    final=frozenset({"FINISH"}),
    tool_label="TOOL",
)


@pytest.mark.asyncio
async def test_bare_tool_call_turn_dispatches_without_repair() -> None:
    client = _ScriptedClient(
        [
            # Iteration 1: tool call with NO content — no label at all.
            [_tool_call_chunk("browser_observe")],
            # Iteration 2: compliant finish.
            [_content_chunk("``FINISH``\ndone")],
        ]
    )
    host = _ToolHost()
    outcome = await run_agentic_loop(
        initial_messages=[{"role": "user", "content": "go"}],
        protocol=_PROTOCOL,
        client=client,
        model="stub",
        completion_kwargs={},
        binding=None,
        tool_schemas=None,
        stream=StreamBus(),
        source="test",
        stage="test",
        max_iterations=4,
        host=host,
    )
    assert outcome.completed is True
    assert host.dispatched == [["browser_observe"]]
    assert host.repairs == []  # no missing_label repair was needed


@pytest.mark.asyncio
async def test_bare_text_turn_without_tools_still_repairs() -> None:
    """The normalization must not weaken the label discipline: unlabeled
    prose without tool calls still triggers the missing-label repair."""
    client = _ScriptedClient(
        [
            [_content_chunk("just prose, no label")],
            [_content_chunk("``FINISH``\ndone")],
        ]
    )
    host = _ToolHost()
    outcome = await run_agentic_loop(
        initial_messages=[{"role": "user", "content": "go"}],
        protocol=_PROTOCOL,
        client=client,
        model="stub",
        completion_kwargs={},
        binding=None,
        tool_schemas=None,
        stream=StreamBus(),
        source="test",
        stage="test",
        max_iterations=4,
        host=host,
    )
    assert outcome.completed is True
    assert host.repairs == ["missing_label"]
