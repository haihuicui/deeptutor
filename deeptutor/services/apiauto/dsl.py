"""Declarative API case DSL (YAML) — parsing, validation, normalisation.

Shape (see the design doc §4.1)::

    name: 下单后可查询到订单
    tags: [order, smoke]
    priority: P0
    requirement_ref: REQ-PAY-003
    test_points: [12]
    service: order            # default service for relative URLs
    auth: buyer_login          # auth profile of the environment ("none" = anonymous)
    variables: {qty: 2}
    data:                      # data-driven rows (one iteration each)
      - {qty: 1, expect_code: 0}
    setup: [ <step> ]
    steps: [ <step> ]
    teardown: [ <step> ]       # always runs

Step::

    name: 创建订单
    api: POST /orders          # binds an interface asset (coverage + contract)
    when: "{{expect_code}} == 0"
    request:
      method: POST
      url: "{{svc.order}}/orders"   # or a path relative to the service
      path_params: {id: 1}
      params: {page: 1}
      headers: {X-Trace: abc}
      json: {...} | form: {...} | body: "raw" | graphql: {query, variables, operation_name}
      timeout_s: 10
    auth: none
    extract: {order_id: "$.data.id", token: {header: access-token}}
    assert:
      - status: 200
      - {jsonpath: "$.code", equals: 0}
    sleep_ms: 0
"""

from __future__ import annotations

import copy
from typing import Any

import jsonschema
import yaml

# metadata next to a check (P2-C expectation sources) — not part of the business expectation
ASSERT_META_KEYS = ("message", "name", "source", "ref", "pending")
_ASSERT_KEYS = {"status", "header", "jsonpath", "jmespath", "schema", "latency_ms", "snapshot", "expr", "script", "body", "contract"}
_REQUEST_BODY_KEYS = ("json", "form", "body", "graphql", "multipart")

STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "api": {"type": "string"},
        "when": {},
        "auth": {"type": ["string", "null"]},
        "request": {
            "type": "object",
            "properties": {
                "method": {"type": "string"},
                "url": {"type": "string"},
                "path_params": {"type": "object"},
                "params": {"type": "object"},
                "headers": {"type": "object"},
                "json": {},
                "form": {"type": "object"},
                "body": {"type": ["string", "null"]},
                "graphql": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                "timeout_s": {"type": "number"},
                "follow_redirects": {"type": "boolean"},
            },
        },
        "extract": {"type": "object"},
        "assert": {"type": "array", "items": {"type": "object"}},
        "sleep_ms": {"type": "number"},
    },
    "anyOf": [{"required": ["request"]}, {"required": ["api"]}],
}

CASE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "tags": {"type": "array", "items": {"type": ["string", "number"]}},
        "priority": {"type": "string"},
        "requirement_ref": {"type": ["string", "null"]},
        "test_points": {"type": "array"},
        "service": {"type": ["string", "null"]},
        "auth": {"type": ["string", "null"]},
        "variables": {"type": "object"},
        "data": {"type": "array", "items": {"type": "object"}},
        "setup": {"type": "array", "items": STEP_SCHEMA},
        "steps": {"type": "array", "items": STEP_SCHEMA, "minItems": 1},
        "teardown": {"type": "array", "items": STEP_SCHEMA},
        "timeout_s": {"type": "number"},
        "confidence": {"type": "number"},
        "intent": {"type": "string"},
    },
    "required": ["name", "steps"],
}


class DslError(ValueError):
    def __init__(self, message: str, issues: list[str] | None = None) -> None:
        super().__init__(message)
        self.issues = issues or [message]


def parse_case(text: str) -> dict[str, Any]:
    """YAML text → validated case dict (raises :class:`DslError`)."""
    try:
        data = yaml.safe_load(text or "")
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise DslError(f"YAML syntax error{where}: {getattr(exc, 'problem', None) or exc}") from exc
    return validate_case(data)


