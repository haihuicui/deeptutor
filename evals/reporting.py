"""Score recording for the eval harness.

Every measured metric is appended as one JSON line to
``evals/reports/scores.jsonl`` (gitignored) so ad-hoc runs accumulate a
history; ``evals.run`` additionally writes a per-run aggregate
``report_<suite>_<timestamp>.json``.
"""

from __future__ import annotations

import json
import time
from typing import Any

from evals._env import reports_root


def metric_display_name(metric: Any) -> str:
    name = getattr(metric, "name", None) or getattr(metric, "__name__", None)
    if name and isinstance(name, str) and name != "BaseMetric":
        return name
    return type(metric).__name__


def measure_all(metrics: list, test_case: Any) -> dict[str, dict[str, Any]]:
    """Measure every metric once; return {name: {score, success, reason}}."""
    results: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        name = metric_display_name(metric)
        try:
            metric.measure(test_case)
            results[name] = {
                "score": metric.score,
                "success": metric.is_successful(),
                "reason": getattr(metric, "reason", "") or "",
            }
        except Exception as exc:
            results[name] = {"score": None, "success": False, "reason": f"metric error: {exc}"}
    return results


def record_scores(suite: str, item_id: str, scores: dict[str, dict[str, Any]]) -> None:
    path = reports_root() / "scores.jsonl"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "suite": suite,
                    "item": item_id,
                    "metrics": scores,
                },
                ensure_ascii=False,
            )
            + "\n"
        )


# ---- recordings (shared by evals.run replay and the pytest entry points) --

from dataclasses import asdict as _asdict

from evals._env import recordings_root as _recordings_root


def save_recording(suite: str, item_id: str, captured) -> None:
    path = _recordings_root() / suite / f"{item_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_asdict(captured), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_recording(suite: str, item_id: str, cls):
    path = _recordings_root() / suite / f"{item_id}.json"
    if not path.exists():
        raise RuntimeError(f"no recording at {path}; run with --record first")
    return cls(**json.loads(path.read_text(encoding="utf-8")))
