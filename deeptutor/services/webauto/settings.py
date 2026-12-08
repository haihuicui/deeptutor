"""Admin-level web-automation settings (``data/user/settings/webauto.json``).

Global (not per user): execution concurrency, sandbox limits and
notification channels are properties of the *server*, managed from
``/settings/automation`` by an admin.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import threading
from typing import Any

from deeptutor.services.path_service import PathService

DEFAULTS: dict[str, Any] = {
    # Parallel script executions across all runs (2-core server → 2).
    "max_parallel": 2,
    # Hard wall-clock limit per script attempt.
    "timeout_s": 180,
    # Cached login state lifetime (hours) before re-login.
    "login_state_ttl_h": 12,
    # Artefact retention (days); older run artefacts are purged.
    "artifacts_keep_days": 30,
    # Public origin used to build report links in notifications.
    "public_base_url": "",
    "sandbox": {
        # auto  → use the low-privilege user when the server runs as root
        #         and the user exists; otherwise run in-process (dev mode)
        # on    → require it (fail runs when unavailable)
        # off   → never
        "mode": "auto",
        "user": "dtrunner",
        "root": "/var/lib/deeptutor-runner",
        "memory_mb": 1536,
        "cpu_percent": 150,
        "tasks_max": 512,
    },
    # [{id, name, type: wecom|dingtalk|feishu|generic, url}]
    "notify_channels": [],
}

_lock = threading.Lock()


def _settings_path() -> Path:
    return PathService.get_instance().get_settings_dir() / "webauto.json"


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings() -> dict[str, Any]:
    path = _settings_path()
    with _lock:
        try:
            raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            raw = {}
    return _sanitize(_merge(DEFAULTS, raw))


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    merged = _sanitize(_merge(load_settings(), patch or {}))
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    return merged


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _sanitize(data: dict[str, Any]) -> dict[str, Any]:
    data["max_parallel"] = _clamp(data.get("max_parallel"), 1, 8, 2)
    data["timeout_s"] = _clamp(data.get("timeout_s"), 30, 1800, 180)
    data["login_state_ttl_h"] = _clamp(data.get("login_state_ttl_h"), 1, 168, 12)
    data["artifacts_keep_days"] = _clamp(data.get("artifacts_keep_days"), 1, 365, 30)
    data["public_base_url"] = str(data.get("public_base_url") or "").strip().rstrip("/")
    sandbox = data.get("sandbox") or {}
    sandbox["mode"] = sandbox.get("mode") if sandbox.get("mode") in ("auto", "on", "off") else "auto"
    sandbox["user"] = str(sandbox.get("user") or "dtrunner").strip()
    sandbox["root"] = str(sandbox.get("root") or "/var/lib/deeptutor-runner").strip()
    sandbox["memory_mb"] = _clamp(sandbox.get("memory_mb"), 256, 16384, 1536)
    sandbox["cpu_percent"] = _clamp(sandbox.get("cpu_percent"), 10, 800, 150)
    sandbox["tasks_max"] = _clamp(sandbox.get("tasks_max"), 64, 4096, 512)
    data["sandbox"] = sandbox
    channels = []
    for item in data.get("notify_channels") or []:
        if not isinstance(item, dict) or not str(item.get("url") or "").startswith(("http://", "https://")):
            continue
        channels.append(
            {
                "id": str(item.get("id") or "").strip() or f"ch{len(channels) + 1}",
                "name": str(item.get("name") or "").strip() or "webhook",
                "type": item.get("type") if item.get("type") in ("wecom", "dingtalk", "feishu", "generic") else "generic",
                "url": str(item["url"]).strip(),
            }
        )
    data["notify_channels"] = channels
    return data


__all__ = ["DEFAULTS", "load_settings", "save_settings"]
