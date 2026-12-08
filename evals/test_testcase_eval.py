"""Testcase generation quality eval — deepeval pytest entry point.

Run:  deepeval test run evals/test_testcase_eval.py -v
or:   python -m pytest evals/test_testcase_eval.py -v

Gate: deterministic checks (taxonomy whitelists, quote-verification ratio
from the pipeline's own validator, case schema) + GEval coverage /
executability / step-consistency judges.
"""

from __future__ import annotations

import asyncio

import pytest
from deepeval.test_case import LLMTestCase

from evals.checks import check_testcase_run
from evals.conftest import load_dataset
from evals.metrics import testcase_metrics as build_testcase_metrics
from evals.reporting import measure_all, record_scores, save_recording
from evals.runners.testcase_runner import run_testcase_item

DATASET = load_dataset("testcase_req.json")


def _judge_input(item: dict) -> str:
    coverage = "\n".join(
        f"{i + 1}. {line}" for i, line in enumerate(item.get("expected_coverage") or [])
    )
    return (
        f"TEST OBJECTIVE:\n{item['objective']}\n\n"
        f"REQUIREMENT BRIEF:\n{item['requirement_text']}\n\n"
        f"EXPECTED BEHAVIORS (must all be covered):\n{coverage}"
    )


@pytest.mark.eval_llm
@pytest.mark.parametrize("item", DATASET, ids=lambda i: i["id"])
def test_testcase_generation(item: dict, eval_catalog: dict) -> None:
    run = asyncio.run(run_testcase_item(item))
    save_recording("testcase", item["id"], run)

    # Hard deterministic gate: quotes verified, taxonomy valid, schema sound.
    check_testcase_run(run, item)

    test_case = LLMTestCase(
        input=_judge_input(item),
        actual_output=run.rendered_output(),
        tags=item.get("tags") or [],
    )

    scores = measure_all(build_testcase_metrics(item), test_case)
    record_scores("testcase", item["id"], scores)

    failures = [
        f"{name}: score={r['score']} reason={r['reason']}"
        for name, r in scores.items()
        if not r["success"]
    ]
    assert not failures, f"[{item['id']}] testcase metric(s) failed:\n" + "\n".join(failures)
