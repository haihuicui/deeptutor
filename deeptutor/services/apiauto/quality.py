"""Assertion strength of a case (P1-D) — how much of the business a passing
case actually proves:

0 none      no assertion at all
Expectations marked ``pending`` (待确认, P2-C) are not counted until confirmed.

1 status    HTTP status / headers / latency / schema / "field exists" only
2 business  the business result code is checked (explicitly, or implicitly by the
            service's business success rule for positive steps)
3 data      business data values are checked (echo, equality, filters, lengths…)
4 cross     a later step checks data produced by an earlier step
            (read-after-write, delete → not found, chained ids)

Used by the case list (badge + filter), the overview (distribution) and the
publish gate (P0/P1 cases need at least ``business`` by default).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from deeptutor.services.apiauto.envelope import is_code_path

LEVELS = ("none", "status", "business", "data", "cross")
_VALUE_OPS = {"equals", "not_equals", "contains", "not_contains", "regex", "length", "gt", "gte", "lt", "lte", "in", "not_in",
              "starts_with", "ends_with", "empty"}
_VAR = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")


def level_index(name: str) -> int:
    return LEVELS.index(name) if name in LEVELS else 0


def _op(a: dict[str, Any]) -> str:
    for op in _VALUE_OPS | {"exists", "not_null", "type"}:
        if op in a:
            return op
    return ""


def _vars_in(value: Any) -> set[str]:
    if isinstance(value, str):
        return {m.split(".")[0] for m in _VAR.findall(value)}
    if isinstance(value, dict):
        return set().union(*(_vars_in(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_vars_in(v) for v in value)) if value else set()
    return set()


def _is_code_path(path: str, code_paths: set[str]) -> bool:
    return is_code_path(path, code_paths)


def assess(case: dict[str, Any], *, code_paths: set[str] | None = None, implicit_business: bool = False) -> dict[str, Any]:
    """``{"level": name, "index": 0-4, "reasons": [...]}`` for a parsed DSL case."""
    code_paths = code_paths or set()
    best = 0
    reasons: list[str] = []
    produced: set[str] = set()
    positive_step = False
    pending = 0

    def bump(level: int, why: str) -> None:
        nonlocal best
        if level > best:
            best = level
        if why not in reasons:
            reasons.append(why)

    for phase in ("setup", "steps"):
        for step in case.get(phase) or []:
            asserts = [a for a in step.get("assert") or [] if isinstance(a, dict)]
            if phase == "steps":
                if not any("status" in a and str(a["status"]).startswith(("4", "5", "[4", "[40")) for a in asserts):
                    positive_step = True
                for a in asserts:
                    if a.get("pending"):
                        pending += 1  # 待确认 (P2-C): proves nothing until a person confirms it
                        continue
                    op = _op(a)
                    if "status" in a or "header" in a or "latency_ms" in a or "schema" in a:
                        bump(1, "状态码/结构")
                        continue
                    path = str(a.get("jsonpath") or a.get("jmespath") or "")
                    if path:
                        if _is_code_path(path, code_paths) and op in ("equals", "in", "not_equals", "not_in"):
                            bump(2, "业务码")
                            continue
                        if op in _VALUE_OPS:
                            refs = _vars_in(a.get(op)) & produced
                            if refs:
                                bump(4, "跨步骤数据（" + "、".join(sorted(refs))[:40] + "）")
                            else:
                                bump(3, "业务数据")
                        else:
                            bump(1, "字段存在")
                        continue
                    if "expr" in a:
                        names = set(re.findall(r"[A-Za-z_]\w*", str(a["expr"]))) & produced
                        if names:
                            bump(4, "状态变化/跨步骤（" + "、".join(sorted(names))[:40] + "）")
                        else:
                            bump(3, "业务数据")
                        continue
                    if "body" in a or "script" in a or "snapshot" in a:
                        bump(3, "业务数据")
            for var in (step.get("extract") or {}):
                produced.add(str(var))
    # a later step reading what an earlier step wrote ("delete → 404", read-after-write)
    steps = case.get("steps") or []
    if len(steps) >= 2 and best >= 1:
        writes = [i for i, s in enumerate(steps) if str(s.get("api") or "").split(" ")[0] in ("POST", "PUT", "PATCH", "DELETE")]
        reads = [i for i, s in enumerate(steps) if str(s.get("api") or "").startswith("GET ") and (s.get("assert") or [])]
        if writes and any(r > writes[0] for r in reads) and produced & set().union(*(_vars_in(s.get("request")) for s in steps)):
            bump(4, "写后读校验")
    if implicit_business and positive_step and best < 2:
        bump(2, "业务成功约定（隐式）")
    if best == 0:
        reasons = ["无断言"] if not pending else ["仅有待确认的期望"]
    out: dict[str, Any] = {"level": LEVELS[best], "index": best, "reasons": reasons[:4]}
    if pending:
        out["pending"] = pending
    return out


class StrengthIndex:
    """Strength of stored cases, with the services' business rules resolved once."""

    _cache: dict[tuple[str, str], dict[str, Any]] = {}

    def __init__(self, store: Any) -> None:
        from deeptutor.services.apiauto.envelope import normalize

        self.by_id: dict[int, tuple[set[str], bool]] = {}
        self.by_name: dict[str, tuple[set[str], bool]] = {}
        for s in store.api_list_services():
            env = normalize((s.get("meta") or {}).get("envelope"))
            info = ({env["code_path"]}, bool(env.get("enforce"))) if env else (set(), False)
            self.by_id[s["id"]] = info
            self.by_name[s["name"]] = info

    def of(self, row: dict[str, Any]) -> dict[str, Any]:
        from deeptutor.services.apiauto.dsl import DslError, parse_case

        if row.get("kind") != "dsl" or not row.get("content"):
            return {"level": "none", "index": 0, "reasons": ["非 DSL 用例"], "unknown": True}
        # content-addressed (ids repeat across user stores); the service rule is part of the key
        sid = row.get("service_id")
        key = (hashlib.sha1(row["content"].encode("utf-8", "replace")).hexdigest(), str(self.by_id.get(sid) if sid else None))
        hit = self._cache.get(key)
        if hit is not None and sid:
            return hit
        try:
            case = parse_case(row["content"])
        except DslError:
            return {"level": "none", "index": 0, "reasons": ["DSL 无法解析"]}
        info = self.by_id.get(row.get("service_id")) or self.by_name.get(str(case.get("service") or "")) or (set(), False)
        out = assess(case, code_paths=info[0], implicit_business=info[1])
        if len(self._cache) > 20_000:
            self._cache.clear()
        self._cache[key] = out
        return out


__all__ = ["LEVELS", "StrengthIndex", "assess", "level_index"]
