"""Interface-document importers (design §5.1).

Sources: OpenAPI 3.x · Swagger 2.0 · Postman Collection v2.1 · Apifox
(native export) · YApi (JSON export) · HAR (browser recording) · cURL.

Every importer produces an :class:`ImportResult` of *normalised* interface
definitions::

    {method, path, operation_id, summary, description, tags, kind,
     params: [{name, in, required, schema, description, example}],
     body: {content_type, schema, example, required},
     responses: {"200": {description, schema, content_type, example}},
     security: [scheme names]}

plus optional seed cases (Postman requests / HAR flows / cURL commands keep
their concrete requests as DSL cases).
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import re
import shlex
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

import yaml

_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_DESCRIPTIVE = {"description", "summary", "title", "example", "examples", "x-apifox", "x-apifox-orders", "externalDocs", "xml"}


class ImportError_(ValueError):
    """Raised when a document cannot be recognised or parsed."""


@dataclass
class ImportResult:
    kind: str
    title: str = ""
    base_path: str = ""
    suggested_url: str = ""
    defs: list[dict[str, Any]] = field(default_factory=list)
    cases: list[dict[str, Any]] = field(default_factory=list)
    security_schemes: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def load_document(text: str) -> Any:
    text = (text or "").strip()
    if not text:
        raise ImportError_("empty document")
    if text.startswith("curl ") or "\ncurl " in text:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ImportError_(f"not valid JSON / YAML: {exc}") from exc


def detect_kind(doc: Any) -> str:
    if isinstance(doc, str):
        if doc.lstrip().startswith("curl"):
            return "curl"
        raise ImportError_("unrecognised text document (expected JSON / YAML / cURL)")
    if isinstance(doc, dict):
        if "openapi" in doc and "paths" in doc:
            return "openapi3"
        if "swagger" in doc and "paths" in doc:
            return "swagger2"
        if "apifoxProject" in doc or "apiCollection" in doc:
            return "apifox"
        info = doc.get("info") or {}
        if "_postman_id" in info or "postman" in str(info.get("schema", "")) or ("item" in doc and isinstance(doc.get("item"), list)):
            return "postman"
        if isinstance(doc.get("log"), dict) and "entries" in doc["log"]:
            return "har"
    if isinstance(doc, list) and doc and isinstance(doc[0], dict) and "list" in doc[0] and ("name" in doc[0] or "desc" in doc[0]):
        return "yapi"
    raise ImportError_("unrecognised document: expected OpenAPI / Swagger / Postman / Apifox / YApi / HAR / cURL")


def import_document(text: str, *, kind: str = "auto", source_url: str = "") -> ImportResult:
    doc = load_document(text)
    kind = detect_kind(doc) if kind in ("", "auto") else kind
    handler = {
        "openapi3": _import_openapi3,
        "openapi": _import_openapi3,
        "swagger2": _import_swagger2,
        "postman": _import_postman,
        "apifox": _import_apifox,
        "yapi": _import_yapi,
        "har": _import_har,
        "curl": _import_curl,
    }.get(kind)
    if handler is None:
        raise ImportError_(f"unsupported kind: {kind}")
    result = handler(doc, source_url)
    seen: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
    for d in result.defs:
        d["method"] = str(d.get("method") or "GET").upper()
        d["path"] = normalize_path(str(d.get("path") or "/"))
        d.setdefault("kind", "graphql" if d["path"].rstrip("/").endswith("graphql") else "rest")
        d.setdefault("source", result.kind)
        d.setdefault("params", [])
        d.setdefault("body", {})
        d.setdefault("responses", {})
        d.setdefault("tags", [])
        d.setdefault("security", [])
        d["fingerprint"] = fingerprint(d)
        key = (d["method"], d["path"])
        if key in seen:
            result.warnings.append(f"duplicate interface merged: {key[0]} {key[1]}")
            continue
        seen[key] = d
    result.defs = list(seen.values())
    return result


def normalize_path(path: str) -> str:
    path = path.split("?")[0].strip() or "/"
    path = re.sub(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}", r"{\1}", path)  # Postman {{var}}
    path = re.sub(r"(?<=/):([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", path)  # :id
    if not path.startswith("/"):
        path = "/" + path
    return re.sub(r"/{2,}", "/", path)


def _strip_descriptive(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_descriptive(v) for k, v in sorted(value.items()) if k not in _DESCRIPTIVE}
    if isinstance(value, list):
        return [_strip_descriptive(v) for v in value]
    return value


def fingerprint(d: dict[str, Any]) -> str:
    core = {
        "params": sorted(
            ({"name": p.get("name"), "in": p.get("in"), "required": bool(p.get("required")), "schema": _strip_descriptive(p.get("schema") or {})}
             for p in d.get("params") or []),
            key=lambda p: (str(p["in"]), str(p["name"])),
        ),
        "body": _strip_descriptive({k: v for k, v in (d.get("body") or {}).items() if k != "example"}),
        "responses": {code: _strip_descriptive((r or {}).get("schema") or {}) for code, r in (d.get("responses") or {}).items()},
        "security": sorted(d.get("security") or []),
    }
    return hashlib.sha1(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ---------------------------------------------------------------------------
# $ref resolution
# ---------------------------------------------------------------------------


class _Resolver:
    def __init__(self, root: dict[str, Any], max_depth: int = 30) -> None:
        self.root = root
        self.max_depth = max_depth

    def lookup(self, ref: str) -> Any:
        if not ref.startswith("#/"):
            return None
        node: Any = self.root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return None
        return node

    def resolve(self, value: Any, depth: int = 0, stack: tuple[str, ...] = ()) -> Any:
        if depth > self.max_depth and isinstance(value, dict) and "$ref" in value:
            # only $ref expansion is cut — structural keys are kept as-is
            return {"type": "object", "description": "(depth limit)"}
        if isinstance(value, dict):
            if "$ref" in value and isinstance(value["$ref"], str):
                ref = value["$ref"]
                if ref in stack:
                    return {"type": "object", "description": f"(circular {ref.split('/')[-1]})"}
                target = self.lookup(ref)
                if target is None:
                    return {"type": "object", "description": f"(unresolved {ref})"}
                merged = self.resolve(target, depth + 1, stack + (ref,))
                extra = {k: v for k, v in value.items() if k != "$ref"}
                if extra and isinstance(merged, dict):
                    merged = {**merged, **self.resolve(extra, depth + 1, stack)}
                if isinstance(merged, dict) and "title" not in merged:
                    merged = {**merged, "title": ref.split("/")[-1]}
                return merged
            if "allOf" in value and isinstance(value["allOf"], list):
                merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
                for part in value["allOf"]:
                    r = self.resolve(part, depth + 1, stack)
                    if isinstance(r, dict):
                        merged["properties"].update(r.get("properties") or {})
                        merged["required"] += [x for x in r.get("required") or [] if x not in merged["required"]]
                        for k, v in r.items():
                            if k not in ("properties", "required", "type", "title"):
                                merged.setdefault(k, v)
                rest = {k: self.resolve(v, depth + 1, stack) for k, v in value.items() if k != "allOf"}
                merged.update({k: v for k, v in rest.items() if k not in ("properties", "required")})
                if not merged["required"]:
                    merged.pop("required")
                return merged
            return {k: self.resolve(v, depth + 1, stack) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve(v, depth + 1, stack) for v in value]
        return value


# ---------------------------------------------------------------------------
# OpenAPI 3
# ---------------------------------------------------------------------------


def _pick_content(content: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(content, dict) or not content:
        return "", {}
    for ctype in ("application/json", "application/x-www-form-urlencoded", "multipart/form-data"):
        if ctype in content:
            return ctype, content[ctype] or {}
    for ctype, media in content.items():
        if "json" in ctype:
            return ctype, media or {}
    ctype = next(iter(content))
    return ctype, content[ctype] or {}


def _media_example(media: dict[str, Any]) -> Any:
    if "example" in media:
        return media["example"]
    examples = media.get("examples")
    if isinstance(examples, dict) and examples:
        first = next(iter(examples.values()))
        if isinstance(first, dict):
            return first.get("value")
    return None


def _import_openapi3(doc: dict[str, Any], source_url: str) -> ImportResult:
    resolver = _Resolver(doc)
    info = doc.get("info") or {}
    result = ImportResult(kind="openapi3", title=str(info.get("title") or "openapi"))
    servers = doc.get("servers") or []
    if servers and isinstance(servers[0], dict):
        server = str(servers[0].get("url") or "")
        for var, spec in (servers[0].get("variables") or {}).items():
            server = server.replace("{" + var + "}", str((spec or {}).get("default", "")))
        if server.startswith(("http://", "https://")):
            result.suggested_url = server.rstrip("/")
            result.base_path = urlsplit(server).path.rstrip("/")
        else:
            result.base_path = server.rstrip("/")
            if source_url:
                result.suggested_url = urljoin(source_url, server or "/").rstrip("/")
    schemes = ((doc.get("components") or {}).get("securitySchemes")) or {}
    result.security_schemes = resolver.resolve(schemes)
    global_security = [name for req in doc.get("security") or [] for name in (req or {})]
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        item = resolver.resolve(item)
        shared = item.get("parameters") or []
        for method in _HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            params: dict[tuple[str, str], dict[str, Any]] = {}
            for p in list(shared) + list(op.get("parameters") or []):
                if not isinstance(p, dict) or not p.get("name"):
                    continue
                schema = p.get("schema") or {}
                params[(str(p.get("in")), str(p["name"]))] = {
                    "name": str(p["name"]),
                    "in": str(p.get("in") or "query"),
                    "required": bool(p.get("required")) or p.get("in") == "path",
                    "schema": schema,
                    "description": str(p.get("description") or "")[:500],
                    "example": p.get("example", schema.get("example") if isinstance(schema, dict) else None),
                }
            body: dict[str, Any] = {}
            rb = op.get("requestBody")
            if isinstance(rb, dict):
                ctype, media = _pick_content(rb.get("content") or {})
                body = {"content_type": ctype, "schema": media.get("schema") or {}, "example": _media_example(media),
                        "required": bool(rb.get("required"))}
            responses: dict[str, Any] = {}
            for code, resp in (op.get("responses") or {}).items():
                if not isinstance(resp, dict):
                    continue
                ctype, media = _pick_content(resp.get("content") or {})
                responses[str(code)] = {
                    "description": str(resp.get("description") or "")[:300],
                    "schema": media.get("schema") or {},
                    "content_type": ctype,
                    "example": _media_example(media),
                }
            security = op.get("security")
            sec_names = [name for req in security or [] for name in (req or {})] if security is not None else global_security
            result.defs.append({
                "method": method.upper(),
                "path": path,
                "operation_id": op.get("operationId") or "",
                "summary": op.get("summary") or "",
                "description": op.get("description") or "",
                "tags": [str(t) for t in op.get("tags") or []],
                "params": list(params.values()),
                "body": body,
                "responses": responses,
                "security": sec_names,
                "deprecated": bool(op.get("deprecated")),
            })
    return result


# ---------------------------------------------------------------------------
# Swagger 2
# ---------------------------------------------------------------------------


def _import_swagger2(doc: dict[str, Any], source_url: str) -> ImportResult:
    resolver = _Resolver(doc)
    info = doc.get("info") or {}
    result = ImportResult(kind="swagger2", title=str(info.get("title") or "swagger"))
    base_path = str(doc.get("basePath") or "").rstrip("/")
    result.base_path = base_path
    host = doc.get("host")
    schemes = doc.get("schemes") or ["https"]
    if host:
        result.suggested_url = f"{schemes[0]}://{host}{base_path}".rstrip("/")
    elif source_url:
        result.suggested_url = urljoin(source_url, base_path or "/").rstrip("/")
    result.security_schemes = resolver.resolve(doc.get("securityDefinitions") or {})
    global_security = [name for req in doc.get("security") or [] for name in (req or {})]
    consumes_global = doc.get("consumes") or ["application/json"]
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        item = resolver.resolve(item)
        shared = item.get("parameters") or []
        for method in _HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            params = []
            body: dict[str, Any] = {}
            form_props: dict[str, Any] = {}
            form_required: list[str] = []
            for p in list(shared) + list(op.get("parameters") or []):
                if not isinstance(p, dict):
                    continue
                where = p.get("in")
                if where == "body":
                    body = {"content_type": (op.get("consumes") or consumes_global)[0], "schema": p.get("schema") or {},
                            "example": (p.get("schema") or {}).get("example"), "required": bool(p.get("required"))}
                elif where == "formData":
                    form_props[p["name"]] = {k: v for k, v in p.items() if k in ("type", "format", "enum", "minimum", "maximum", "minLength", "maxLength", "pattern", "items", "default")}
                    if p.get("required"):
                        form_required.append(p["name"])
                else:
                    schema = {k: v for k, v in p.items() if k in ("type", "format", "enum", "minimum", "maximum", "minLength", "maxLength", "pattern", "items", "default")}
                    params.append({"name": p.get("name"), "in": where, "required": bool(p.get("required")) or where == "path",
                                   "schema": schema, "description": str(p.get("description") or "")[:500], "example": p.get("x-example")})
            if form_props:
                consumes = op.get("consumes") or consumes_global
                ctype = next((c for c in consumes if "form" in c), "application/x-www-form-urlencoded")
                body = {"content_type": ctype, "schema": {"type": "object", "properties": form_props, "required": form_required},
                        "example": None, "required": bool(form_required)}
            responses = {}
            for code, resp in (op.get("responses") or {}).items():
                if isinstance(resp, dict):
                    responses[str(code)] = {"description": str(resp.get("description") or "")[:300], "schema": resp.get("schema") or {},
                                            "content_type": "application/json", "example": (resp.get("examples") or {}).get("application/json")}
            security = op.get("security")
            result.defs.append({
                "method": method.upper(), "path": path, "operation_id": op.get("operationId") or "",
                "summary": op.get("summary") or "", "description": op.get("description") or "",
                "tags": [str(t) for t in op.get("tags") or []], "params": params, "body": body, "responses": responses,
                "security": [n for req in security or [] for n in (req or {})] if security is not None else global_security,
            })
    return result


# ---------------------------------------------------------------------------
# Schema inference (HAR / Postman / cURL examples)
# ---------------------------------------------------------------------------


def infer_schema(value: Any, depth: int = 0) -> dict[str, Any]:
    if depth > 8:
        return {}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if value is None:
        return {}
    if isinstance(value, list):
        return {"type": "array", "items": infer_schema(value[0], depth + 1) if value else {}}
    if isinstance(value, dict):
        return {"type": "object", "properties": {str(k): infer_schema(v, depth + 1) for k, v in list(value.items())[:80]}}
    return {}


def _try_json(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Postman v2.1
# ---------------------------------------------------------------------------


def _pm_url(url: Any) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """→ (raw, path, query, path variables)."""
    if isinstance(url, str):
        parts = urlsplit(url.replace("{{", "__L").replace("}}", "R__"))
        raw = url
        path = parts.path.replace("__L", "{{").replace("R__", "}}")
        query = [{"key": k, "value": v} for k, v in parse_qsl(parts.query.replace("__L", "{{").replace("R__", "}}"))]
        return raw, path, query, []
    if not isinstance(url, dict):
        return "", "/", [], []
    raw = str(url.get("raw") or "")
    segs = url.get("path") or []
    if isinstance(segs, str):
        segs = [segs]
    path = "/" + "/".join(str(s) for s in segs)
    return raw, path, list(url.get("query") or []), list(url.get("variable") or [])


def _pm_host(url: Any) -> str:
    if isinstance(url, dict):
        host = url.get("host")
        if isinstance(host, list):
            host = ".".join(host)
        proto = url.get("protocol")
        host = str(host or "")
        if host and proto:
            return f"{proto}://{host}"
        return host
    if isinstance(url, str):
        m = re.match(r"^((?:https?://)?[^/]+)", url)
        return m.group(1) if m else ""
    return ""


def _pm_tests(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    asserts = []
    for ev in events or []:
        if ev.get("listen") != "test":
            continue
        script = ev.get("script") or {}
        lines = script.get("exec") or []
        code = "\n".join(lines) if isinstance(lines, list) else str(lines)
        for m in re.finditer(r"to\.have\.status\((\d{3})\)|response\.code\)\.to\.(?:eql|equal)\((\d{3})\)", code):
            asserts.append({"status": int(m.group(1) or m.group(2))})
        for m in re.finditer(r"to\.have\.header\(['\"]([^'\"]+)['\"]\)", code):
            asserts.append({"header": m.group(1), "exists": True})
        for m in re.finditer(r"responseTime\)\.to\.be\.below\((\d+)\)", code):
            asserts.append({"latency_ms": {"lt": int(m.group(1))}})
    return asserts


def _import_postman(doc: dict[str, Any], source_url: str) -> ImportResult:
    info = doc.get("info") or {}
    result = ImportResult(kind="postman", title=str(info.get("name") or "postman"))
    variables = {str(v.get("key")): v.get("value") for v in doc.get("variable") or [] if isinstance(v, dict) and v.get("key")}
    result.variables = variables
    hosts: Counter[str] = Counter()

    def walk(items: list[Any], folder: list[str]) -> None:
        for it in items or []:
            if not isinstance(it, dict):
                continue
            if "item" in it:
                walk(it["item"], folder + [str(it.get("name") or "")])
                continue
            req = it.get("request")
            if req is None:
                continue
            if isinstance(req, str):
                req = {"method": "GET", "url": req}
            method = str(req.get("method") or "GET").upper()
            raw, path, query, path_vars = _pm_url(req.get("url"))
            host = _pm_host(req.get("url"))
            if host:
                hosts[host] += 1
            headers = {str(h.get("key")): str(h.get("value") or "") for h in req.get("header") or []
                       if isinstance(h, dict) and h.get("key") and not h.get("disabled")}
            params = [{"name": str(q.get("key")), "in": "query", "required": False, "schema": {"type": "string"},
                       "description": str(q.get("description") or "")[:300], "example": q.get("value")}
                      for q in query if isinstance(q, dict) and q.get("key") and not q.get("disabled")]
            norm_path = normalize_path(path)
            for name in re.findall(r"\{([^}]+)\}", norm_path):
                ex = next((v.get("value") for v in path_vars if isinstance(v, dict) and v.get("key") == name), None)
                params.append({"name": name, "in": "path", "required": True, "schema": {"type": "string"}, "description": "", "example": ex})
            for k, v in headers.items():
                if k.lower() not in ("content-type", "accept", "authorization", "cookie"):
                    params.append({"name": k, "in": "header", "required": False, "schema": {"type": "string"}, "description": "", "example": v})
            body_spec: dict[str, Any] = {}
            request_body: dict[str, Any] = {}
            b = req.get("body") or {}
            mode = b.get("mode")
            if mode == "raw" and b.get("raw"):
                data = _try_json(b["raw"])
                if data is not None:
                    body_spec = {"content_type": "application/json", "schema": infer_schema(data), "example": data}
                    request_body = {"json": data}
                else:
                    body_spec = {"content_type": headers.get("Content-Type", "text/plain"), "schema": {"type": "string"}, "example": b["raw"]}
                    request_body = {"body": b["raw"]}
            elif mode in ("urlencoded", "formdata"):
                fields = {str(f.get("key")): f.get("value") for f in b.get(mode) or [] if isinstance(f, dict) and f.get("key") and not f.get("disabled")}
                body_spec = {"content_type": "application/x-www-form-urlencoded", "example": fields,
                             "schema": {"type": "object", "properties": {k: {"type": "string"} for k in fields}}}
                request_body = {"form": fields}
            elif mode == "graphql":
                gql = b.get("graphql") or {}
                body_spec = {"content_type": "application/json", "schema": {"type": "object"}, "example": gql}
                request_body = {"graphql": {"query": gql.get("query") or "", "variables": _try_json(gql.get("variables")) or {}}}
            responses: dict[str, Any] = {}
            for ex in it.get("response") or []:
                if isinstance(ex, dict) and ex.get("code"):
                    data = _try_json(ex.get("body"))
                    responses[str(ex["code"])] = {"description": str(ex.get("name") or "")[:200], "schema": infer_schema(data) if data is not None else {},
                                                  "content_type": "application/json" if data is not None else "", "example": data}
            name = str(it.get("name") or f"{method} {norm_path}")
            result.defs.append({"method": method, "path": norm_path, "summary": name, "description": str(req.get("description") or "")[:2000],
                                "tags": [f for f in folder if f][-1:], "params": params, "body": body_spec, "responses": responses})
            asserts = _pm_tests(it.get("event") or []) or ([{"status": int(next(iter(responses)))}] if responses and next(iter(responses)).isdigit() else [{"status": "2xx"}])
            step_req: dict[str, Any] = {"method": method, "url": _pm_case_url(path)}
            q = {str(x.get("key")): x.get("value") for x in query if isinstance(x, dict) and x.get("key") and not x.get("disabled")}
            if q:
                step_req["params"] = q
            hdrs = {k: v for k, v in headers.items() if k.lower() not in ("content-type",)}
            if hdrs:
                step_req["headers"] = hdrs
            pv = {str(v.get("key")): v.get("value") for v in path_vars if isinstance(v, dict) and v.get("key")}
            if pv:
                step_req["path_params"] = pv
            step_req.update(request_body)
            case: dict[str, Any] = {
                "name": name,
                "tags": ["postman"] + [f for f in folder if f][-1:],
                "steps": [{"name": name, "api": f"{method} {norm_path}", "request": step_req, "assert": asserts}],
            }
            used = {v for v in re.findall(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}", json.dumps(step_req, ensure_ascii=False))}
            case_vars = {k: v for k, v in variables.items() if k in used}
            if case_vars:
                case["variables"] = case_vars
            result.cases.append(case)

    walk(doc.get("item") or [], [])
    if hosts:
        host = hosts.most_common(1)[0][0]
        resolved = re.sub(r"\{\{\s*([^}]+?)\s*\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), host)
        if resolved.startswith(("http://", "https://")):
            result.suggested_url = resolved.rstrip("/")
        elif "{{" not in resolved and resolved:
            result.suggested_url = "https://" + resolved
        if "{{" in host:
            result.warnings.append(f"base URL uses Postman variable(s): {host} — set the service address in the environment")
    return result


def _pm_case_url(path: str) -> str:
    """Postman path → DSL URL: ``:id`` → ``{id}`` (path_params), ``{{var}}`` kept as template."""
    path = re.sub(r"(?<=/):([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", path)
    return path if path.startswith("/") else "/" + path


# ---------------------------------------------------------------------------
# Apifox (native export)
# ---------------------------------------------------------------------------


def _apifox_schema(schema: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    if depth > 10:
        return {}
    if isinstance(schema, dict):
        if "$ref" in schema:
            key = str(schema["$ref"]).split("/")[-1]
            target = defs.get(key)
            return _apifox_schema(target, defs, depth + 1) if target is not None else {"type": "object"}
        return {k: _apifox_schema(v, defs, depth + 1) for k, v in schema.items() if not str(k).startswith("x-apifox")}
    if isinstance(schema, list):
        return [_apifox_schema(v, defs, depth + 1) for v in schema]
    return schema


def _import_apifox(doc: dict[str, Any], source_url: str) -> ImportResult:
    info = doc.get("info") or {}
    result = ImportResult(kind="apifox", title=str(info.get("name") or doc.get("name") or "apifox"))
    schema_defs: dict[str, Any] = {}

    def collect_schemas(items: list[Any]) -> None:
        for it in items or []:
            if not isinstance(it, dict):
                continue
            if "items" in it:
                collect_schemas(it["items"])
            schema = (it.get("schema") or {}).get("jsonSchema") if isinstance(it.get("schema"), dict) else None
            if schema is not None:
                for key in (str(it.get("id") or ""), str(it.get("name") or "")):
                    if key:
                        schema_defs[key] = schema

    collect_schemas(doc.get("schemaCollection") or [])
    envs = doc.get("environments") or []
    for env in envs:
        urls = (env or {}).get("baseUrls") or {}
        url = urls.get("default") or (env or {}).get("baseUrl") or next(iter(urls.values()), "")
        if url:
            result.suggested_url = str(url).rstrip("/")
            break

    def walk(items: list[Any], folder: str) -> None:
        for it in items or []:
            if not isinstance(it, dict):
                continue
            api = it.get("api")
            if isinstance(api, dict):
                params = []
                p = api.get("parameters") or {}
                for where in ("path", "query", "header", "cookie"):
                    for prm in p.get(where) or []:
                        if not isinstance(prm, dict) or not prm.get("name"):
                            continue
                        params.append({"name": prm["name"], "in": where, "required": bool(prm.get("required")) or where == "path",
                                       "schema": {"type": prm.get("type") or "string", **({"enum": prm["enum"]} if prm.get("enum") else {})},
                                       "description": str(prm.get("description") or "")[:300], "example": prm.get("example")})
                rb = api.get("requestBody") or {}
                body: dict[str, Any] = {}
                rtype = rb.get("type") or ""
                if rtype and rtype != "none":
                    if "json" in rtype:
                        body = {"content_type": "application/json", "schema": _apifox_schema(rb.get("jsonSchema") or {}, schema_defs),
                                "example": _try_json(rb.get("example")), "required": True}
                    else:
                        props = {str(x.get("name")): {"type": x.get("type") or "string"} for x in rb.get("parameters") or [] if isinstance(x, dict) and x.get("name")}
                        req = [str(x.get("name")) for x in rb.get("parameters") or [] if isinstance(x, dict) and x.get("required")]
                        body = {"content_type": rtype if "/" in rtype else "application/x-www-form-urlencoded",
                                "schema": {"type": "object", "properties": props, "required": req}, "example": None, "required": bool(req)}
                responses = {}
                for r in api.get("responses") or []:
                    if isinstance(r, dict):
                        code = str(r.get("code") or r.get("httpCode") or "200")
                        responses[code] = {"description": str(r.get("name") or "")[:200],
                                           "schema": _apifox_schema(r.get("jsonSchema") or {}, schema_defs),
                                           "content_type": "application/json", "example": None}
                result.defs.append({
                    "method": str(api.get("method") or "get").upper(), "path": str(api.get("path") or "/"),
                    "operation_id": str(api.get("operationId") or ""), "summary": str(it.get("name") or api.get("name") or ""),
                    "description": str(api.get("description") or "")[:2000],
                    "tags": [str(t) for t in api.get("tags") or []] or ([folder] if folder else []),
                    "params": params, "body": body, "responses": responses,
                })
            if isinstance(it.get("items"), list):
                walk(it["items"], str(it.get("name") or folder))

    walk(doc.get("apiCollection") or [], "")
    if not result.defs:
        result.warnings.append("no interfaces found — export from Apifox as 'Apifox' or 'OpenAPI' format")
    return result


# ---------------------------------------------------------------------------
# YApi
# ---------------------------------------------------------------------------


def _import_yapi(doc: list[dict[str, Any]], source_url: str) -> ImportResult:
    result = ImportResult(kind="yapi", title="YApi")
    for cat in doc:
        if not isinstance(cat, dict):
            continue
        cat_name = str(cat.get("name") or "")
        for api in cat.get("list") or []:
            if not isinstance(api, dict):
                continue
            params = []
            for q in api.get("req_query") or []:
                params.append({"name": q.get("name"), "in": "query", "required": str(q.get("required")) == "1",
                               "schema": {"type": "string"}, "description": str(q.get("desc") or "")[:300], "example": q.get("example")})
            for h in api.get("req_headers") or []:
                if str(h.get("name", "")).lower() == "content-type":
                    continue
                params.append({"name": h.get("name"), "in": "header", "required": str(h.get("required")) == "1",
                               "schema": {"type": "string"}, "description": str(h.get("desc") or "")[:300], "example": h.get("value") or h.get("example")})
            for pp in api.get("req_params") or []:
                params.append({"name": pp.get("name"), "in": "path", "required": True, "schema": {"type": "string"},
                               "description": str(pp.get("desc") or "")[:300], "example": pp.get("example")})
            body: dict[str, Any] = {}
            btype = api.get("req_body_type")
            if btype == "json" and api.get("req_body_other"):
                parsed = _try_json(api["req_body_other"])
                if isinstance(parsed, dict) and (api.get("req_body_is_json_schema") or "properties" in parsed or parsed.get("type") == "object"):
                    body = {"content_type": "application/json", "schema": parsed, "example": None, "required": True}
                elif parsed is not None:
                    body = {"content_type": "application/json", "schema": infer_schema(parsed), "example": parsed, "required": True}
            elif btype == "form":
                props = {str(f.get("name")): {"type": "string"} for f in api.get("req_body_form") or [] if f.get("name")}
                req = [str(f.get("name")) for f in api.get("req_body_form") or [] if str(f.get("required")) == "1"]
                body = {"content_type": "application/x-www-form-urlencoded", "schema": {"type": "object", "properties": props, "required": req},
                        "example": None, "required": bool(req)}
            responses = {}
            if api.get("res_body"):
                parsed = _try_json(api["res_body"])
                if isinstance(parsed, dict):
                    schema = parsed if (api.get("res_body_is_json_schema") or "properties" in parsed) else infer_schema(parsed)
                    responses["200"] = {"description": "OK", "schema": schema, "content_type": "application/json", "example": None}
            result.defs.append({
                "method": str(api.get("method") or "GET").upper(), "path": str(api.get("path") or "/"),
                "summary": str(api.get("title") or ""), "description": str(api.get("desc") or api.get("markdown") or "")[:2000],
                "tags": [str(t) for t in api.get("tag") or []] or ([cat_name] if cat_name else []),
                "params": params, "body": body, "responses": responses,
            })
    return result


# ---------------------------------------------------------------------------
# HAR (browser recording)
# ---------------------------------------------------------------------------

_STATIC = re.compile(r"\.(?:js|mjs|css|png|jpe?g|gif|svg|ico|woff2?|ttf|eot|map|webp|mp4|webm|html?)(?:$|\?)", re.I)
_ID_SEG = re.compile(r"^(?:\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,}|[A-Za-z0-9_-]{24,})$", re.I)


def template_path(path: str) -> tuple[str, dict[str, str]]:
    """``/orders/123/items`` → (``/orders/{id}/items``, {"id": "123"})."""
    out, values = [], {}
    segs = [s for s in path.split("/") if s]
    for i, seg in enumerate(segs):
        if _ID_SEG.match(seg):
            prev = segs[i - 1] if i else "id"
            base = re.sub(r"[^A-Za-z0-9]", "", prev.rstrip("s")) or "id"
            name = f"{base}Id" if base != "id" else "id"
            while name in values:
                name += "_"
            values[name] = seg
            out.append("{" + name + "}")
        else:
            out.append(seg)
    return "/" + "/".join(out), values


def har_entries_to_result(entries: list[dict[str, Any]], *, kind: str = "har", title: str = "recording") -> ImportResult:
    result = ImportResult(kind=kind, title=title)
    origins: Counter[str] = Counter()
    groups: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
    flow: list[dict[str, Any]] = []
    for e in entries:
        req = e.get("request") or {}
        resp = e.get("response") or {}
        url = str(req.get("url") or "")
        if not url.startswith(("http://", "https://")) or _STATIC.search(urlsplit(url).path):
            continue
        rtype = str(e.get("_resourceType") or "").lower()
        mime = str((resp.get("content") or {}).get("mimeType") or "")
        if rtype and rtype not in ("xhr", "fetch") and "json" not in mime:
            continue
        if not rtype and "json" not in mime and str(req.get("method") or "GET").upper() == "GET":
            continue
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        origins[origin] += 1
        method = str(req.get("method") or "GET").upper()
        tpath, path_values = template_path(parts.path)
        key = (method, tpath)
        req_headers = {h.get("name"): h.get("value") for h in req.get("headers") or [] if isinstance(h, dict)}
        post = req.get("postData") or {}
        body_text = post.get("text")
        body_json = _try_json(body_text) if body_text else None
        resp_json = _try_json((resp.get("content") or {}).get("text"))
        query = {q.get("name"): q.get("value") for q in req.get("queryString") or [] if isinstance(q, dict)} or dict(parse_qsl(parts.query))
        g = groups.get(key)
        if g is None:
            params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}, "description": "", "example": v}
                      for n, v in path_values.items()]
            params += [{"name": k, "in": "query", "required": False, "schema": {"type": "string"}, "description": "", "example": v}
                       for k, v in query.items()]
            body: dict[str, Any] = {}
            if body_json is not None:
                body = {"content_type": "application/json", "schema": infer_schema(body_json), "example": body_json}
            elif body_text:
                ctype = str(post.get("mimeType") or "")
                fields = dict(parse_qsl(body_text)) if "form" in ctype else None
                body = {"content_type": ctype or "text/plain", "schema": infer_schema(fields) if fields else {"type": "string"}, "example": fields or body_text}
            g = {"method": method, "path": tpath, "summary": f"{method} {tpath}", "params": params, "body": body, "responses": {},
                 "tags": ["recorded"], "origin": origin}
            groups[key] = g
        status = resp.get("status")
        if status and str(status) not in g["responses"]:
            g["responses"][str(status)] = {"description": str(resp.get("statusText") or ""), "schema": infer_schema(resp_json) if resp_json is not None else {},
                                           "content_type": mime, "example": None}
        if len(flow) < 40:
            step_req: dict[str, Any] = {"method": method, "url": parts.path}
            if query:
                step_req["params"] = query
            if body_json is not None:
                step_req["json"] = body_json
            elif body_text and "form" in str(post.get("mimeType") or ""):
                step_req["form"] = dict(parse_qsl(body_text))
            hdrs = {k: v for k, v in req_headers.items() if k and k.lower() in ("x-requested-with", "fecshop-lang", "fecshop-currency")}
            if hdrs:
                step_req["headers"] = hdrs
            flow.append({"name": f"{method} {tpath}", "api": f"{method} {tpath}", "request": step_req,
                         "assert": [{"status": int(status)}] if status and int(status) > 0 else []})
    result.defs = list(groups.values())
    if origins:
        result.suggested_url = origins.most_common(1)[0][0]
    if flow:
        result.cases.append({"name": f"{title} · recorded flow", "tags": ["recorded"], "steps": flow})
    if not result.defs:
        result.warnings.append("no XHR / fetch API calls found in the recording")
    return result


def _import_har(doc: dict[str, Any], source_url: str) -> ImportResult:
    entries = (doc.get("log") or {}).get("entries") or []
    return har_entries_to_result(entries, kind="har", title="HAR")


# ---------------------------------------------------------------------------
# cURL
# ---------------------------------------------------------------------------


def split_curl_commands(text: str) -> list[str]:
    text = text.replace("\\\r\n", " ").replace("\\\n", " ").replace("^\r\n", " ").replace("^\n", " ")
    chunks = re.split(r"(?m)^\s*(?=curl\s)", text)
    return [c.strip() for c in chunks if c.strip().startswith("curl")]


def parse_curl(command: str) -> dict[str, Any]:
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        raise ImportError_(f"cannot parse cURL: {exc}") from exc
    method = ""
    url = ""
    headers: dict[str, str] = {}
    data: list[str] = []
    get_mode = False
    user = ""
    i = 1
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if t in ("-X", "--request"):
            method, i = nxt.upper(), i + 2
            continue
        if t in ("-H", "--header"):
            k, _, v = nxt.partition(":")
            headers[k.strip()] = v.strip()
            i += 2
            continue
        if t in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode"):
            data.append(nxt)
            i += 2
            continue
        if t in ("-u", "--user"):
            user, i = nxt, i + 2
            continue
        if t == "--url":
            url, i = nxt, i + 2
            continue
        if t in ("-G", "--get"):
            get_mode, i = True, i + 1
            continue
        if t in ("-b", "--cookie"):
            headers["Cookie"] = nxt
            i += 2
            continue
        if t in ("-A", "--user-agent", "-e", "--referer", "-o", "--output", "-m", "--max-time", "--connect-timeout", "-w"):
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        if not url:
            url = t
        i += 1
    if not url:
        raise ImportError_("cURL command has no URL")
    body = "&".join(data) if data else None
    if get_mode and body:
        url += ("&" if "?" in url else "?") + body
        body = None
    if not method:
        method = "POST" if body else "GET"
    return {"method": method, "url": url, "headers": headers, "body": body, "user": user}


def _import_curl(text: str, source_url: str) -> ImportResult:
    result = ImportResult(kind="curl", title="cURL")
    origins: Counter[str] = Counter()
    for cmd in split_curl_commands(text):
        c = parse_curl(cmd)
        parts = urlsplit(c["url"])
        origins[f"{parts.scheme}://{parts.netloc}"] += 1
        tpath, values = template_path(parts.path)
        query = dict(parse_qsl(parts.query))
        ctype = next((v for k, v in c["headers"].items() if k.lower() == "content-type"), "")
        body_json = _try_json(c["body"]) if c["body"] else None
        params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}, "description": "", "example": v} for n, v in values.items()]
        params += [{"name": k, "in": "query", "required": False, "schema": {"type": "string"}, "description": "", "example": v} for k, v in query.items()]
        body: dict[str, Any] = {}
        step_req: dict[str, Any] = {"method": c["method"], "url": parts.path}
        if query:
            step_req["params"] = query
        hdrs = {k: v for k, v in c["headers"].items() if k.lower() not in ("content-type", "content-length", "user-agent", "accept-encoding")}
        if hdrs:
            step_req["headers"] = hdrs
        if body_json is not None:
            body = {"content_type": "application/json", "schema": infer_schema(body_json), "example": body_json}
            step_req["json"] = body_json
        elif c["body"]:
            if "json" not in ctype and "=" in c["body"]:
                fields = dict(parse_qsl(c["body"]))
                body = {"content_type": "application/x-www-form-urlencoded", "schema": infer_schema(fields), "example": fields}
                step_req["form"] = fields
            else:
                body = {"content_type": ctype or "text/plain", "schema": {"type": "string"}, "example": c["body"]}
                step_req["body"] = c["body"]
        result.defs.append({"method": c["method"], "path": tpath, "summary": f"{c['method']} {tpath}", "params": params, "body": body,
                            "responses": {}, "tags": ["curl"]})
        result.cases.append({"name": f"{c['method']} {parts.path}", "tags": ["curl"],
                             "steps": [{"name": f"{c['method']} {tpath}", "api": f"{c['method']} {tpath}", "request": step_req,
                                        "assert": [{"status": "2xx"}]}]})
    if origins:
        result.suggested_url = origins.most_common(1)[0][0]
    if not result.defs:
        raise ImportError_("no cURL commands found")
    return result


__all__ = [
    "ImportError_",
    "ImportResult",
    "detect_kind",
    "fingerprint",
    "har_entries_to_result",
    "import_document",
    "infer_schema",
    "load_document",
    "normalize_path",
    "parse_curl",
    "template_path",
]
