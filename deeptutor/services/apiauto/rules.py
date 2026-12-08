"""Deterministic case generation (design §5.2 "规则引擎") and dependency-graph
scenario inference (design §5.3) — zero tokens.

Strategies: ``positive`` · ``required`` · ``type`` · ``boundary`` · ``enum`` ·
``format`` · ``special`` · ``auth`` · ``crud_chain``.

Every generated case carries ``_meta`` (stripped before saving)::

    {"def_id", "design_method", "expect_basis", "confidence", "polarity"}

``polarity`` is ``positive`` / ``negative``; ``expect_basis`` says where the
expected status comes from (``documented`` vs ``convention``) — the
validation loop uses both to classify failures.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from deeptutor.services.apiauto.expr import jsonpath

DEFAULT_STRATEGIES = ("positive", "data_checks", "required", "type", "boundary", "enum", "format", "auth", "crud_chain")
_LABELS = {
    "positive": "正向",
    "required": "必填缺失",
    "type": "类型错误",
    "boundary": "边界值",
    "enum": "非法枚举",
    "format": "格式错误",
    "special": "特殊字符",
    "auth": "鉴权",
    "crud_chain": "CRUD 链路",
}


# ---------------------------------------------------------------------------
# Value synthesis
# ---------------------------------------------------------------------------


def _first_type(schema: dict[str, Any]) -> str:
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    if not t:
        if "properties" in schema:
            return "object"
        if "items" in schema:
            return "array"
        if schema.get("enum"):
            v = schema["enum"][0]
            return "integer" if isinstance(v, int) and not isinstance(v, bool) else "string"
        return "string"
    return str(t)


def collect_hints(defs: list[dict[str, Any]]) -> dict[str, Any]:
    """Example values by lower-cased name: ``petid`` → 10 (from Pet.id), ``status`` → 'available'."""
    hints: dict[str, Any] = {}

    def walk(schema: Any, owner: str, depth: int = 0) -> None:
        if not isinstance(schema, dict) or depth > 6:
            return
        title = str(schema.get("title") or owner or "")
        for name, prop in (schema.get("properties") or {}).items():
            if not isinstance(prop, dict):
                continue
            ex = prop.get("example", prop.get("default"))
            if ex is None and prop.get("enum"):
                ex = prop["enum"][0]
            if ex is not None and not isinstance(ex, (dict, list)):
                hints.setdefault(name.lower(), ex)
                if title:
                    hints.setdefault(f"{title.lower()}{name.lower()}", ex)
                    hints.setdefault(f"{title.lower()}_{name.lower()}", ex)
            walk(prop, name, depth + 1)
            if isinstance(prop.get("items"), dict):
                walk(prop["items"], prop["items"].get("title") or name, depth + 1)

    for d in defs:
        walk((d.get("body") or {}).get("schema"), "")
        for r in (d.get("responses") or {}).values():
            schema = (r or {}).get("schema") or {}
            walk(schema, schema.get("title") or "")
            if isinstance(schema.get("items"), dict):
                walk(schema["items"], schema["items"].get("title") or "")
        for p in d.get("params") or []:
            ex = p.get("example", (p.get("schema") or {}).get("example"))
            if ex is not None and not isinstance(ex, (dict, list)):
                hints.setdefault(str(p.get("name")).lower(), ex)
    return hints


def synth_value(schema: dict[str, Any] | None, name: str = "", hints: dict[str, Any] | None = None, depth: int = 0,
                full: bool = True) -> Any:
    schema = schema or {}
    hints = hints or {}
    if "example" in schema and schema["example"] is not None:
        return copy.deepcopy(schema["example"])
    if schema.get("default") is not None:
        return copy.deepcopy(schema["default"])
    if schema.get("enum"):
        return schema["enum"][0]
    for key in (name.lower(), re.sub(r"[^a-z0-9]", "", name.lower())):
        if key and key in hints:
            return hints[key]
    t = _first_type(schema)
    fmt = str(schema.get("format") or "")
    if depth > 5:
        return None
    if t == "object":
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        out = {}
        for pname, pschema in props.items():
            if pname in required or (full and isinstance(pschema, dict) and (pschema.get("example") is not None or depth == 0)):
                if isinstance(pschema, dict) and (pschema.get("readOnly") and pname not in required):
                    continue
                out[pname] = synth_value(pschema if isinstance(pschema, dict) else {}, pname, hints, depth + 1, full)
        return out
    if t == "array":
        item = synth_value(schema.get("items") or {"type": "string"}, name.rstrip("s"), hints, depth + 1, full)
        return [item] if item is not None else []
    if t == "integer":
        low = schema.get("minimum")
        return int(low) if low is not None else 1
    if t == "number":
        low = schema.get("minimum")
        return float(low) if low is not None else 1.5
    if t == "boolean":
        return True
    # strings
    if fmt == "email" or "email" in name.lower():
        return "{{$email}}"
    if fmt == "date-time":
        return "{{$now('%Y-%m-%dT%H:%M:%SZ')}}"
    if fmt == "date":
        return "{{$date(0)}}"
    if fmt == "uuid":
        return "{{$uuid}}"
    if "phone" in name.lower() or "mobile" in name.lower():
        return "{{$phone}}"
    if fmt in ("uri", "url"):
        return "https://example.com/at"
    min_len = int(schema.get("minLength") or 0)
    base = "{{$prefix}}" + (re.sub(r"[^A-Za-z0-9_]", "", name) or "value")
    if min_len > 12:
        base += "x" * (min_len - 12)
    if schema.get("maxLength") and len(base) > int(schema["maxLength"]) + 8:
        return "a" * max(1, int(schema["maxLength"]))
    return base


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def _expected_success(d: dict[str, Any]) -> tuple[Any, str]:
    codes = [c for c in (d.get("responses") or {}) if str(c).startswith("2")]
    if codes:
        return (int(codes[0]) if str(codes[0]).isdigit() else "2xx"), "documented"
    return "2xx", "convention"


def _expected_client_error(d: dict[str, Any]) -> tuple[Any, str]:
    codes = [int(c) for c in (d.get("responses") or {}) if str(c).isdigit() and str(c).startswith("4") and c not in ("401", "403", "404")]
    if codes:
        return (codes if len(codes) > 1 else codes[0]), "documented"
    return "4xx", "convention"


def build_request(d: dict[str, Any], hints: dict[str, Any]) -> dict[str, Any]:
    req: dict[str, Any] = {"method": d["method"], "url": d["path"]}
    path_params, query, headers = {}, {}, {}
    for p in d.get("params") or []:
        where = p.get("in")
        if where == "path":
            path_params[p["name"]] = p.get("example") if p.get("example") is not None else synth_value(p.get("schema"), p["name"], hints)
        elif where == "query" and (p.get("required") or p.get("example") is not None):
            query[p["name"]] = p.get("example") if p.get("example") is not None else synth_value(p.get("schema"), p["name"], hints)
        elif where == "header" and p.get("required") and str(p["name"]).lower() not in ("authorization", "api_key", "x-api-key"):
            headers[p["name"]] = p.get("example") if p.get("example") is not None else synth_value(p.get("schema"), p["name"], hints)
    if path_params:
        req["path_params"] = path_params
    if query:
        req["params"] = query
    if headers:
        req["headers"] = headers
    body = d.get("body") or {}
    if body:
        value = body.get("example") if body.get("example") is not None else synth_value(body.get("schema"), "", hints)
        ctype = str(body.get("content_type") or "application/json")
        if "json" in ctype:
            req["json"] = value
        elif "form" in ctype and isinstance(value, dict):
            req["form"] = value
        elif value is not None:
            req["body"] = value if isinstance(value, str) else str(value)
    return req


def _body_key(req: dict[str, Any]) -> str | None:
    for key in ("json", "form"):
        if isinstance(req.get(key), dict):
            return key
    return None


def _case(d: dict[str, Any], method: str, title: str, request: dict[str, Any], asserts: list[dict[str, Any]], *,
          service: str, polarity: str, basis: str, confidence: float, auth: str | None = None) -> dict[str, Any]:
    label = _LABELS.get(method, method)
    case: dict[str, Any] = {
        # imported cURL/HAR assets use "METHOD /path" as summary — don't repeat it
        "name": f"【{label}】{d['method']} {d['path']} {'' if title.strip() == f"{d['method']} {d['path']}" else title}".strip(),
        "tags": ["rule", method] + [str(t) for t in (d.get("tags") or [])[:2]],
        "service": service,
        "steps": [{"name": f"{d['method']} {d['path']}", "api": f"{d['method']} {d['path']}", "request": request, "assert": asserts}],
        "_meta": {"def_id": d.get("id"), "design_method": method, "expect_basis": basis, "confidence": confidence, "polarity": polarity},
    }
    if auth:
        case["auth"] = auth
    return case


def _field_targets(d: dict[str, Any]) -> list[tuple[str, str, dict[str, Any], bool]]:
    """(location, name, schema, required) for params + top-level body fields."""
    out = []
    for p in d.get("params") or []:
        if p.get("in") in ("query", "path", "header") and str(p.get("name")).lower() not in ("authorization",):
            out.append((str(p["in"]), str(p["name"]), p.get("schema") or {}, bool(p.get("required"))))
    body = d.get("body") or {}
    schema = body.get("schema") or {}
    req = set(schema.get("required") or [])
    for name, prop in (schema.get("properties") or {}).items():
        if isinstance(prop, dict) and not prop.get("readOnly"):
            out.append(("body", name, prop, name in req))
    return out


def _mutate(req: dict[str, Any], location: str, name: str, value: Any = None, *, remove: bool = False) -> dict[str, Any]:
    r = copy.deepcopy(req)
    key = {"query": "params", "path": "path_params", "header": "headers"}.get(location)
    if location == "body":
        key = _body_key(r) or "json"
        if not isinstance(r.get(key), dict):
            r[key] = {}
    if key is None:
        return r
    bucket = r.setdefault(key, {})
    if remove:
        bucket.pop(name, None)
        if location == "path":
            bucket[name] = ""  # keep the URL well-formed: empty segment
    else:
        bucket[name] = value
    if not bucket and key != "path_params":
        r.pop(key, None)
    return r


# ---------------------------------------------------------------------------
# Data-level assertions for positive cases (P1-B): beyond "status 2xx"
# ---------------------------------------------------------------------------

_LIST_KEYS = ("data", "items", "list", "records", "rows", "results", "content", "productList", "products")
_PAGE_PARAMS = {"limit", "size", "pagesize", "page_size", "per_page", "perpage", "numperpage", "num_per_page"}
_FILTER_HINT = {"status", "state", "type", "category", "kind", "level"}
_STABLE_TEMPLATE = re.compile(r"\{\{\s*(\$prefix|run\.prefix)\s*\}\}")


def _success_schema(d: dict[str, Any]) -> dict[str, Any] | None:
    for code, r in sorted((d.get("responses") or {}).items()):
        if str(code).startswith("2") and isinstance((r or {}).get("schema"), dict):
            return r["schema"]
    return None


def _stable_literal(v: Any) -> bool:
    """A sent value we can expect back verbatim (no random / time-based template)."""
    if isinstance(v, bool) or v is None:
        return False
    if isinstance(v, (int, float)):
        return True
    return isinstance(v, str) and v != "" and "{{" not in _STABLE_TEMPLATE.sub("", v)


def _list_location(schema: dict[str, Any] | None, depth: int = 0) -> tuple[str, dict[str, Any]] | None:
    """(JSONPath of the result list, item schema) in a response schema."""
    if not isinstance(schema, dict) or depth > 2:
        return None
    if _first_type(schema) == "array" and isinstance(schema.get("items"), dict):
        return "$", schema["items"]
    props = schema.get("properties") or {}
    for key in _LIST_KEYS:
        sub = props.get(key)
        if isinstance(sub, dict):
            found = _list_location(sub, depth + 1)
            if found:
                return "$." + key + found[0][1:], found[1]
    return None


def _object_props(schema: dict[str, Any] | None) -> tuple[str, dict[str, Any]]:
    """(prefix, properties) of the returned object: root, or one level under data/result/item."""
    if not isinstance(schema, dict):
        return "$", {}
    props = schema.get("properties") or {}
    for wrapper in ("data", "result", "item"):
        inner = props.get(wrapper)
        if isinstance(inner, dict) and _first_type(inner) == "object" and (inner.get("properties") or {}):
            return f"$.{wrapper}", inner["properties"]
    return "$", props


def data_assertions(d: dict[str, Any], req: dict[str, Any]) -> list[dict[str, Any]]:
    """Business-data checks derivable from the contract:

    * echo — scalar fields sent in a create/update body come back unchanged;
    * filter — a list filtered by an enum-like query parameter only contains matching items;
    * page size — a list never returns more items than the requested page size (an optional
      page-size parameter is set on ``req`` — pass a copy).
    """
    out: list[dict[str, Any]] = []
    schema = _success_schema(d)
    if schema is None:
        return out
    method = d["method"]
    if method in ("POST", "PUT", "PATCH"):
        body = req.get("json") if isinstance(req.get("json"), dict) else req.get("form") if isinstance(req.get("form"), dict) else None
        prefix, props = _object_props(schema)
        if body and props:
            for name, value in body.items():
                prop = props.get(name)
                if not isinstance(prop, dict) or prop.get("writeOnly") or "password" in name.lower() or "secret" in name.lower():
                    continue
                if _first_type(prop) not in ("string", "integer", "number") or not _stable_literal(value):
                    continue
                out.append({"jsonpath": f"{prefix}.{name}", "equals": value})
                if len(out) >= 3:
                    break
    if method == "GET":
        loc = _list_location(schema)
        params = req.get("params") or {}
        if loc:
            path, item = loc
            item_props = (item or {}).get("properties") or {}
            for p in d.get("params") or []:
                if p.get("in") != "query":
                    continue
                name = str(p["name"])
                value = params.get(name)
                pschema = p.get("schema") or {}
                is_page = name.lower().replace("-", "_") in _PAGE_PARAMS and _first_type(pschema) in ("integer", "number", "")
                if is_page and value is None:
                    # optional page size: ask for a small page (within the documented range) to check it is honoured
                    lo, hi = pschema.get("minimum"), pschema.get("maximum")
                    value = max(int(lo) if isinstance(lo, (int, float)) else 1, 2)
                    if isinstance(hi, (int, float)) and value > hi:
                        value = int(hi)
                    req.setdefault("params", {})[name] = value
                if is_page and isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    out.append({"jsonpath": path, "length": {"lte": value}})
                elif name in item_props and _stable_literal(value) and (pschema.get("enum") or name.lower() in _FILTER_HINT):
                    out.append({"jsonpath": f"{path}[*].{name}", "equals": value, "match": "every"})
    return out


def _deleted_check(d: dict[str, Any], req: dict[str, Any], pool: list[dict[str, Any]]) -> dict[str, Any] | None:
    """After DELETE /x/{id}: GET /x/{id} must report "not found"."""
    if d["method"] != "DELETE" or not d["path"].rstrip("/").endswith("}"):
        return None
    read = next((x for x in pool if x["method"] == "GET" and x["path"] == d["path"]), None)
    if read is None or not req.get("path_params"):
        return None
    return {"name": "删除后查询应不存在", "api": f"GET {read['path']}",
            "request": {"method": "GET", "url": read["path"], "path_params": copy.deepcopy(req["path_params"])},
            "assert": [{"status": 404}]}


def generate_rule_cases(defs: list[dict[str, Any]], *, strategies: list[str] | tuple[str, ...] = DEFAULT_STRATEGIES,
                        per_api: int = 8, service_names: dict[int, str] | None = None,
                        all_defs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    hints = collect_hints(all_defs or defs)
    service_names = service_names or {}
    pool = all_defs or defs
    graph = dependency_graph(pool)
    by_id = {x["id"]: x for x in pool if x.get("id") is not None}
    out: list[dict[str, Any]] = []
    for d in defs:
        if d.get("status") == "removed" or d.get("kind") == "graphql":
            continue
        service = service_names.get(d.get("service_id"), d.get("service_name") or "")
        req = build_request(d, hints)
        setup, teardown = precondition_steps(d, req, graph, by_id, pool, hints)
        ok_status, ok_basis = _expected_success(d)
        bad_status, bad_basis = _expected_client_error(d)
        cases: list[dict[str, Any]] = []
        if "positive" in strategies:
            asserts: list[dict[str, Any]] = [{"status": ok_status}]
            ok_code = str(ok_status)
            if ok_code.isdigit() and ((d.get("responses") or {}).get(ok_code) or {}).get("schema"):
                asserts.append({"schema": "response"})
            preq = copy.deepcopy(req)
            if "data_checks" in strategies:
                asserts += data_assertions(d, preq)
            pos = _case(d, "positive", d.get("summary") or "", preq, asserts, service=service, polarity="positive",
                        basis=ok_basis, confidence=0.9 if ok_basis == "documented" else 0.7)
            gone = _deleted_check(d, preq, pool) if "data_checks" in strategies and setup else None
            if gone:
                pos["steps"].append(gone)
            cases.append(pos)
        targets = _field_targets(d)
        if "required" in strategies:
            for loc, name, schema, required in targets:
                if required and loc != "path":
                    cases.append(_case(d, "required", f"缺少 {name}", _mutate(req, loc, name, remove=True), [{"status": bad_status}],
                                       service=service, polarity="negative", basis=bad_basis, confidence=0.8 if bad_basis == "documented" else 0.6))
        if "type" in strategies:
            for loc, name, schema, required in targets:
                t = _first_type(schema)
                if t in ("integer", "number", "boolean") and loc in ("body", "query"):
                    cases.append(_case(d, "type", f"{name} 传字符串", _mutate(req, loc, name, "not_a_number"), [{"status": bad_status}],
                                       service=service, polarity="negative", basis=bad_basis, confidence=0.7 if bad_basis == "documented" else 0.55))
                elif t == "array" and loc == "body":
                    cases.append(_case(d, "type", f"{name} 传对象", _mutate(req, loc, name, {"x": 1}), [{"status": bad_status}],
                                       service=service, polarity="negative", basis=bad_basis, confidence=0.55))
        if "boundary" in strategies:
            for loc, name, schema, required in targets:
                if schema.get("maxLength") and loc in ("body", "query"):
                    n = int(schema["maxLength"])
                    cases.append(_case(d, "boundary", f"{name} 长度 {n + 1}（maxLength+1）", _mutate(req, loc, name, "a" * (n + 1)),
                                       [{"status": bad_status}], service=service, polarity="negative", basis=bad_basis, confidence=0.75))
                if schema.get("minLength") and int(schema["minLength"]) > 0 and loc in ("body", "query"):
                    n = int(schema["minLength"])
                    cases.append(_case(d, "boundary", f"{name} 长度 {n - 1}（minLength-1）", _mutate(req, loc, name, "a" * (n - 1)),
                                       [{"status": bad_status}], service=service, polarity="negative", basis=bad_basis, confidence=0.75))
                if schema.get("maximum") is not None and loc in ("body", "query"):
                    cases.append(_case(d, "boundary", f"{name} = maximum+1", _mutate(req, loc, name, schema["maximum"] + 1),
                                       [{"status": bad_status}], service=service, polarity="negative", basis=bad_basis, confidence=0.75))
                if schema.get("minimum") is not None and loc in ("body", "query"):
                    cases.append(_case(d, "boundary", f"{name} = minimum-1", _mutate(req, loc, name, schema["minimum"] - 1),
                                       [{"status": bad_status}], service=service, polarity="negative", basis=bad_basis, confidence=0.75))
        if "enum" in strategies:
            for loc, name, schema, required in targets:
                enum = schema.get("enum") or ((schema.get("items") or {}).get("enum") if _first_type(schema) == "array" else None)
                if enum and loc in ("body", "query"):
                    value: Any = ["__invalid__"] if _first_type(schema) == "array" and loc == "body" else "__invalid__"
                    cases.append(_case(d, "enum", f"{name} 非法枚举值", _mutate(req, loc, name, value), [{"status": bad_status}],
                                       service=service, polarity="negative", basis=bad_basis, confidence=0.8 if bad_basis == "documented" else 0.6))
        if "format" in strategies:
            for loc, name, schema, required in targets:
                fmt = str(schema.get("format") or "")
                bad = {"email": "not-an-email", "date": "2024-13-45", "date-time": "not-a-date", "uuid": "not-a-uuid"}.get(fmt)
                if bad and loc in ("body", "query"):
                    cases.append(_case(d, "format", f"{name} 格式非法（{fmt}）", _mutate(req, loc, name, bad), [{"status": bad_status}],
                                       service=service, polarity="negative", basis=bad_basis, confidence=0.6))
        if "special" in strategies:
            for loc, name, schema, required in targets:
                if _first_type(schema) == "string" and loc in ("body", "query") and not schema.get("enum"):
                    cases.append(_case(d, "special", f"{name} 特殊字符不应导致 5xx", _mutate(req, loc, name, "<script>x</script>' OR '1'='1 😀"),
                                       [{"status": {"not": "5xx"}}], service=service, polarity="negative", basis="convention", confidence=0.8))
                    break
        if "auth" in strategies and d.get("security"):
            cases.append(_case(d, "auth", "未携带凭据应被拒绝", req, [{"status": [401, 403]}], service=service, polarity="negative",
                               basis="convention", confidence=0.7, auth="none"))
        if setup:
            for c in cases:
                c["setup"] = copy.deepcopy(setup)
                if teardown and d["method"] != "DELETE":
                    c["teardown"] = copy.deepcopy(teardown)
        positives = [c for c in cases if c["_meta"]["polarity"] == "positive"]
        negatives = [c for c in cases if c["_meta"]["polarity"] != "positive"]
        out.extend((positives + negatives)[: max(1, per_api)])
    return out


# ---------------------------------------------------------------------------
# Dependency graph + CRUD chains (design §5.3)
# ---------------------------------------------------------------------------


def resource_of(path: str) -> str:
    segs = [s for s in path.split("/") if s and not s.startswith("{")]
    return re.sub(r"[^a-z0-9]", "", segs[-1].lower()) if segs else ""


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _id_path(schema: dict[str, Any] | None) -> str | None:
    """JSONPath of the identifier in a response schema (``$.id`` / ``$.data.id``)."""
    if not isinstance(schema, dict):
        return None
    props = schema.get("properties") or {}
    for key in ("id", "_id", "uuid"):
        if key in props:
            return f"$.{key}"
    for wrapper in ("data", "result", "item"):
        inner = props.get(wrapper)
        if isinstance(inner, dict):
            sub = _id_path(inner)
            if sub:
                return "$." + wrapper + sub[1:]
    for key in props:
        if key.lower().endswith("id"):
            return f"$.{key}"
    return None


def dependency_graph(defs: list[dict[str, Any]]) -> dict[str, Any]:
    """Producer → consumer edges by resource noun + identifier fields."""
    nodes = [{"id": d["id"], "key": f"{d['method']} {d['path']}", "resource": _singular(resource_of(d["path"]))} for d in defs]
    producers: dict[str, list[dict[str, Any]]] = {}
    for d in defs:
        if d["method"] in ("POST", "PUT") and not d["path"].rstrip("/").endswith("}"):
            schema = next(((r or {}).get("schema") for c, r in (d.get("responses") or {}).items() if str(c).startswith("2")), None)
            id_path = _id_path(schema) or _id_path((d.get("body") or {}).get("schema"))
            if id_path:
                producers.setdefault(_singular(resource_of(d["path"])), []).append({"def": d, "id_path": id_path})
    edges = []
    for d in defs:
        for p in d.get("params") or []:
            if p.get("in") != "path":
                continue
            pname = str(p["name"]).lower()
            res = _singular(resource_of(d["path"].split("{" + p["name"] + "}")[0]))
            candidates = producers.get(res) or producers.get(pname.removesuffix("id").removesuffix("_")) or []
            for prod in candidates:
                if prod["def"]["id"] != d["id"]:
                    edges.append({"from": prod["def"]["id"], "to": d["id"], "field": prod["id_path"], "param": p["name"],
                                  "via": "path", "resource": res})
    return {"nodes": nodes, "edges": edges}


def precondition_steps(d: dict[str, Any], req: dict[str, Any], graph: dict[str, Any], by_id: dict[int, dict[str, Any]],
                       pool: list[dict[str, Any]], hints: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Path ids come from a producer (POST /pet → $.id) instead of a guessed
    example: adds a setup step + extracts, rewires ``req`` in place, and a
    best-effort teardown (DELETE on the same resource template)."""
    setup: list[dict[str, Any]] = []
    teardown: list[dict[str, Any]] = []
    for edge in [e for e in graph.get("edges") or [] if e["to"] == d.get("id")]:
        param = edge["param"]
        if any(s.get("_param") == param for s in setup):
            continue
        prod = by_id.get(edge["from"])
        if prod is None or prod["method"] != "POST":
            continue
        preq = build_request(prod, hints)
        id_field = edge["field"].split(".")[-1]
        if isinstance(preq.get("json"), dict) and isinstance(preq["json"].get(id_field), int):
            preq["json"][id_field] = "{{$randInt(100000000, 999999999)}}"
        var = f"pre_{re.sub(r'[^A-Za-z0-9_]', '_', param)}"
        setup.append({"name": f"前置：创建 {edge.get('resource') or 'resource'}", "api": f"POST {prod['path']}", "request": preq,
                      "extract": {var: edge["field"]}, "assert": [{"status": "2xx"}], "auth": "default", "_param": param})
        req.setdefault("path_params", {})[param] = "{{" + var + "}}"
        delete = next((x for x in pool if x["method"] == "DELETE" and x["path"] == d["path"]), None) or next(
            (x for x in pool if x["method"] == "DELETE" and x["path"].endswith("{" + param + "}")
             and resource_of(x["path"]) == resource_of(d["path"].split("{" + param + "}")[0] + "{" + param + "}")), None)
        if delete is not None:
            teardown.append({"name": "清理：删除前置数据", "api": f"DELETE {delete['path']}", "auth": "default",
                             "request": {"method": "DELETE", "url": delete["path"], "path_params": {param: "{{" + var + "}}"}}})
    for s in setup:
        s.pop("_param", None)
    return setup, teardown


