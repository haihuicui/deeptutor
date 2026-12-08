"""Assertion engine (design §4.2).

Every assertion returns a structured verdict::

    {"type": "jsonpath", "target": "$.code", "op": "equals", "expected": 0,
     "actual": 40001, "passed": False, "message": "..."}

Types: ``status`` · ``header`` · ``body`` · ``jsonpath`` · ``jmespath`` ·
``schema`` · ``latency_ms`` · ``snapshot`` · ``expr`` · ``script``.
"""

from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

import jsonschema

from deeptutor.services.apiauto.expr import (
    MISSING,
    ExprError,
    JsonPathError,
    eval_condition,
    jsonpath,
    render,
    safe_eval,
)

_OPS = ("equals", "not_equals", "contains", "not_contains", "regex", "type", "length", "gt", "gte", "lt", "lte",
        "in", "not_in", "not_null", "exists", "empty", "starts_with", "ends_with")
_TYPE_NAMES = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def loose_equal(actual: Any, expected: Any) -> bool:
    if actual == expected and type(actual) is type(expected):
        return True
    if isinstance(actual, bool) or isinstance(expected, bool):
        return str(actual).lower() == str(expected).lower()
    a, e = _num(actual), _num(expected)
    if a is not None and e is not None:
        return a == e
    if isinstance(actual, (dict, list)) or isinstance(expected, (dict, list)):
        return actual == expected
    if actual is None or expected is None:
        return actual in (None, "null") and expected in (None, "null")
    return str(actual) == str(expected)


def _type_ok(value: Any, name: str) -> bool:
    expected = _TYPE_NAMES.get(str(name).lower())
    if expected is None:
        return False
    if name in ("number", "integer") and isinstance(value, bool):
        return False
    return isinstance(value, expected)


def apply_op(op: str, actual: Any, expected: Any) -> tuple[bool, str]:
    """→ (passed, message)."""
    missing = actual is MISSING
    shown = "<missing>" if missing else _short(actual)
    if op == "exists":
        want = expected is not False and str(expected).lower() != "false"
        return (not missing) == want, f"exists={not missing}"
    if op == "not_null":
        return (not missing and actual is not None), f"value {shown}"
    if missing:
        return False, "path not found in response"
    try:
        if op == "equals":
            return loose_equal(actual, expected), f"expected {_short(expected)}, got {shown}"
        if op == "not_equals":
            return not loose_equal(actual, expected), f"expected ≠ {_short(expected)}, got {shown}"
        if op == "contains":
            if isinstance(actual, (list, tuple)):
                ok = any(loose_equal(x, expected) for x in actual)
            elif isinstance(actual, dict):
                ok = str(expected) in actual
            else:
                ok = str(expected) in str(actual)
            return ok, f"{shown} should contain {_short(expected)}"
        if op == "not_contains":
            ok, _ = apply_op("contains", actual, expected)
            return not ok, f"{shown} should not contain {_short(expected)}"
        if op == "regex":
            return re.search(str(expected), str(actual)) is not None, f"{shown} !~ /{expected}/"
        if op == "starts_with":
            return str(actual).startswith(str(expected)), f"{shown} should start with {expected}"
        if op == "ends_with":
            return str(actual).endswith(str(expected)), f"{shown} should end with {expected}"
        if op == "type":
            return _type_ok(actual, str(expected)), f"expected type {expected}, got {type(actual).__name__}"
        if op == "length":
            length = len(actual)
            if isinstance(expected, dict):
                ok = all(apply_op(k, length, v)[0] for k, v in expected.items())
            else:
                ok = length == int(expected)
            return ok, f"length {length}, expected {_short(expected)}"
        if op == "empty":
            is_empty = actual in (None, "", [], {})
            want = expected is not False
            return is_empty == want, f"empty={is_empty}"
        if op in ("gt", "gte", "lt", "lte"):
            a, e = _num(actual), _num(expected)
            if a is None or e is None:
                return False, f"cannot compare {shown} with {_short(expected)}"
            ok = {"gt": a > e, "gte": a >= e, "lt": a < e, "lte": a <= e}[op]
            sym = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤"}[op]
            return ok, f"{shown} {sym} {_short(expected)}"
        if op == "in":
            options = expected if isinstance(expected, list) else [expected]
            return any(loose_equal(actual, o) for o in options), f"{shown} should be one of {_short(options)}"
        if op == "not_in":
            options = expected if isinstance(expected, list) else [expected]
            return not any(loose_equal(actual, o) for o in options), f"{shown} should not be in {_short(options)}"
    except (TypeError, ValueError, re.error) as exc:
        return False, f"{op} failed: {exc}"
    return False, f"unknown operator {op}"


