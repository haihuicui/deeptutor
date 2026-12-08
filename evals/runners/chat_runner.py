"""Run one chat (agentic RAG) turn in-process and capture eval signals.

Seam: ``AgenticChatPipeline.run(context, bus)`` — exactly what
``deeptutor.agents.chat.capability.ChatCapability.run`` does, minus the
server/session plumbing. No FastAPI, no WebSocket, no session store.

Tool surface is pinned for determinism: ``enabled_tools=[]`` disables every
optional tool; the built-in ``rag`` tool still auto-mounts because
``knowledge_bases`` is non-empty (see
``deeptutor/agents/_shared/tool_composition.py`` — ``"rag": "has_kb"``).
"""

from __future__ import annotations

import asyncio
from typing import Any

from evals.capture import (
    CapturedTurn,
    collect_events,
    reduce_events,
    with_transient_retry,
)


async def run_chat_item(item: dict[str, Any]) -> CapturedTurn:
    """One chat turn; the whole turn (fresh bus included) is retried
    once on transient provider errors."""
    return await with_transient_retry(lambda: _run_chat_item_once(item))


async def _run_chat_item_once(item: dict[str, Any]) -> CapturedTurn:
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.stream_bus import StreamBus

    language = item.get("language", "en")
    turn_id = f"eval-{item['id']}"

    bus = StreamBus()
    events: list = []
    collector = asyncio.create_task(collect_events(bus, events))

    context = UnifiedContext(
        session_id=turn_id,
        user_message=item["input"],
        language=language,
        knowledge_bases=[item.get("kb") or "eval_kb"],
        enabled_tools=[],
        metadata={"turn_id": turn_id},
    )

    try:
        pipeline = AgenticChatPipeline(language=language)
        payload = await pipeline.run(context, bus)
    finally:
        await bus.close()
        await collector

    fallback_messages = (context.runtime.model_turn or {}).get("messages") or []
    return reduce_events(
        item_id=item["id"],
        input_text=item["input"],
        events=events,
        payload=payload or {},
        fallback_messages=fallback_messages,
    )
