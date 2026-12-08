"""Server-wide API-automation settings (``settings/apiauto.json``, admin only)."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import threading
from typing import Any

from deeptutor.services.path_service import PathService

DEFAULTS: dict[str, Any] = {
    # Hosts / CIDRs every environment may call in addition to its own service map.
    "egress_allow": [],
    # AI budgets (tokens). A generation job stops calling the model — and falls
    # back to rules only — once either budget is exhausted.
    "ai_job_budget_tokens": 200_000,
    "ai_daily_budget_tokens": 1_000_000,
    # Repair rounds of the validation loop (design §5.4: at most 2).
    "repair_rounds": 2,
    # Flaky detection window (last N verdicts of the same case version).
    "flaky_window": 10,
    # Quarantine flaky cases automatically (off: only tag them).
    "auto_quarantine": False,
    # Network-level retries of one request (connection errors, 502/503/504).
    "network_retries": 1,
    # Response bodies stored per step (bytes).
    "max_body_bytes": 65_536,
    # Latency drift alert threshold vs. the P95 baseline (ratio).
    "latency_drift_ratio": 0.3,
    # API cases of one execution run concurrently (the env QPS limit still applies).
    "api_parallel": 8,
    # Publish gate: cases of these priorities need at least this assertion strength
    # (none | status | business | data | cross) to be published ("none" disables the gate).
    "publish_min_strength": "business",
    "publish_gate_priorities": ["P0", "P1"],
}

_lock = threading.Lock()


def _path() -> Path:
    return PathService.get_instance().get_settings_dir() / "apiauto.json"


def _sanitize(data: dict[str, Any]) -> dict[str, Any]:
    def clamp(key: str, low: float, high: float) -> None:
        try:
            data[key] = type(DEFAULTS[key])(max(low, min(high, float(data.get(key, DEFAULTS[key])))))
        except (TypeError, ValueError):
            data[key] = DEFAULTS[key]

    data["egress_allow"] = [str(x).strip() for x in data.get("egress_allow") or [] if str(x).strip()][:200]
    clamp("ai_job_budget_tokens", 1_000, 5_000_000)
    clamp("ai_daily_budget_tokens", 1_000, 50_000_000)
    clamp("repair_rounds", 0, 2)
    clamp("flaky_window", 3, 50)
    clamp("network_retries", 0, 3)
    clamp("max_body_bytes", 4_096, 1_048_576)
    clamp("latency_drift_ratio", 0.05, 5)
    clamp("api_parallel", 1, 32)
    data["auto_quarantine"] = bool(data.get("auto_quarantine"))
    if data.get("publish_min_strength") not in ("none", "status", "business", "data", "cross"):
        data["publish_min_strength"] = DEFAULTS["publish_min_strength"]
    pri = data.get("publish_gate_priorities")
    data["publish_gate_priorities"] = [str(x).strip() for x in pri if str(x).strip()][:10] if isinstance(pri, list) else list(DEFAULTS["publish_gate_priorities"])
    return {k: data[k] for k in DEFAULTS}


def load_api_settings() -> dict[str, Any]:
    path = _path()
    with _lock:
        try:
            raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            raw = {}
    return _sanitize({**copy.deepcopy(DEFAULTS), **(raw if isinstance(raw, dict) else {})})


def save_api_settings(patch: dict[str, Any]) -> dict[str, Any]:
    merged = _sanitize({**load_api_settings(), **(patch or {})})
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    return merged


__all__ = ["DEFAULTS", "load_api_settings", "save_api_settings"]