def _short(value: Any, limit: int = 160) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else repr(value)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def status_matches(actual: int, spec: Any) -> bool:
    if isinstance(spec, list):
        return any(status_matches(actual, s) for s in spec)
    if isinstance(spec, dict):
        if "in" in spec:
            return status_matches(actual, list(spec["in"]))
        if "not" in spec:
            return not status_matches(actual, spec["not"])
        if "equals" in spec:
            return status_matches(actual, spec["equals"])
        return False
    s = str(spec).strip().lower()
    if re.fullmatch(r"[1-5]xx", s):
        return str(actual).startswith(s[0])
    if re.fullmatch(r"\d{3}-\d{3}", s):
        low, high = (int(x) for x in s.split("-"))
        return low <= actual <= high
    try:
        return int(s) == int(actual)
    except ValueError:
        return False


def _op_of(assertion: dict[str, Any]) -> tuple[str, Any]:
    for op in _OPS:
        if op in assertion:
            return op, assertion[op]
    return "exists", True


# ---------------------------------------------------------------------------
# Snapshot helpers
# ---------------------------------------------------------------------------


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return "string"


def _strip_paths(value: Any, ignore: list[str]) -> Any:
    ignore_keys = {p.split(".")[-1].strip("$[]'\"") for p in ignore}

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items() if k not in ignore_keys}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(value)


