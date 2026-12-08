"""DeepEval metric factories.

All LLM-judged metrics share the project-configured judge
(``DeepTutorJudgeLLM``) and run non-strict, with reasons, in sync mode —
sync ``measure()`` keeps the eval's own asyncio usage (pipeline runners)
and deepeval's internal loops from ever sharing an event loop.

Gate vs. observe: the hard CI gate is carried by deterministic checks
(``evals.checks``) plus the relevancy/faithfulness metrics below; the
contextual metrics and GEval scores are calibrated observation points in
this first phase (thresholds chosen loose on purpose).
"""

from __future__ import annotations

from typing import Any

from deepeval.metrics import (
    AnswerRelevancyMetric,
    ContextualPrecisionMetric,
    ContextualRecallMetric,
    FaithfulnessMetric,
    GEval,
)
from deepeval.test_case import SingleTurnParams

from evals.judge import DeepTutorJudgeLLM

_KW = {"include_reason": True, "strict_mode": False, "async_mode": False}
# GEval has no include_reason parameter (it always produces one).
_GEVAL_KW = {"strict_mode": False, "async_mode": False}


def chat_gate_metrics() -> list:
    judge = DeepTutorJudgeLLM()
    return [
        AnswerRelevancyMetric(threshold=0.6, model=judge, **_KW),
        FaithfulnessMetric(threshold=0.7, model=judge, **_KW),
    ]


def chat_observation_metrics() -> list:
    judge = DeepTutorJudgeLLM()
    return [
        ContextualRecallMetric(threshold=0.5, model=judge, **_KW),
        ContextualPrecisionMetric(threshold=0.5, model=judge, **_KW),
    ]


def _format_expected_coverage(items: list[str]) -> str:
    return "\n".join(f"{i + 1}. {line}" for i, line in enumerate(items))


def testcase_metrics(item: dict[str, Any]) -> list:
    """GEval metrics for one testcase dataset item.

    ``mode == "analysis"`` items only get coverage (there are no cases to
    judge for executability); ``full`` items get all three.
    """
    judge = DeepTutorJudgeLLM()
    coverage = _format_expected_coverage(item.get("expected_coverage") or [])

    coverage_metric = GEval(
        name="coverage_completeness",
        criteria=(
            "The INPUT contains a test objective, a requirement brief, and a "
            "numbered list of EXPECTED BEHAVIORS. The ACTUAL OUTPUT is the "
            "agent's analysis: a scenario map and a list of test points "
            "(and possibly full test cases). Determine whether the test "
            "points/cases COLLECTIVELY cover EVERY expected behavior. "
            "Deduct for each expected behavior with no corresponding point "
            "or case, and for coverage that is only superficial (a point "
            "that names the behavior but tests nothing about it).\n\n"
            f"EXPECTED BEHAVIORS:\n{coverage}"
        ),
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        threshold=0.6,
        model=judge,
        **_GEVAL_KW,
    )

    metrics = [coverage_metric]
    if item.get("mode") == "full":
        metrics += [
            GEval(
                name="case_executability",
                criteria=(
                    "The ACTUAL OUTPUT contains generated software test cases. "
                    "Judge whether a human QA engineer could execute each case "
                    "as written: preconditions are concrete, steps are atomic "
                    "and ordered, every step has an observable expected result, "
                    "and test data is unambiguous. Deduct for vague actions "
                    "('check it works'), missing expected results, or implied "
                    "state that is never set up."
                ),
                evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT],
                threshold=0.6,
                model=judge,
                **_GEVAL_KW,
            ),
            GEval(
                name="step_consistency",
                criteria=(
                    "The INPUT contains a requirement brief; the ACTUAL OUTPUT "
                    "contains generated test cases. For every case, each step's "
                    "expected result must logically follow from its action and "
                    "be consistent with the requirement (error codes, limits, "
                    "messages must match the brief, not be invented). The "
                    "case's priority and design method must fit what it tests. "
                    "Deduct for contradictions with the brief or internally "
                    "inconsistent steps."
                ),
                evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
                threshold=0.6,
                model=judge,
                **_GEVAL_KW,
            ),
        ]
    return metrics
