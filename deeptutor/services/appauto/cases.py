"""Case-key helpers used by run selectors (the case index itself is not part of App 自动化)."""
from __future__ import annotations

import re
from typing import Any

from .core import s

_ID_RE = re.compile(r"[A-Z]{2,6}-\d{1,6}")
_JS_SPECIAL = re.compile(r"[.*+?^${}()|\[\]\\/]")


def js_escape(text: str) -> str:
    return _JS_SPECIAL.sub(lambda m: "\\" + m.group(0), text)


def grep_for(keys: list[str]) -> str:
    """A set of case ids as a --grep regex. An id may not be followed by another digit (TC-001 must not match TC-0010)."""
    ids = [k for k in keys if _ID_RE.fullmatch(k)]
    titles = [k.split(" › ")[-1].strip() for k in keys if not _ID_RE.fullmatch(k)]
    parts = (["(?:" + "|".join(js_escape(k) for k in ids) + r")(?![\w-])"] if ids else []) + [js_escape(t) for t in titles if t]
    return "|".join(parts)


def clean_keys(raw: Any, limit: int = 500) -> list[str]:
    out = []
    for k in raw if isinstance(raw, list) else []:
        k = s(k, 300).strip()
        if k and k not in out:
            out.append(k)
    return out[:limit]


def reindex(project: dict, version: dict, blob: bytes) -> None:
    return None