def _diff(a: Any, b: Any, path: str = "$", out: list[str] | None = None, limit: int = 10) -> list[str]:
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: new field")
            elif k not in b:
                out.append(f"{path}.{k}: field disappeared")
            else:
                _diff(a[k], b[k], f"{path}.{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} → {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            _diff(x, y, f"{path}[{i}]", out, limit)
    elif a != b:
        out.append(f"{path}: {_short(a, 60)} → {_short(b, 60)}")
    return out


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------


class AssertionContext:
    """Everything an assertion may look at."""

    def __init__(
        self,
        *,
        status: int,
        headers: dict[str, str],
        body: Any,
        text: str,
        latency_ms: float,
        variables: dict[str, Any],
        schema_for_status: Callable[[int], dict[str, Any] | None] | None = None,
        snapshot_get: Callable[[str], Any] | None = None,
        snapshot_put: Callable[[str, Any], None] | None = None,
        script_runner: Callable[[str, dict[str, Any]], Awaitable[tuple[bool, str]]] | None = None,
        step_key: str = "",
    ) -> None:
        self.status = status
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.body = body
        self.text = text
        self.latency_ms = latency_ms
        self.variables = variables
        self.schema_for_status = schema_for_status
        self.snapshot_get = snapshot_get
        self.snapshot_put = snapshot_put
        self.script_runner = script_runner
        self.step_key = step_key

    def names(self) -> dict[str, Any]:
        return {
            **self.variables,
            "resp": self.body if self.body is not None else {},
            "body": self.body if self.body is not None else {},
            "status": self.status,
            "headers": self.headers,
            "latency_ms": self.latency_ms,
            "text": self.text,
        }


async def evaluate(assertion: dict[str, Any], ctx: AssertionContext) -> dict[str, Any]:
    a = dict(assertion)
    if "contract" in a and not set(a) & {"schema", "status", "jsonpath", "jmespath", "header", "body", "expr", "script"}:
        # ``contract: true`` = the response must match the documented schema of its status
        if not a.pop("contract"):
            return {"type": "schema", "passed": True, "skipped": True, "message": "contract check disabled"}
        a["schema"] = "response"
    if "when" in a:
        if not eval_condition(a.pop("when"), ctx.variables):
            return {"type": _type_of(a), "passed": True, "skipped": True, "message": "skipped (when=false)"}
    try:
        a = render(a, ctx.variables, strict=False)
    except Exception:  # noqa: BLE001 — keep the raw values when rendering fails
        pass
    kind = _type_of(a)
    result: dict[str, Any] = {"type": kind}
    try:
        if kind == "status":
            spec = a["status"]
            ok = status_matches(ctx.status, spec)
            result.update(target="status", op="equals", expected=spec, actual=ctx.status, passed=ok,
                          message=f"expected status {_short(spec)}, got {ctx.status}")
        elif kind == "header":
            name = str(a["header"]).lower()
            actual = ctx.headers.get(name, MISSING)
            op, expected = _op_of(a)
            ok, msg = apply_op(op, actual, expected)
            result.update(target=a["header"], op=op, expected=expected, actual=None if actual is MISSING else actual,
                          passed=ok, message=msg)
        elif kind == "body":
            spec = a["body"] if isinstance(a["body"], dict) else {"contains": a["body"]}
            op, expected = _op_of(spec)
            ok, msg = apply_op(op, ctx.text, expected)
            result.update(target="body", op=op, expected=expected, actual=ctx.text[:200], passed=ok, message=msg)
        elif kind in ("jsonpath", "jmespath"):
            path = str(a[kind])
            op, expected = _op_of(a)
            if kind == "jsonpath":
                try:
                    matches = jsonpath(ctx.body, path)
                except JsonPathError as exc:
                    raise ValueError(str(exc)) from exc
            else:
                import jmespath

                found = jmespath.search(path, ctx.body) if ctx.body is not None else None
                matches = [] if found is None else [found]
            mode = str(a.get("match") or "first")
            if mode in ("all", "any", "every") and op not in ("exists", "length"):
                # "every": like "all" but an empty match set passes (list filters on possibly empty lists)
                verdicts = [apply_op(op, m, expected)[0] for m in matches]
                ok = all(verdicts) if mode == "every" else bool(matches) and (all(verdicts) if mode == "all" else any(verdicts))
                msg = f"{mode} of {len(matches)} match(es) should satisfy {op} {_short(expected)} — {sum(verdicts)} did"
                actual: Any = matches[:5]
            elif op == "length" and len(matches) != 1 and ("*" in path or ".." in path or "?(" in path):
                ok, msg = apply_op("length", matches, expected)
                actual = len(matches)
            elif op in ("contains", "not_contains") and ("*" in path or ".." in path or "?(" in path):
                # multi-match path: membership is tested against every match ("some product id is X")
                ok, msg = apply_op(op, matches, expected)
                actual = matches[:20]
            else:
                first = matches[0] if matches else MISSING
                ok, msg = apply_op(op, first, expected)
                actual = None if first is MISSING else first
            result.update(target=path, op=op, expected=expected, actual=_jsonable(actual), passed=ok, message=msg)
        elif kind == "schema":
            spec = a["schema"]
            schema: dict[str, Any] | None
            if spec in ("response", True, "auto"):
                schema = ctx.schema_for_status(ctx.status) if ctx.schema_for_status else None
                if schema is None:
                    result.update(target="schema", passed=True, skipped=True,
                                  message=f"no response schema documented for status {ctx.status}")
                    return result
            elif isinstance(spec, dict):
                schema = spec
            else:
                raise ValueError("schema must be 'response' or an inline JSON Schema")
            instance = ctx.body
            if instance is None and ctx.text and str(schema.get("type") or "") == "string":
                instance = ctx.text  # text/plain or XML responses documented as a string
            errors = schema_errors(schema, instance)
            result.update(target="schema", op="valid", passed=not errors, actual=errors[:5] or None,
                          message="matches schema" if not errors else "; ".join(errors[:3]))
        elif kind == "latency_ms":
            spec = a["latency_ms"]
            if not isinstance(spec, dict):
                spec = {"lt": spec}
            ok = all(apply_op(k, ctx.latency_ms, v)[0] for k, v in spec.items())
            result.update(target="latency_ms", op=",".join(spec), expected=spec, actual=round(ctx.latency_ms, 1), passed=ok,
                          message=f"{round(ctx.latency_ms)} ms vs {_short(spec)}")
        elif kind == "snapshot":
            spec = a["snapshot"] if isinstance(a["snapshot"], dict) else {}
            ignore = [str(p) for p in spec.get("ignore") or a.get("ignore") or []]
            mode = str(spec.get("mode") or a.get("mode") or "structure")
            key = ctx.step_key + ":" + str(spec.get("name") or "default")
            current = _strip_paths(ctx.body, ignore)
            current = _shape(current) if mode == "structure" else current
            baseline = ctx.snapshot_get(key) if ctx.snapshot_get else None
            if baseline is None:
                if ctx.snapshot_put:
                    ctx.snapshot_put(key, current)
                result.update(target="snapshot", op=mode, passed=True, message="baseline recorded")
            else:
                diffs = _diff(baseline, current)
                result.update(target="snapshot", op=mode, passed=not diffs, actual=diffs or None,
                              message="matches snapshot" if not diffs else "; ".join(diffs[:3]))
        elif kind == "expr":
            expression = str(assertion["expr"])  # evaluate the raw expression (names, not text substitution)
            value = safe_eval(expression, ctx.names())
            result.update(target=expression, op="truthy", actual=_jsonable(value), passed=bool(value),
                          message=f"{expression} → {_short(value)}")
        elif kind == "script":
            if ctx.script_runner is None:
                result.update(target="script", passed=False, message="script assertions need the execution sandbox")
            else:
                ok, msg = await ctx.script_runner(str(assertion["script"]), {
                    "status": ctx.status, "headers": ctx.headers, "body": ctx.body, "text": ctx.text[:200_000],
                    "latency_ms": ctx.latency_ms, "vars": _jsonable(ctx.variables),
                })
                result.update(target="script", passed=ok, message=msg)
        else:
            result.update(passed=False, message=f"unknown assertion {sorted(a)}")
    except (ExprError, ValueError, KeyError, TypeError) as exc:
        result.update(passed=False, message=f"assertion error: {exc}")
    if a.get("message") and not result.get("passed"):
        result["message"] = f"{a['message']} — {result.get('message', '')}"
    if assertion.get("source"):
        result["source"] = str(assertion["source"])
    if assertion.get("pending"):
        result["pending"] = True  # 待确认 expectation (P2-C): a failure is not a defect verdict
        if not result.get("passed"):
            result["message"] = f"[待确认期望] {result.get('message', '')}"
    return result


def schema_errors(schema: dict[str, Any], instance: Any) -> list[str]:
    try:
        validator_cls = jsonschema.validators.validator_for(schema, default=jsonschema.Draft7Validator)
        validator = validator_cls(_openapi_to_jsonschema(schema))
        return [
            f"{'/'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}"[:300]
            for err in sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))[:10]
        ]
    except jsonschema.SchemaError as exc:
        return [f"invalid schema: {exc.message}"]
    except Exception:  # noqa: BLE001 — unknown types / bad refs in third-party docs must not crash a run
        return []