def validate_case(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise DslError("case must be a YAML mapping with at least `name` and `steps`")
    validator = jsonschema.Draft7Validator(CASE_SCHEMA)
    issues = [f"{'/'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}" for err in validator.iter_errors(data)]
    for phase in ("setup", "steps", "teardown"):
        steps = data.get(phase)
        if not isinstance(steps, list):
            continue  # reported by the JSON schema
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            asserts = step.get("assert")
            for j, a in enumerate(asserts if isinstance(asserts, list) else []):
                if isinstance(a, dict) and not (set(a) & _ASSERT_KEYS):
                    issues.append(f"{phase}/{i}/assert/{j}: unknown assertion {sorted(a)} (expected one of {sorted(_ASSERT_KEYS)})")
            req = step.get("request") or {}
            if isinstance(req, dict) and sum(1 for k in _REQUEST_BODY_KEYS if req.get(k) not in (None, {}, "")) > 1:
                issues.append(f"{phase}/{i}/request: use only one of json / form / body / graphql")
    if issues:
        raise DslError("invalid case: " + issues[0], issues[:20])
    return normalize_case(data)


def normalize_case(data: dict[str, Any]) -> dict[str, Any]:
    case = copy.deepcopy(data)
    case["name"] = str(case.get("name") or "").strip()
    case["tags"] = [str(t) for t in case.get("tags") or []]
    case.setdefault("variables", {})
    for phase in ("setup", "steps", "teardown"):
        steps = []
        for i, step in enumerate(case.get(phase) or []):
            step = dict(step)
            step.setdefault("name", f"{phase} {i + 1}")
            req = dict(step.get("request") or {})
            if step.get("api") and not req.get("method"):
                method, _, path = str(step["api"]).strip().partition(" ")
                req.setdefault("method", method.upper())
                req.setdefault("url", path.strip())
            req["method"] = str(req.get("method") or ("POST" if req.get("graphql") else "GET")).upper()
            step["request"] = req
            step["assert"] = list(step.get("assert") or [])
            step["extract"] = dict(step.get("extract") or {})
            steps.append(step)
        case[phase] = steps
    return case


def dump_case(case: dict[str, Any]) -> str:
    """Case dict → YAML text (stable key order, unicode kept)."""
    order = ["name", "intent", "tags", "priority", "requirement_ref", "test_points", "service", "auth", "variables",
             "data", "setup", "steps", "teardown", "timeout_s", "confidence"]
    clean = {k: case[k] for k in order if k in case and case[k] not in (None, [], {}, "")}
    clean.update({k: v for k, v in case.items() if k not in order and v not in (None, [], {}, "")})
    if "steps" not in clean:
        clean["steps"] = case.get("steps") or []
    for phase in ("setup", "steps", "teardown"):
        if phase in clean:
            clean[phase] = [_clean_step(s) for s in clean[phase]]
    return yaml.safe_dump(clean, allow_unicode=True, sort_keys=False, width=120, default_flow_style=None)


def _clean_step(step: dict[str, Any]) -> dict[str, Any]:
    order = ["name", "api", "when", "auth", "request", "extract", "assert", "sleep_ms"]
    out = {k: step[k] for k in order if k in step and step[k] not in (None, [], {}, "")}
    out.update({k: v for k, v in step.items() if k not in order and v not in (None, [], {}, "")})
    req = out.get("request")
    if isinstance(req, dict):
        req_order = ["method", "url", "path_params", "params", "headers", "json", "form", "body", "graphql", "timeout_s"]
        out["request"] = {k: req[k] for k in req_order if k in req and req[k] not in (None, {}, "")}
        out["request"].update({k: v for k, v in req.items() if k not in req_order and v not in (None, {}, "")})
    return out


def step_api_keys(case: dict[str, Any]) -> list[tuple[str, str]]:
    """(METHOD, path) bindings declared via ``api:`` in all phases."""
    keys = []
    for phase in ("setup", "steps", "teardown"):
        for step in case.get(phase) or []:
            if step.get("api"):
                method, _, path = str(step["api"]).strip().partition(" ")
                keys.append((method.upper(), path.strip()))
    return keys


def business_expectations(case: dict[str, Any]) -> list[str]:
    """Canonical strings of the *business* expectations of a case — what an
    automatic repair is never allowed to change (design §5.4 iron rule):
    status-code class, business field values (jsonpath / jmespath / header
    equality), expr assertions, snapshot / schema / script presence."""
    out: list[str] = []
    for phase in ("steps",):
        for i, step in enumerate(case.get(phase) or []):
            for a in step.get("assert") or []:
                if not isinstance(a, dict):
                    continue
                if "status" in a:
                    out.append(f"{i}:status:{status_class(a['status'])}")
                elif "latency_ms" in a:
                    continue  # performance thresholds are technical
                else:
                    norm = {k: v for k, v in a.items() if k not in ASSERT_META_KEYS}
                    out.append(f"{i}:" + yaml.safe_dump(norm, allow_unicode=True, sort_keys=True).strip())
    return sorted(out)


def keep_assert_meta(fixed: dict[str, Any], original: dict[str, Any]) -> None:
    """Restore the original assertion dicts (with their source / pending tags) of
    main steps whose checks are unchanged — the model tends to drop metadata."""
    old_steps = original.get("steps") or []
    for i, step in enumerate(fixed.get("steps") or []):
        if i >= len(old_steps):
            break
        new_a = [a for a in step.get("assert") or [] if isinstance(a, dict)]
        old_a = [a for a in old_steps[i].get("assert") or [] if isinstance(a, dict)]
        strip = lambda a: {k: v for k, v in a.items() if k not in ASSERT_META_KEYS}  # noqa: E731
        if len(new_a) == len(old_a) and all(strip(x) == strip(y) for x, y in zip(new_a, old_a)):
            step["assert"] = copy.deepcopy(old_steps[i].get("assert") or [])


def status_class(value: Any) -> str:
    """200 / "2xx" / [200, 201] → "2xx"; mixed lists keep every class."""
    values = value if isinstance(value, list) else [value]
    classes = set()
    for v in values:
        if isinstance(v, dict):
            v = v.get("in") or v.get("equals") or next(iter(v.values()), "")
            if isinstance(v, list):
                classes.update(str(x)[0] + "xx" for x in v)
                continue
        s = str(v).strip().lower()
        classes.add(s[0] + "xx" if s and s[0].isdigit() else s)
    return ",".join(sorted(classes))


__all__ = [
    "CASE_SCHEMA",
    "DslError",
    "business_expectations",
    "dump_case",
    "normalize_case",
    "parse_case",
    "status_class",
    "step_api_keys",
    "validate_case",
]
