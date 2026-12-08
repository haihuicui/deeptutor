"""StreamBus capture utilities shared by both runners.

A runner starts ``collect_events`` as a sibling task before invoking a
pipeline and closes the bus afterwards; the collected ``StreamEvent`` list
is then reduced into the DeepEval-facing ``CapturedTurn`` structure:

- ``actual_output``      — final answer text (payload["responses"], falling
                           back to concatenated CONTENT events)
- ``retrieval_context``  — per-chunk texts from SOURCES events emitted by the
                           ``rag`` tool, falling back to the rag TOOL_RESULT
                           payloads, falling back to raw tool messages
- ``tools_called``       — ordered tool names from TOOL_CALL events
- ``rag_call_count``     — how many of those were ``rag``
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

RAG_TOOL_NAME = "rag"


@dataclass
class CapturedTurn:
    item_id: str
    input: str
    actual_output: str
    retrieval_context: list[str] = field(default_factory=list)
    tools_called: list[str] = field(default_factory=list)
    rag_call_count: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    event_log: list[dict[str, Any]] = field(default_factory=list)

    @property
    def completed(self) -> bool:
        return bool(self.payload.get("completed", True))


async def collect_events(bus: Any, sink: list) -> None:
    """Drain ``bus`` into ``sink`` until closed. Run as a sibling task."""
    async for event in bus.subscribe():
        sink.append(event)


def reduce_events(
    *,
    item_id: str,
    input_text: str,
    events: list,
    payload: dict[str, Any],
    fallback_messages: list[dict[str, Any]] | None = None,
) -> CapturedTurn:
    """Build a CapturedTurn from raw bus events + the pipeline payload."""
    from deeptutor.core.stream import StreamEventType

    content_parts = [
        e.content for e in events if e.type == StreamEventType.CONTENT and e.content
    ]
    actual = str(payload.get("responses") or "").strip() or "".join(content_parts).strip()

    tools_called = [
        e.content for e in events if e.type == StreamEventType.TOOL_CALL and e.content
    ]
    rag_calls = sum(1 for name in tools_called if name == RAG_TOOL_NAME)

    # Preferred: per-chunk citation payloads (rag ToolResult.sources).
    retrieval_context: list[str] = []
    for e in events:
        if e.type != StreamEventType.SOURCES:
            continue
        for src in e.metadata.get("sources") or []:
            if isinstance(src, dict):
                text = str(src.get("content") or "").strip()
                if text and src.get("type") == RAG_TOOL_NAME:
                    retrieval_context.append(text)
    # Fallback: raw rag TOOL_RESULT bodies (already a chunk concatenation).
    if not retrieval_context:
        for e in events:
            if (
                e.type == StreamEventType.TOOL_RESULT
                and e.metadata.get("tool") == RAG_TOOL_NAME
                and e.content
            ):
                retrieval_context.append(str(e.content))
    # Last resort: role=tool messages kept on the model turn.
    if not retrieval_context and fallback_messages:
        for msg in fallback_messages:
            if msg.get("role") == "tool" and msg.get("content"):
                retrieval_context.append(str(msg["content"]))

    usage: dict[str, Any] = {}
    for e in reversed(events):
        if e.type == StreamEventType.RESULT:
            usage = dict(e.metadata or {})
            break

    return CapturedTurn(
        item_id=item_id,
        input=input_text,
        actual_output=actual,
        retrieval_context=retrieval_context,
        tools_called=tools_called,
        rag_call_count=rag_calls,
        payload=payload,
        usage=usage,
        event_log=[e.to_dict() for e in events],
    )


async def run_with_bus(coro_factory) -> tuple[dict[str, Any], list]:
    """Run ``coro_factory(bus)`` while collecting its events.

    Returns ``(payload, events)``. Guarantees the bus is closed and the
    collector task joined even when the pipeline raises.
    """
    from deeptutor.runtime.stream_bus import StreamBus

    bus = StreamBus()
    events: list = []
    collector = asyncio.create_task(collect_events(bus, events))
    try:
        payload = await coro_factory(bus)
    finally:
        await bus.close()
        await collector
    return payload, events


def is_transient_llm_error(exc: BaseException) -> bool:
    """Provider-side flakiness worth one retry (read timeouts, connection
    resets, rate limiting) — not logic errors in the harness or pipeline."""
    name = type(exc).__name__
    if name in {
        "ReadTimeout",
        "ConnectTimeout",
        "ConnectError",
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
        "TimeoutError",
    }:
        return True
    return isinstance(exc, (asyncio.TimeoutError,))


async def with_transient_retry(coro_factory, *, attempts: int = 2, backoff: float = 20.0):
    """Run ``coro_factory()``; retry once on transient provider errors."""
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await coro_factory()
        except Exception as exc:
            if not is_transient_llm_error(exc) or attempt == attempts:
                raise
            last = exc
            import logging

            logging.getLogger(__name__).warning(
                "transient LLM error (attempt %d/%d): %s — retrying in %.0fs",
                attempt,
                attempts,
                exc,
                backoff,
            )
            await asyncio.sleep(backoff)
    raise last  # unreachable, keeps type-checkers happy
