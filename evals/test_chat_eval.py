"""Chat (agentic RAG) quality eval — deepeval pytest entry point.

Run:  deepeval test run evals/test_chat_eval.py -v
or:   python -m pytest evals/test_chat_eval.py -v

Gate: deterministic checks (rag actually used, answer present) +
AnswerRelevancy / Faithfulness against the retrieved context.
ContextualRecall / ContextualPrecision are measured and recorded but do
not fail the item in this first phase.
"""

from __future__ import annotations

import asyncio

import pytest
from deepeval.test_case import LLMTestCase, ToolCall

from evals.checks import check_chat_turn
from evals.conftest import load_dataset
from evals.metrics import chat_gate_metrics, chat_observation_metrics
from evals.reporting import measure_all, record_scores, save_recording
from evals.runners.chat_runner import run_chat_item

DATASET = load_dataset("chat_rag.json")


@pytest.mark.eval_llm
@pytest.mark.parametrize("item", DATASET, ids=lambda i: i["id"])
def test_chat_rag(item: dict, eval_kb: str) -> None:
    turn = asyncio.run(run_chat_item(item))
    save_recording("chat", item["id"], turn)

    # Hard deterministic gate first — fails fast with actionable messages.
    check_chat_turn(turn, item)

    test_case = LLMTestCase(
        input=item["input"],
        actual_output=turn.actual_output,
        expected_output=item["expected_output"],
        retrieval_context=turn.retrieval_context,
        tools_called=[ToolCall(name=name) for name in turn.tools_called],
        tags=item.get("tags") or [],
    )

    gate = measure_all(chat_gate_metrics(), test_case)
    observe = measure_all(chat_observation_metrics(), test_case)
    record_scores("chat_rag", item["id"], {**gate, **observe})

    failures = [
        f"{name}: score={r['score']} reason={r['reason']}"
        for name, r in gate.items()
        if not r["success"]
    ]
    assert not failures, (
        f"[{item['id']}] chat gate metric(s) failed:\n"
        + "\n".join(failures)
        + f"\nanswer: {turn.actual_output[:400]}"
    )