def crud_chains(defs: list[dict[str, Any]], *, service_names: dict[int, str] | None = None,
                all_defs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """create → read (equals) → update → read → delete → read (404)."""
    hints = collect_hints(all_defs or defs)
    service_names = service_names or {}
    by_res: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for d in defs:
        if d.get("status") == "removed":
            continue
        res = _singular(resource_of(d["path"]))
        if not res:
            continue
        has_param = d["path"].rstrip("/").endswith("}")
        slot = by_res.setdefault(res, {})
        slot.setdefault(f"{d['method']}{'_id' if has_param else ''}", []).append(d)
    chains = []
    for res, ops in by_res.items():
        create = (ops.get("POST") or [None])[0]
        read = (ops.get("GET_id") or [None])[0]
        if not create or not read:
            continue
        schema = next(((r or {}).get("schema") for c, r in (create.get("responses") or {}).items() if str(c).startswith("2")), None)
        id_path = _id_path(schema)
        body_req = build_request(create, hints)
        body = body_req.get("json") if isinstance(body_req.get("json"), dict) else None
        if not id_path and body is not None and "id" in body:
            id_path = "$.id"
        if not id_path:
            continue
        id_field = id_path.split(".")[-1]
        if body is not None and id_field in body and isinstance(body[id_field], int):
            body[id_field] = "{{$randInt(100000000, 999999999)}}"
        read_param = next((p["name"] for p in read.get("params") or [] if p.get("in") == "path"), "id")
        service = service_names.get(create.get("service_id"), create.get("service_name") or "")
        var = f"{res}_id"
        steps: list[dict[str, Any]] = [
            {"name": f"创建 {res}", "api": f"POST {create['path']}", "request": body_req, "extract": {var: id_path},
             "assert": [{"status": _expected_success(create)[0]}]},
            {"name": f"按 ID 查询 {res}", "api": f"GET {read['path']}",
             "request": {"method": "GET", "url": read["path"], "path_params": {read_param: "{{" + var + "}}"}},
             "assert": [{"status": _expected_success(read)[0]}, {"jsonpath": id_path if not id_path.startswith("$.data") else id_path,
                                                                 "equals": "{{" + var + "}}"}]},
        ]
        update = (ops.get("PUT") or ops.get("PUT_id") or ops.get("PATCH_id") or [None])[0]
        if update is not None and body is not None:
            upd_req = build_request(update, hints)
            if isinstance(upd_req.get("json"), dict):
                upd_req["json"] = {**upd_req["json"], **({id_field: "{{" + var + "}}"} if id_field in upd_req["json"] else {})}
                changed_field = next((k for k, v in upd_req["json"].items() if isinstance(v, str) and k != id_field and not (k in ("status",))), None)
                if changed_field:
                    upd_req["json"][changed_field] = "{{$prefix}}updated"
            if update["path"].rstrip("/").endswith("}"):
                upd_param = next((p["name"] for p in update.get("params") or [] if p.get("in") == "path"), read_param)
                upd_req["path_params"] = {upd_param: "{{" + var + "}}"}
            step = {"name": f"更新 {res}", "api": f"{update['method']} {update['path']}", "request": upd_req,
                    "assert": [{"status": _expected_success(update)[0]}]}
            if isinstance(upd_req.get("json"), dict) and changed_field:
                step_read = {"name": f"更新后查询 {res}", "api": f"GET {read['path']}",
                             "request": {"method": "GET", "url": read["path"], "path_params": {read_param: "{{" + var + "}}"}},
                             "assert": [{"status": _expected_success(read)[0]},
                                        {"jsonpath": f"$.{changed_field}", "equals": "{{$prefix}}updated"}]}
                steps += [step, step_read]
            else:
                steps.append(step)
        delete = (ops.get("DELETE_id") or [None])[0]
        teardown = []
        if delete is not None:
            del_param = next((p["name"] for p in delete.get("params") or [] if p.get("in") == "path"), read_param)
            steps.append({"name": f"删除 {res}", "api": f"DELETE {delete['path']}",
                          "request": {"method": "DELETE", "url": delete["path"], "path_params": {del_param: "{{" + var + "}}"}},
                          "assert": [{"status": "2xx"}]})
            steps.append({"name": f"删除后查询 {res} 应不存在", "api": f"GET {read['path']}",
                          "request": {"method": "GET", "url": read["path"], "path_params": {read_param: "{{" + var + "}}"}},
                          "assert": [{"status": 404}]})
        chains.append({
            "name": f"【CRUD 链路】{res}：创建 → 查询 → 更新 → 删除",
            "tags": ["rule", "crud_chain", res],
            "service": service,
            "steps": steps,
            "teardown": teardown,
            "_meta": {"def_id": None, "def_ids": [x["id"] for x in (create, read, update, delete) if x], "design_method": "crud_chain",
                      "expect_basis": "convention", "confidence": 0.75, "polarity": "positive"},
        })
    return chains


def summarize_defs(defs: list[dict[str, Any]], *, limit_chars: int = 12000) -> str:
    """Compact interface briefing for the LLM (no examples, no descriptions beyond summary)."""
    lines = []
    for d in defs:
        params = ", ".join(f"{p['in']}:{p['name']}{'*' if p.get('required') else ''}" for p in d.get("params") or [])
        body = (d.get("body") or {}).get("schema") or {}
        body_fields = ", ".join(f"{k}{'*' if k in (body.get('required') or []) else ''}:{_first_type(v) if isinstance(v, dict) else '?'}"
                                for k, v in list((body.get("properties") or {}).items())[:20])
        resp = []
        for code, r in list((d.get("responses") or {}).items())[:4]:
            schema = (r or {}).get("schema") or {}
            fields = list((schema.get("properties") or {}).keys())[:12] if isinstance(schema, dict) else []
            if not fields and isinstance(schema, dict) and isinstance(schema.get("items"), dict):
                fields = ["[]" + k for k in list((schema["items"].get("properties") or {}).keys())[:10]]
            resp.append(f"{code}{'{' + ','.join(fields) + '}' if fields else ''}")
        line = f"#{d['id']} {d['method']} {d['path']} — {d.get('summary') or ''}"
        if params:
            line += f" | params: {params}"
        if body_fields:
            ctype = str((d.get("body") or {}).get("content_type") or "")
            enc = "form" if "x-www-form-urlencoded" in ctype else "multipart" if "multipart" in ctype else "json" if "json" in ctype or not ctype else ctype
            line += f" | body({enc}): {body_fields}"
        if resp:
            line += f" | resp: {' '.join(resp)}"
        if d.get("security"):
            line += f" | auth: {','.join(d['security'])}"
        lines.append(line)
    text = "\n".join(lines)
    return text if len(text) <= limit_chars else text[:limit_chars] + "\n…(truncated)"


def sample_ids(body: Any, id_path: str) -> list[Any]:
    try:
        return jsonpath(body, id_path)
    except Exception:  # noqa: BLE001
        return []


__all__ = [
    "DEFAULT_STRATEGIES",
    "build_request",
    "collect_hints",
    "crud_chains",
    "dependency_graph",
    "generate_rule_cases",
    "resource_of",
    "summarize_defs",
    "synth_value",
]