def _openapi_to_jsonschema(schema: Any) -> Any:
    """OpenAPI 3.0 quirks → JSON Schema (``nullable``, ``x-*`` and examples)."""
    if isinstance(schema, list):
        return [_openapi_to_jsonschema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k in ("example", "xml", "discriminator", "externalDocs", "deprecated", "readOnly", "writeOnly") or k.startswith("x-"):
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _openapi_to_jsonschema(pv) for pk, pv in v.items()}
        else:
            out[k] = _openapi_to_jsonschema(v)
    if out.pop("nullable", False):
        t = out.get("type")
        if isinstance(t, str):
            out["type"] = [t, "null"]
        elif "type" not in out and ("anyOf" in out or "oneOf" in out or "allOf" in out or "$ref" in out):
            out = {"anyOf": [out, {"type": "null"}]}
    if out.get("format") in ("int32", "int64", "float", "double", "binary", "byte", "password"):
        out.pop("format", None)
    return out


def _type_of(a: dict[str, Any]) -> str:
    for key in ("status", "header", "body", "jsonpath", "jmespath", "schema", "latency_ms", "snapshot", "expr", "script"):
        if key in a:
            return key
    return "unknown"


def _jsonable(value: Any) -> Any:
    if value is MISSING:
        return None
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


__all__ = ["AssertionContext", "apply_op", "evaluate", "loose_equal", "schema_errors", "status_matches"]
