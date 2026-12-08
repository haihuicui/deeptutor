"""Deterministic (no-LLM) eval assertions — the hard gate.

These checks read structures the pipelines already produce: bus-captured
tool usage for chat, and the testcase pipeline's own validation signals
(``quote_status`` from the server-side point validator, ``metadata.issues``
from case assembly, taxonomy whitelists from
``deeptutor.agents.testcase.models``). LLM-judge metrics sit on top; these
asserts fire first and fail the item with an actionable message.
"""

from __future__ import annotations

from typing import Any

from evals.capture import CapturedTurn
from evals.runners.testcase_runner import CapturedTestCaseRun


def check_chat_turn(turn: CapturedTurn, item: dict[str, Any]) -> None:
    assert turn.actual_output.strip(), (
        f"[{item['id']}] chat produced an empty answer; "
        f"payload keys: {sorted(turn.payload)}"
    )
    # Grounding evidence: the chat pipeline pre-seeds KB retrieval into the
    # system prompt (SOURCES event, no tool call) and may additionally call
    # the ``rag`` tool inside the loop. Either path yields retrieval chunks;
    # an answer with NO retrieval evidence cannot be faithfulness-scored and
    # means the KB did not reach the model at all.
    assert turn.retrieval_context, (
        f"[{item['id']}] no retrieval context captured — the knowledge base "
        f"did not reach the model (no KB seed, no rag tool result). "
        f"tools called: {turn.tools_called}"
    )


def check_testcase_run(run: CapturedTestCaseRun, item: dict[str, Any]) -> None:
    from deeptutor.agents.testcase.models import (
        VALID_DESIGN_METHODS,
        VALID_PRIORITIES,
        VALID_TEST_CATEGORIES,
    )

    prefix = f"[{item['id']}]"

    assert run.points, (
        f"{prefix} analysis produced zero test points; relevance verdict: "
        f"{run.relevance or 'n/a'} — dataset requirement text must clearly "
        f"match the objective"
    )

    # --- taxonomy whitelists (points) ---
    for point in run.points:
        title = point.get("title", "<untitled>")
        category = str(point.get("test_category") or "")
        assert category in VALID_TEST_CATEGORIES, (
            f"{prefix} point {title!r} has invalid test_category {category!r}"
        )
        for method in point.get("design_methods") or []:
            assert method in VALID_DESIGN_METHODS, (
                f"{prefix} point {title!r} has invalid design_method {method!r}"
            )
        priority = str(point.get("priority_suggested") or "")
        assert priority in VALID_PRIORITIES, (
            f"{prefix} point {title!r} has invalid priority {priority!r}"
        )

    # --- quote verification ratio (pipeline's own validator output) ---
    min_ratio = float(item.get("min_quote_verified_ratio", 0.8))
    quoted = [p for p in run.points if p.get("source_quotes")]
    if quoted:
        verified = sum(1 for p in quoted if p.get("quote_status") == "verified")
        ratio = verified / len(quoted)
        assert ratio >= min_ratio, (
            f"{prefix} quote verification ratio {ratio:.2f} < {min_ratio} "
            f"({verified}/{len(quoted)} verified); unverified titles: "
            f"{[p.get('title') for p in quoted if p.get('quote_status') != 'verified'][:5]}"
        )

    if run.mode != "full":
        return

    # --- full mode: generated cases ---
    assert run.cases, f"{prefix} full mode produced zero test cases"
    requested = int(item.get("num_cases", 5))
    low, high = max(1, int(requested * 0.5)), int(requested * 1.5) + 1
    assert low <= len(run.cases) <= high, (
        f"{prefix} generated {len(run.cases)} cases, outside [{low}, {high}] "
        f"for num_cases={requested}"
    )
    for case in run.cases:
        title = case.get("title", "<untitled>")
        issues = (case.get("metadata") or {}).get("issues") or []
        assert not issues, f"{prefix} case {title!r} reports issues: {issues}"
        steps = case.get("steps") or []
        assert steps, f"{prefix} case {title!r} has no steps"
        for i, step in enumerate(steps, start=1):
            assert str(step.get("action") or "").strip(), (
                f"{prefix} case {title!r} step {i} missing action"
            )
            assert str(step.get("expected") or "").strip(), (
                f"{prefix} case {title!r} step {i} missing expected result"
            )
        assert str(case.get("design_method") or "") in VALID_DESIGN_METHODS, (
            f"{prefix} case {title!r} invalid design_method"
        )
        assert str(case.get("test_category") or "") in VALID_TEST_CATEGORIES, (
            f"{prefix} case {title!r} invalid test_category"
        )
        assert str(case.get("priority") or "") in VALID_PRIORITIES, (
            f"{prefix} case {title!r} invalid priority"
        )
