"""Where an expected value comes from (P2-C) — expectation sources, the
business-rule knowledge base and "待确认" (pending) expectations.

Every assertion written by AI carries metadata next to the check itself::

    {jsonpath: $.data.qty, equals: 2, source: request}
    {jsonpath: $.data.status, equals: PAID, source: requirement, ref: R3}
    {jsonpath: $.data.items[0].price, equals: 99, source: observed, pending: true}

``source``
    doc          the interface document (enum, example, description)
    requirement  a rule of the service's business-rule knowledge base (``ref`` = rule id)
    request      the value was sent in this case's own request (echo)
    convention   generic HTTP / envelope semantics (status, business success code)
    example      an illustrative value of the document (not a rule)
    observed     copied from an actual response
    reviewed     confirmed by a person (was pending)

The platform does not take the model's word for it: a claimed ``doc`` /
``requirement`` / ``request`` source is checked against the document, the rule
text and the request. Literal business values that cannot be traced to any of
them are marked ``pending: true`` — **待确认**. A pending expectation

* does not count toward the assertion strength (so it cannot satisfy the
  publish gate),
* never produces a "suspected defect" when it fails (→ 待确认期望 / uncertain),
* is confirmed (``pending`` removed, ``source: reviewed``) or rejected (removed)
  by a person, audited.

Metadata keys are not part of the business expectation itself
(``dsl.ASSERT_META_KEYS``), so repairs may not change checks but tags survive.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

SOURCES = ("doc", "requirement", "request", "convention", "example", "observed", "reviewed")
TRUSTED = {"doc", "requirement", "request", "reviewed"}
_STRUCTURAL_OPS = {"exists", "not_null", "type"}
_LITERAL_OPS = ("equals", "not_equals", "contains", "not_contains", "in", "not_in", "regex", "starts_with", "ends_with",
                "length", "gt", "gte", "lt", "lte")
_VAR = re.compile(r"\{\{.*?\}\}")
_RULE_ID = re.compile(r"^\s*(?:[-*•]\s*)?([A-Za-z]{1,6}[-_]?\d{1,4})\s*[:：.、)\s]\s*(.+)$")
MAX_RULES_CHARS = 8000


# ---------------------------------------------------------------------------
# Business-rule knowledge base (per service)
# ---------------------------------------------------------------------------


def parse_rules(text: str) -> list[dict[str, str]]:
    """Free text → ``[{"id": "R1", "text": ...}]``. Lines that start with an id
    (``R3:`` / ``BR-12`` / ``ORD_2.``) keep it; other non-empty lines are numbered."""
    out: list[dict[str, str]] = []
    used: set[str] = set()
    n = 0
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _RULE_ID.match(line)
        if m and m.group(1).upper() not in used:
            rid, body = m.group(1).upper(), m.group(2).strip()
        else:
            n += 1
            while f"R{n}" in used:
                n += 1
            rid, body = f"R{n}", line.lstrip("-*• ").strip()
        used.add(rid)
        out.append({"id": rid, "text": body})
    return out


def service_rules(store: Any, *, service_ids: set[int] | None = None, names: set[str] | None = None) -> dict[str, list[dict[str, str]]]:
    """Rules of the selected services → ``{service name: rules}`` (non-empty only)."""
    out: dict[str, list[dict[str, str]]] = {}
    for s in store.api_list_services():
        if service_ids is not None and s["id"] not in service_ids and not (names and s["name"] in names):
            continue
        if service_ids is None and names is not None and s["name"] not in names:
            continue
        rules = parse_rules(str((s.get("meta") or {}).get("business_rules") or ""))
        if rules:
            out[s["name"]] = rules
    return out


def rules_prompt(rules_by_service: dict[str, list[dict[str, str]]], limit: int = MAX_RULES_CHARS) -> str:
    if not rules_by_service:
        return ""
    lines = ["业务规则知识库（期望值依据；引用时写 source: requirement, ref: 规则编号）："]
    for name, rules in rules_by_service.items():
        lines.append(f"[服务 {name}]")
        lines.extend(f"{r['id']}: {r['text']}" for r in rules)
    return "\n".join(lines)[:limit]


SOURCE_BRIEF = (
    "每条断言必须标注期望值来源 source（可附 ref）：doc（接口文档：枚举/示例/描述）、requirement（业务规则知识库，ref 写规则编号）、"
    "request（等于本用例请求里发送的值）、convention（HTTP/业务成功码等通用约定）、example（文档示例值）、observed（从实际响应抄来的值）。"
    "没有依据的具体业务值不要编造；确实需要时标 observed，平台会标记为“待确认”交由人工确认。"
)


# ---------------------------------------------------------------------------
# Per-assertion analysis
# ---------------------------------------------------------------------------


def _literal(a: dict[str, Any]) -> tuple[str, Any] | None:
    """(op, expected) of a value check whose expected value is a literal (no template)."""
    for op in _LITERAL_OPS:
        if op in a:
            v = a[op]
            if isinstance(v, str) and _VAR.search(v):
                return None
            if isinstance(v, list) and any(isinstance(x, str) and _VAR.search(x) for x in v):
                return None
            return op, v
    return None


def needs_basis(a: dict[str, Any], code_paths: set[str] | None = None) -> bool:
    """Whether an assertion states a *business value* that must be traceable.

    Status / header / latency / schema / structural checks, business-code
    checks (convention of the envelope) and checks against variables do not."""
    from deeptutor.services.apiauto.envelope import is_code_path

    if not isinstance(a, dict):
        return False
    if any(k in a for k in ("status", "header", "latency_ms", "schema", "contract", "snapshot", "script")):
        return False
    if "expr" in a:
        return False  # expressions compare variables (state changes) — checked against the case itself
    path = str(a.get("jsonpath") or a.get("jmespath") or "")
    if not path and "body" not in a:
        return False
    if path and is_code_path(path, code_paths):
        return False
    if any(k in a for k in _STRUCTURAL_OPS) and _literal(a) is None:
        return False
    lit = _literal(a)
    if lit is None:
        return False
    op, v = lit
    if op in ("length", "gt", "gte", "lt", "lte") and isinstance(v, (int, float)) and v in (0, 1):
        return False  # "not empty" / "positive" style bounds are structural
    return True


def _values(v: Any) -> list[Any]:
    return list(v) if isinstance(v, list) else [v]


def _scalar_strings(obj: Any, out: set[str], depth: int = 0) -> set[str]:
    if depth > 6:
        return out
    if isinstance(obj, dict):
        for x in obj.values():
            _scalar_strings(x, out, depth + 1)
    elif isinstance(obj, list):
        for x in obj[:200]:
            _scalar_strings(x, out, depth + 1)
    elif obj is not None and not isinstance(obj, bool):
        out.add(str(obj))
    return out


def _request_values(case: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for phase in ("setup", "steps"):
        for step in case.get(phase) or []:
            req = step.get("request") or {}
            for k in ("path_params", "params", "json", "form", "graphql"):
                _scalar_strings(req.get(k), out)
    for k, v in (case.get("variables") or {}).items():
        _scalar_strings(v, out)
    return out


def _in_text(value: Any, text: str) -> bool:
    s = str(value).strip()
    if not s:
        return False
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return re.search(rf"(?<![\w.]){re.escape(s)}(?![\w])", text) is not None
    return s.lower() in text.lower()


def verify_sources(case: dict[str, Any], *, defs: list[dict[str, Any]], rules: list[dict[str, str]],
                   code_paths: set[str] | None = None, only_new: set[int] | None = None) -> dict[str, Any]:
    """Normalise and check the source tags of the main steps' assertions *in place*.

    ``only_new`` — ``id()`` of assertion dicts to treat (others are left untouched,
    e.g. when strengthening an existing case). Returns counts and notes."""
    doc_text = json.dumps([{k: d.get(k) for k in ("summary", "description", "params", "body", "responses")} for d in defs],
                          ensure_ascii=False, default=str)
    rule_text = {r["id"].upper(): r["text"] for r in rules}
    req_values = _request_values(case)
    stats: dict[str, Any] = {"tagged": 0, "pending": 0, "downgraded": 0, "notes": [], "verified_ids": set()}
    for i, step in enumerate(case.get("steps") or []):
        for a in step.get("assert") or []:
            if not isinstance(a, dict) or (only_new is not None and id(a) not in only_new):
                continue
            src = str(a.get("source") or "").strip().lower()
            if src not in SOURCES:
                src = "convention" if not needs_basis(a, code_paths) else ("observed" if src in ("response", "actual") else "")
            if not needs_basis(a, code_paths):
                a["source"] = src or "convention"
                a.pop("pending", None)
                stats["tagged"] += 1
                continue
            lit = _literal(a)
            values = _values(lit[1]) if lit else []
            ok = False
            if src == "request":
                ok = bool(values) and all(str(v) in req_values for v in values)
            elif src == "doc":
                ok = bool(values) and all(_in_text(v, doc_text) for v in values)
            elif src == "requirement":
                ref = str(a.get("ref") or "").strip().upper()
                body = rule_text.get(ref, "")
                ok = bool(body) and all(_in_text(v, body) for v in values)
            elif src == "reviewed":
                ok = True
            if not ok and values and all(str(v) in req_values for v in values):
                src, ok = "request", True  # a request echo is provable whatever tag the model picked
            if not ok and src in ("request", "doc", "requirement"):
                stats["downgraded"] += 1
                stats["notes"].append(f"步骤{i + 1} {a.get('jsonpath') or a.get('jmespath') or ''}: 声称来源 {src} 无法核实，标记待确认")
            a["source"] = src or "observed"
            if ok:
                a.pop("pending", None)
                if src in ("doc", "requirement"):
                    stats["verified_ids"].add(id(a))  # the literal value was found in the doc / rule text
            else:
                a["pending"] = True
                stats["pending"] += 1
            stats["tagged"] += 1
    stats["notes"] = stats["notes"][:8]
    return stats


# ---------------------------------------------------------------------------
# Listing / confirming pending expectations
# ---------------------------------------------------------------------------


def assertion_key(step_index: int, assert_index: int) -> str:
    return f"{step_index}.{assert_index}"


def list_expectations(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Main-step assertions with their source metadata (for review UIs)."""
    out = []
    for i, step in enumerate(case.get("steps") or []):
        for j, a in enumerate(step.get("assert") or []):
            if not isinstance(a, dict):
                continue
            check = {k: v for k, v in a.items() if k not in ("source", "ref", "pending")}
            out.append({"key": assertion_key(i, j), "step": step.get("name") or f"step {i + 1}", "check": check,
                        "source": a.get("source") or "", "ref": a.get("ref") or "", "pending": bool(a.get("pending"))})
    return out


