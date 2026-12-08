"""Traffic recording → interface assets + flow draft (design §5.1).

Sources: Playwright traces kept by web-automation executions (``*.network``
resource snapshots are HAR entries) — XHR/fetch calls are turned into
interface definitions and a "real flow" scenario draft via
:func:`importers.har_entries_to_result`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import zipfile

from deeptutor.services.apiauto.importers import ImportResult, har_entries_to_result

_MAX_BODY = 200_000
_API_MIME = ("json", "xml", "text/plain", "graphql")


def _resource(zf: zipfile.ZipFile, sha1: str | None) -> str | None:
    if not sha1:
        return None
    for name in (f"resources/{sha1}", sha1):
        if name in zf.namelist():
            info = zf.getinfo(name)
            if info.file_size > _MAX_BODY:
                return None
            try:
                return zf.read(name).decode("utf-8")
            except UnicodeDecodeError:
                return None
    return None


def entries_from_trace(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if not name.endswith(".network"):
                continue
            for line in zf.read(name).decode("utf-8", "replace").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                snap = event.get("snapshot") or {}
                req = dict(snap.get("request") or {})
                resp = dict(snap.get("response") or {})
                if not req.get("url"):
                    continue
                rtype = str(snap.get("_resourceType") or "")
                mime = str((resp.get("content") or {}).get("mimeType") or "")
                if rtype and rtype not in ("xhr", "fetch"):
                    continue
                if not rtype and not any(m in mime for m in _API_MIME):
                    continue
                post = dict(req.get("postData") or {})
                if post and not post.get("text") and post.get("_sha1"):
                    post["text"] = _resource(zf, post.get("_sha1")) or ""
                    req["postData"] = post
                content = dict(resp.get("content") or {})
                if not content.get("text") and content.get("_sha1"):
                    content["text"] = _resource(zf, content.get("_sha1")) or ""
                    resp["content"] = content
                entries.append({"request": req, "response": resp, "startedDateTime": snap.get("startedDateTime"),
                                "time": snap.get("time")})
    entries.sort(key=lambda e: str(e.get("startedDateTime") or ""))
    return entries


def import_from_trace(path: Path, *, title: str = "recording") -> ImportResult:
    return har_entries_to_result(entries_from_trace(path), kind="recording", title=title)


__all__ = ["entries_from_trace", "import_from_trace"]
