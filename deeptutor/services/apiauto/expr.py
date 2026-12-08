"""Template rendering, a safe expression evaluator and a small JSONPath.

Templates
---------
``{{ name }}`` / ``{{ env.tenant }}`` / ``{{ svc.order }}`` / ``{{ $uuid }}`` …
A string that is *exactly* one placeholder keeps the value's type
(``qty: "{{qty}}"`` → ``2``); placeholders inside longer strings are
stringified. Built-ins::

    $uuid  $timestamp  $timestamp_ms  $now('%Y-%m-%d')  $randInt(1, 100)
    $randStr(8)  $phone  $email  $name  $prefix  $date(offset_days)

Expressions (``when``, ``expr`` assertions) are evaluated by an AST whitelist —
no attribute dunder access, no imports, no lambdas, bounded size.
"""

from __future__ import annotations

import ast
import datetime as _dt
import json
import random
import re
import string
import time
from typing import Any
import uuid

_PLACEHOLDER = re.compile(r"\{\{\s*(.+?)\s*\}\}")
_MISSING = object()


class TemplateError(ValueError):
    """Raised for unresolved variables when rendering a request."""


class ExprError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Attribute-style access on nested dicts
# ---------------------------------------------------------------------------


class DotDict(dict):
    """``resp.data.items[0].price`` in expressions."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return wrap(self[name])
        except KeyError as exc:
            raise AttributeError(name) from exc


def wrap(value: Any) -> Any:
    if isinstance(value, dict) and not isinstance(value, DotDict):
        return DotDict(value)
    if isinstance(value, list):
        return [wrap(v) for v in value]
    return value


# ---------------------------------------------------------------------------
# Built-ins
# ---------------------------------------------------------------------------


def _rand_str(n: Any = 8) -> str:
    n = max(1, min(int(n), 256))
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def _builtin(name: str, args: list[Any], ctx: dict[str, Any]) -> Any:
    if name == "uuid":
        return str(uuid.uuid4())
    if name == "timestamp":
        return int(time.time())
    if name == "timestamp_ms":
        return int(time.time() * 1000)
    if name == "now":
        fmt = str(args[0]) if args else "%Y-%m-%dT%H:%M:%S"
        fmt = fmt.replace("yyyy", "%Y").replace("MM", "%m").replace("dd", "%d").replace("HH", "%H").replace("mm", "%M").replace("ss", "%S")
        return _dt.datetime.now().strftime(fmt)
    if name == "date":
        offset = int(args[0]) if args else 0
        return (_dt.date.today() + _dt.timedelta(days=offset)).isoformat()
    if name == "randInt":
        low = int(args[0]) if args else 0
        high = int(args[1]) if len(args) > 1 else 100
        return random.randint(min(low, high), max(low, high))
    if name == "randStr":
        return _rand_str(args[0] if args else 8)
    if name == "phone":
        return "1" + random.choice("3456789") + "".join(random.choices(string.digits, k=9))
    if name == "email":
        return f"at_{_rand_str(8)}@example.com"
    if name == "name":
        return "at_" + _rand_str(6)
    if name == "prefix":
        return str(ctx.get("__prefix__") or "at_")
    raise TemplateError(f"unknown built-in ${name}")


_BUILTIN_CALL = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)(?:\((.*)\))?$")


def _parse_args(raw: str) -> list[Any]:
    if not raw.strip():
        return []
    try:
        node = ast.parse(f"f({raw})", mode="eval")
        return [ast.literal_eval(a) for a in node.body.args]  # type: ignore[attr-defined]
    except (SyntaxError, ValueError) as exc:
        raise TemplateError(f"bad built-in arguments: {raw}") from exc


# ---------------------------------------------------------------------------
# Variable lookup
# ---------------------------------------------------------------------------

_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def lookup(path: str, ctx: dict[str, Any]) -> Any:
    """Resolve ``a.b[0].c`` in ``ctx`` (returns the sentinel when missing)."""
    current: Any = ctx
    for match in _PATH_TOKEN.finditer(path.strip()):
        key, index = match.group(1), match.group(2)
        if index is not None:
            if isinstance(current, list) and int(index) < len(current):
                current = current[int(index)]
                continue
            return _MISSING
        key = key.strip()
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and key.isdigit() and int(key) < len(current):
            current = current[int(key)]
        else:
            return _MISSING
    return current


def _resolve(expr: str, ctx: dict[str, Any], missing: list[str]) -> Any:
    expr = expr.strip()
    match = _BUILTIN_CALL.match(expr)
    if match:
        return _builtin(match.group(1), _parse_args(match.group(2) or ""), ctx)
    # default filter: {{ name | default('x') }}
    if "|" in expr:
        head, _, tail = expr.partition("|")
        value = _resolve(head, ctx, [])
        filt = tail.strip()
        m = re.match(r"^default\((.*)\)$", filt)
        if m:
            if value is _MISSING or value in (None, ""):
                args = _parse_args(m.group(1))
                return args[0] if args else ""
            return value
        if filt == "json":
            return json.dumps(value if value is not _MISSING else None, ensure_ascii=False)
        if filt == "str":
            return "" if value is _MISSING else str(value)
        if filt == "int":
            return int(value) if value is not _MISSING else 0
        raise TemplateError(f"unknown filter: {filt}")
    value = lookup(expr, ctx)
    if value is _MISSING:
        missing.append(expr)
        return _MISSING
    return value


def render(value: Any, ctx: dict[str, Any], *, strict: bool = True, missing: list[str] | None = None) -> Any:
    """Recursively render templates in strings / dicts / lists."""
    sink: list[str] = [] if missing is None else missing
    out = _render(value, ctx, sink)
    if strict and sink:
        raise TemplateError("unresolved variable(s): " + ", ".join(sorted(set(sink))))
    return out


def _render(value: Any, ctx: dict[str, Any], missing: list[str]) -> Any:
    if isinstance(value, str):
        if "{{" not in value:
            return value
        whole = _PLACEHOLDER.fullmatch(value.strip())
        if whole:
            result = _resolve(whole.group(1), ctx, missing)
            return None if result is _MISSING else result

        def sub(m: re.Match[str]) -> str:
            result = _resolve(m.group(1), ctx, missing)
            if result is _MISSING or result is None:
                return ""
            if isinstance(result, (dict, list)):
                return json.dumps(result, ensure_ascii=False)
            if isinstance(result, bool):
                return "true" if result else "false"
            return str(result)

        return _PLACEHOLDER.sub(sub, value)
    if isinstance(value, dict):
        return {(_render(k, ctx, missing) if isinstance(k, str) else k): _render(v, ctx, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, ctx, missing) for v in value]
    return value


def placeholders(value: Any) -> set[str]:
    """Variable names referenced by templates inside ``value``."""
    found: set[str] = set()
    if isinstance(value, str):
        for m in _PLACEHOLDER.finditer(value):
            expr = m.group(1).split("|")[0].strip()
            if not expr.startswith("$"):
                found.add(expr)
    elif isinstance(value, dict):
        for k, v in value.items():
            found |= placeholders(k) | placeholders(v)
    elif isinstance(value, list):
        for v in value:
            found |= placeholders(v)
    return found


# ---------------------------------------------------------------------------
# Safe expressions
# ---------------------------------------------------------------------------

_SAFE_FUNCS: dict[str, Any] = {
    "len": len,
    "sum": sum,
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "any": any,
    "all": all,
    "sorted": sorted,
    "set": set,
    "list": list,
}
_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp, ast.Name, ast.Load,
    ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice, ast.Attribute, ast.Call,
    ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.comprehension, ast.Store, ast.keyword,
    ast.And, ast.Or, ast.Not, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)
_SAFE_METHODS = {"get", "keys", "values", "items", "lower", "upper", "strip", "startswith", "endswith", "split",
                 "count", "index", "replace", "isdigit"}


def _check(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ExprError(f"construct not allowed: {type(node).__name__}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ExprError("private attribute access is not allowed")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ExprError("dunder names are not allowed")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                if func.id not in _SAFE_FUNCS:
                    raise ExprError(f"function not allowed: {func.id}")
            elif isinstance(func, ast.Attribute):
                if func.attr not in _SAFE_METHODS:
                    raise ExprError(f"method not allowed: {func.attr}")
            else:
                raise ExprError("call target not allowed")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            right = node.right
            if not (isinstance(right, ast.Constant) and isinstance(right.value, (int, float)) and abs(right.value) <= 10):
                raise ExprError("exponent too large")


def safe_eval(expression: str, names: dict[str, Any]) -> Any:
    expression = (expression or "").strip()
    if not expression:
        raise ExprError("empty expression")
    if len(expression) > 1000:
        raise ExprError("expression too long")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"syntax error: {exc.msg}") from exc
    _check(tree)
    scope = {k: wrap(v) for k, v in names.items()}
    scope.update({"true": True, "false": False, "null": None, "none": None})
    try:
        return eval(compile(tree, "<expr>", "eval"), {"__builtins__": {}, **_SAFE_FUNCS}, scope)  # noqa: S307
    except Exception as exc:  # evaluation errors become assertion failures
        raise ExprError(f"{type(exc).__name__}: {exc}") from exc


def truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "none", "null", "no")
    return bool(value)


def eval_condition(condition: Any, ctx: dict[str, Any]) -> bool:
    """``when:`` — render the template, then evaluate it as an expression;
    a rendered plain value falls back to truthiness."""
    if isinstance(condition, bool):
        return condition
    if condition is None:
        return True
    rendered = render(condition, ctx, strict=False)
    if not isinstance(rendered, str):
        return truthy(rendered)
    try:
        return truthy(safe_eval(rendered, ctx))
    except ExprError:
        return truthy(rendered)


# ---------------------------------------------------------------------------
# JSONPath (subset)
# ---------------------------------------------------------------------------

_JP_TOKEN = re.compile(
    r"\.\.(?P<deep>[A-Za-z0-9_\-$]+|\*)"
    r"|\.(?P<key>[A-Za-z0-9_\-$@]+|\*)"
    r"|\[\s*'(?P<qkey>[^']*)'\s*\]"
    r'|\[\s*"(?P<dqkey>[^"]*)"\s*\]'
    r"|\[\s*(?P<idx>-?\d+)\s*\]"
    r"|\[\s*(?P<slice>-?\d*\s*:\s*-?\d*)\s*\]"
    r"|\[\s*(?P<star>\*)\s*\]"
    r"|\[\?\(\s*@\.(?P<fkey>[A-Za-z0-9_\-]+)\s*(?P<fop>==|!=|>=|<=|>|<)\s*(?P<fval>[^)]+?)\s*\)\]"
)


class JsonPathError(ValueError):
    pass


def _deep(node: Any, key: str) -> list[Any]:
    out: list[Any] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if key == "*" or k == key:
                out.append(v)
            out.extend(_deep(v, key))
    elif isinstance(node, list):
        for v in node:
            out.extend(_deep(v, key))
    return out


def jsonpath(data: Any, path: str) -> list[Any]:
    """Evaluate a JSONPath subset; always returns a list of matches.

    Supported: ``$``, ``.key``, ``['key']``, ``[0]``, ``[-1]``, ``[1:3]``, ``[*]``,
    ``.*``, ``..key`` and simple filters ``[?(@.status == 'sold')]``.
    """
    path = (path or "").strip()
    if not path.startswith("$"):
        path = "$." + path if not path.startswith("[") else "$" + path
    rest = path[1:]
    nodes = [data]
    pos = 0
    while pos < len(rest):
        m = _JP_TOKEN.match(rest, pos)
        if not m:
            raise JsonPathError(f"unsupported JSONPath near: {rest[pos:pos + 20]!r}")
        pos = m.end()
        nxt: list[Any] = []
        g = m.groupdict()
        for node in nodes:
            if g["deep"] is not None:
                nxt.extend(_deep(node, g["deep"]))
            elif g["key"] is not None or g["qkey"] is not None or g["dqkey"] is not None:
                key = g["key"] if g["key"] is not None else (g["qkey"] if g["qkey"] is not None else g["dqkey"])
                if key == "*":
                    if isinstance(node, dict):
                        nxt.extend(node.values())
                    elif isinstance(node, list):
                        nxt.extend(node)
                elif isinstance(node, dict) and key in node:
                    nxt.append(node[key])
                elif key == "length" and isinstance(node, (list, str)):
                    nxt.append(len(node))
            elif g["idx"] is not None:
                if isinstance(node, list):
                    i = int(g["idx"])
                    if -len(node) <= i < len(node):
                        nxt.append(node[i])
            elif g["slice"] is not None:
                if isinstance(node, list):
                    a, _, b = g["slice"].partition(":")
                    nxt.extend(node[int(a) if a.strip() else None:int(b) if b.strip() else None])
            elif g["star"] is not None:
                if isinstance(node, list):
                    nxt.extend(node)
                elif isinstance(node, dict):
                    nxt.extend(node.values())
            elif g["fkey"] is not None:
                if isinstance(node, list):
                    raw = g["fval"].strip()
                    try:
                        expected = ast.literal_eval(raw)
                    except (ValueError, SyntaxError):
                        expected = {"true": True, "false": False, "null": None}.get(raw, raw.strip("'\""))
                    for item in node:
                        if isinstance(item, dict) and g["fkey"] in item and _compare(item[g["fkey"]], g["fop"], expected):
                            nxt.append(item)
        nodes = nxt
    return nodes


def _compare(left: Any, op: str, right: Any) -> bool:
    try:
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == ">":
            return left > right
        if op == "<":
            return left < right
        if op == ">=":
            return left >= right
        if op == "<=":
            return left <= right
    except TypeError:
        return False
    return False


def jsonpath_first(data: Any, path: str) -> Any:
    found = jsonpath(data, path)
    return found[0] if found else _MISSING


MISSING = _MISSING

__all__ = [
    "DotDict",
    "ExprError",
    "JsonPathError",
    "MISSING",
    "TemplateError",
    "eval_condition",
    "jsonpath",
    "jsonpath_first",
    "lookup",
    "placeholders",
    "render",
    "safe_eval",
    "truthy",
    "wrap",
]
