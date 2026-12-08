"""CLI runner: python -m evals.run --suite chat|testcase|all [--record] [--replay]

- default: run the pipelines live, measure metrics, print a summary and
  write evals/reports/report_<suite>_<timestamp>.json
- --record: also persist captured pipeline outputs to evals/.recordings/
- --replay: skip the pipelines entirely and re-score recorded outputs —
  threshold/criteria tuning without spending agent LLM tokens (judge
  calls still happen)

Exit code is non-zero when any gate check or gate metric fails.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

# --- pin the isolated runtime home before ANY deeptutor import ------------
from evals import _env

_env.eval_home()
# ---------------------------------------------------------------------------

from deepeval.test_case import LLMTestCase, ToolCall

from evals.capture import CapturedTurn
from evals.checks import check_chat_turn, check_testcase_run
from evals.metrics import chat_gate_metrics, chat_observation_metrics, testcase_metrics
from evals.reporting import load_recording, measure_all, save_recording
from evals.runners.testcase_runner import CapturedTestCaseRun
from evals.settings_seed import seed_model_catalog


def _load_items(dataset: str) -> list[dict]:
    with open(_env.datasets_root() / dataset, encoding="utf-8") as fh:
        items = list(json.load(fh)["items"])
    limit = _env.max_items()
    return items[:limit] if limit else items


def run_chat_suite(*, record: bool, replay: bool) -> dict:
    from evals.runners.chat_runner import run_chat_item

    results = []
    for item in _load_items("chat_rag.json"):
        entry: dict = {"id": item["id"], "gate_failures": []}
        try:
            if replay:
                turn = load_recording("chat", item["id"], CapturedTurn)
            else:
                turn = asyncio.run(run_chat_item(item))
                if record:
                    save_recording("chat", item["id"], turn)
            check_chat_turn(turn, item)
            tc = LLMTestCase(
                input=item["input"],
                actual_output=turn.actual_output,
                expected_output=item["expected_output"],
                retrieval_context=turn.retrieval_context,
                tools_called=[ToolCall(name=n) for n in turn.tools_called],
                tags=item.get("tags") or [],
            )
            gate = measure_all(chat_gate_metrics(), tc)
            observe = measure_all(chat_observation_metrics(), tc)
            entry["metrics"] = {**gate, **observe}
            entry["gate_failures"] = [n for n, r in gate.items() if not r["success"]]
        except Exception as exc:
            entry["gate_failures"] = [f"exception: {exc}"]
        results.append(entry)
    return {"suite": "chat", "results": results}


def run_testcase_suite(*, record: bool, replay: bool) -> dict:
    from evals.runners.testcase_runner import run_testcase_item

    results = []
    for item in _load_items("testcase_req.json"):
        entry: dict = {"id": item["id"], "gate_failures": []}
        try:
            if replay:
                run = load_recording("testcase", item["id"], CapturedTestCaseRun)
            else:
                run = asyncio.run(run_testcase_item(item))
                if record:
                    save_recording("testcase", item["id"], run)
            check_testcase_run(run, item)
            coverage = "\n".join(
                f"{i + 1}. {c}" for i, c in enumerate(item.get("expected_coverage") or [])
            )
            tc = LLMTestCase(
                input=(
                    f"TEST OBJECTIVE:\n{item['objective']}\n\n"
                    f"REQUIREMENT BRIEF:\n{item['requirement_text']}\n\n"
                    f"EXPECTED BEHAVIORS (must all be covered):\n{coverage}"
                ),
                actual_output=run.rendered_output(),
                tags=item.get("tags") or [],
            )
            scores = measure_all(testcase_metrics(item), tc)
            entry["metrics"] = scores
            entry["gate_failures"] = [n for n, r in scores.items() if not r["success"]]
        except Exception as exc:
            entry["gate_failures"] = [f"exception: {exc}"]
        results.append(entry)
    return {"suite": "testcase", "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run")
    parser.add_argument("--suite", choices=["chat", "testcase", "all"], default="all")
    parser.add_argument("--record", action="store_true", help="persist pipeline outputs")
    parser.add_argument("--replay", action="store_true", help="re-score recorded outputs")
    args = parser.parse_args()

    seed_model_catalog()

    suites = ["chat", "testcase"] if args.suite == "all" else [args.suite]
    reports = []
    for suite in suites:
        runner = run_chat_suite if suite == "chat" else run_testcase_suite
        reports.append(runner(record=args.record, replay=args.replay))

    failed = 0
    for report in reports:
        print(f"\n=== suite: {report['suite']} ===")
        for entry in report["results"]:
            status = "PASS" if not entry["gate_failures"] else "FAIL"
            if entry["gate_failures"]:
                failed += 1
            metric_bits = " ".join(
                f"{name}={r['score']:.2f}"
                for name, r in (entry.get("metrics") or {}).items()
                if isinstance(r.get("score"), (int, float))
            )
            print(f"  [{status}] {entry['id']}  {metric_bits}")
            for failure in entry["gate_failures"]:
                print(f"         gate: {failure}")

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = _env.reports_root() / f"report_{args.suite}_{stamp}.json"
    out.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport written: {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
