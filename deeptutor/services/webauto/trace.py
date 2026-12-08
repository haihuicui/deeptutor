"""Server-side Playwright trace reader — R3.

The official trace viewer needs a Service Worker, i.e. a *secure context*
(HTTPS or localhost). Deployments reached over plain ``http://<ip>`` cannot
use it, so we parse ``trace.zip`` here and render a timeline in our own UI:

* actions  — from ``*.trace`` before/after events (api name, selector,
  duration, error), each paired with the nearest screencast frame;
* network  — from ``*.network`` resource snapshots (method, url, status, ms);
* console  — console messages and page errors.

The zip is read lazily with ``zipfile``; nothing is extracted to disk.
"""

from __future__ import annotations

import bisect
import json
from pathlib import Path
import re
from typing import Any
import zipfile

_SHA_RE = re.compile(r"^[A-Za-z0-9._@-]{8,200}$")
_MAX_ACTIONS = 400
_MAX_NETWORK = 300


def _iter_jsonl(zf: zipfile.ZipFile, name: str):
    with zf.open(name) as handle:
        for raw in handle:
            raw = raw.strip()
            if not raw:
                continue
            try:
                yield json.loads(raw)
            except json.JSONDecodeError:
                continue


def _selector(params: dict[str, Any]) -> str:
    for key in ("selector", "url", "expression", "key", "text", "value"):
        value = params.get(key)
        if isinstance(value, str) and value:
            return value[:300]
    return ""


def read_trace(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        befores: dict[str, dict[str, Any]] = {}
        afters: dict[str, dict[str, Any]] = {}
        frames: list[tuple[float, str]] = []
        console: list[dict[str, Any]] = []
        steps: dict[str, dict[str, Any]] = {}
        context: dict[str, Any] = {}
        for name in names:
            if not name.endswith(".trace"):
                continue
            for event in _iter_jsonl(zf, name):
                kind = event.get("type")
                if kind == "context-options" and not context:
                    context = {
                        "browser": event.get("browserName"),
                        "viewport": (event.get("options") or {}).get("viewport"),
                        "base_url": (event.get("options") or {}).get("baseURL"),
                    }
                elif kind == "before":
                    befores[str(event.get("callId"))] = event
                elif kind == "after":
                    afters[str(event.get("callId"))] = event
                elif kind == "screencast-frame":
                    # Older traces reference ``resources/<sha1>``; newer ones a
                    # ``screencast/<page>-<ts>.jpeg`` member via ``file``.
                    ref = str(event.get("sha1") or "") or str(event.get("file") or "").rsplit("/", 1)[-1]
                    if ref:
                        frames.append((float(event.get("timestamp") or 0), ref))
                elif kind == "console":
                    console.append(
                        {
                            "type": event.get("messageType") or "log",
                            "text": str(event.get("text") or "")[:1000],
                            "time": event.get("time"),
                        }
                    )
                elif kind == "event" and event.get("method") == "pageError":
                    err = (event.get("params") or {}).get("error") or {}
                    console.append(
                        {"type": "pageerror", "text": str(err.get("message") or err)[:1000], "time": event.get("time")}
                    )
                elif kind == "error":
                    console.append({"type": "error", "text": str(event.get("message") or "")[:1000], "time": None})
        frames.sort()
        frame_times = [f[0] for f in frames]

        def frame_at(ts: float | None) -> str:
            if not frames or ts is None:
                return ""
            idx = bisect.bisect_right(frame_times, ts) - 1
            return frames[max(0, idx)][1]

        actions: list[dict[str, Any]] = []
        for call_id, before in befores.items():
            after = afters.get(call_id, {})
            api = before.get("apiName") or before.get("title") or f"{before.get('class', '')}.{before.get('method', '')}"
            # Skip internal plumbing calls that clutter the timeline.
            if before.get("class") in ("Tracing", "BrowserContext") and before.get("method") in (
                "tracingStart",
                "tracingStartChunk",
                "tracingStopChunk",
                "tracingStop",
                "addInitScript",
            ):
                continue
            start = before.get("startTime") or before.get("wallTime")
            end = after.get("endTime")
            error = after.get("error") or {}
            if isinstance(error, dict):
                error = (error.get("error") or {}).get("message") or error.get("message") or ""
            actions.append(
                {
                    "id": call_id,
                    "title": str(api)[:200],
                    "selector": _selector(before.get("params") or {}),
                    "start": start,
                    "duration_ms": round(float(end) - float(start), 1) if start is not None and end else None,
                    "error": str(error or "")[:2000],
                    "frame": frame_at(float(end) if end else (float(start) if start is not None else None)),
                }
            )
        actions.sort(key=lambda a: float(a["start"] or 0))
        t0 = float(actions[0]["start"] or 0) if actions else 0.0
        for action in actions:
            if action["start"] is not None:
                action["offset_ms"] = round(float(action["start"]) - t0, 1)

        network: list[dict[str, Any]] = []
        for name in names:
            if not name.endswith(".network"):
                continue
            for event in _iter_jsonl(zf, name):
                snap = event.get("snapshot") or {}
                request = snap.get("request") or {}
                response = snap.get("response") or {}
                if not request.get("url"):
                    continue
                network.append(
                    {
                        "method": request.get("method"),
                        "url": str(request.get("url"))[:500],
                        "status": response.get("status"),
                        "type": (response.get("content") or {}).get("mimeType") or "",
                        "time_ms": round(float(snap.get("time") or 0), 1),
                    }
                )
        failed_first = sorted(network, key=lambda n: (0 if (n["status"] or 0) >= 400 or n["status"] in (None, -1) else 1))
        return {
            "context": context,
            "actions": actions[:_MAX_ACTIONS],
            "network": failed_first[:_MAX_NETWORK],
            "network_total": len(network),
            "console": console[:200],
            "frames": len(frames),
            "steps": list(steps.values()),
        }


def read_resource(path: Path, sha1: str) -> tuple[bytes, str] | None:
    if not _SHA_RE.match(sha1):
        return None
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        member = next((m for m in (f"resources/{sha1}", f"screencast/{sha1}") if m in names), None)
        if member is None:
            return None
        data = zf.read(member)
    media = "image/jpeg"
    if sha1.endswith(".png") or data[:8] == b"\x89PNG\r\n\x1a\n":
        media = "image/png"
    return data, media


__all__ = ["read_resource", "read_trace"]