def pending_count(case: dict[str, Any]) -> int:
    return sum(1 for s in case.get("steps") or [] for a in s.get("assert") or [] if isinstance(a, dict) and a.get("pending"))


def resolve(case: dict[str, Any], keys: list[str] | None, action: str, *, actor: str = "") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """confirm → ``pending`` removed, ``source: reviewed`` (the original source kept in ``ref``);
    reject → the assertion is removed. ``keys`` None = every pending expectation.
    Returns (new case, changed expectations)."""
    if action not in ("confirm", "reject"):
        raise ValueError("action must be confirm or reject")
    new = copy.deepcopy(case)
    wanted = set(keys) if keys else None
    changed: list[dict[str, Any]] = []
    for i, step in enumerate(new.get("steps") or []):
        kept = []
        for j, a in enumerate(step.get("assert") or []):
            key = assertion_key(i, j)
            hit = isinstance(a, dict) and a.get("pending") and (wanted is None or key in wanted)
            if not hit:
                kept.append(a)
                continue
            changed.append({"key": key, "check": {k: v for k, v in a.items() if k not in ("source", "ref", "pending")},
                            "source": a.get("source")})
            if action == "confirm":
                a = dict(a)
                a.pop("pending", None)
                prior = a.get("source") or "observed"
                a["source"] = "reviewed"
                a["ref"] = f"{actor or 'user'} 确认（原来源 {prior}）"[:120]
                kept.append(a)
        step["assert"] = kept
    return new, changed


__all__ = ["SOURCES", "SOURCE_BRIEF", "TRUSTED", "list_expectations", "needs_basis", "parse_rules", "pending_count",
           "resolve", "rules_prompt", "service_rules", "verify_sources"]
