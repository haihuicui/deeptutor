"""Interface assets: apply an import (with version diff + change events) and
impact analysis (design §5.1 / §5.6).

Change levels per interface:

* ``breaking``     — required param / body field added, field removed, type
  changed, enum narrowed, response field removed, 2xx code removed,
  security changed, interface removed;
* ``non_breaking`` — optional additions, enum widened, descriptions.
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.apiauto.dsl import dump_case, normalize_case, step_api_keys
from deeptutor.services.apiauto.importers import ImportResult

_FULL_SPEC_KINDS = {"openapi3", "swagger2", "apifox", "yapi", "postman"}


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


def _type(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return None
    t = schema.get("type")
    if t is None and "properties" in schema:
        return "object"
    return t


def _schema_changes(old: Any, new: Any, where: str, *, direction: str, depth: int = 0) -> list[dict[str, Any]]:
    """direction: ``request`` (new required = breaking) or ``response``
    (removed field = breaking)."""
    out: list[dict[str, Any]] = []
    if depth > 5 or not isinstance(old, dict) or not isinstance(new, dict):
        return out
    ot, nt = _type(old), _type(new)
    if ot and nt and ot != nt:
        out.append({"kind": "type_changed", "level": "breaking", "where": where, "detail": f"{ot} → {nt}"})
        return out
    oe, ne = old.get("enum"), new.get("enum")
    if isinstance(oe, list) and isinstance(ne, list):
        removed = [v for v in oe if v not in ne]
        added = [v for v in ne if v not in oe]
        if removed:
            out.append({"kind": "enum_narrowed", "level": "breaking", "where": where, "detail": f"removed {removed}"})
        if added:
            out.append({"kind": "enum_widened", "level": "non_breaking", "where": where, "detail": f"added {added}"})
    op, np_ = old.get("properties") or {}, new.get("properties") or {}
    oreq, nreq = set(old.get("required") or []), set(new.get("required") or [])
    for name in sorted(set(op) | set(np_)):
        path = f"{where}.{name}"
        if name not in np_:
            out.append({"kind": "field_removed", "level": "breaking", "where": path, "detail": "field removed"})
        elif name not in op:
            level = "breaking" if direction == "request" and name in nreq else "non_breaking"
            out.append({"kind": "field_added", "level": level, "where": path,
                        "detail": "required field added" if level == "breaking" else "field added"})
        else:
            out.extend(_schema_changes(op[name], np_[name], path, direction=direction, depth=depth + 1))
    if direction == "request":
        for name in sorted((nreq - oreq) & set(op)):
            out.append({"kind": "became_required", "level": "breaking", "where": f"{where}.{name}", "detail": "now required"})
    if old.get("items") or new.get("items"):
        out.extend(_schema_changes(old.get("items") or {}, new.get("items") or {}, f"{where}[]", direction=direction, depth=depth + 1))
    return out


def diff_defs(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    changes: list[dict[str, Any]] = []
    op = {(p.get("in"), p.get("name")): p for p in old.get("params") or []}
    np_ = {(p.get("in"), p.get("name")): p for p in new.get("params") or []}
    for key in sorted(set(op) | set(np_), key=lambda k: (str(k[0]), str(k[1]))):
        where = f"{key[0]}:{key[1]}"
        if key not in np_:
            changes.append({"kind": "param_removed", "level": "breaking" if op[key].get("required") else "non_breaking",
                            "where": where, "detail": "parameter removed"})
        elif key not in op:
            req = bool(np_[key].get("required"))
            changes.append({"kind": "param_added", "level": "breaking" if req else "non_breaking", "where": where,
                            "detail": "required parameter added" if req else "optional parameter added"})
        else:
            if np_[key].get("required") and not op[key].get("required"):
                changes.append({"kind": "became_required", "level": "breaking", "where": where, "detail": "now required"})
            changes.extend(_schema_changes(op[key].get("schema") or {}, np_[key].get("schema") or {}, where, direction="request"))
    ob, nb = old.get("body") or {}, new.get("body") or {}
    if (ob.get("content_type") or "") != (nb.get("content_type") or "") and ob and nb:
        changes.append({"kind": "content_type_changed", "level": "breaking", "where": "body",
                        "detail": f"{ob.get('content_type')} → {nb.get('content_type')}"})
    if nb and not ob and nb.get("required"):
        changes.append({"kind": "body_added", "level": "breaking", "where": "body", "detail": "required body added"})
    changes.extend(_schema_changes(ob.get("schema") or {}, nb.get("schema") or {}, "body", direction="request"))
    orsp, nrsp = old.get("responses") or {}, new.get("responses") or {}
    for code in sorted(set(orsp) | set(nrsp)):
        if code not in nrsp:
            changes.append({"kind": "response_removed", "level": "breaking" if str(code).startswith("2") else "non_breaking",
                            "where": f"response:{code}", "detail": "response code removed"})
        elif code not in orsp:
            changes.append({"kind": "response_added", "level": "non_breaking", "where": f"response:{code}", "detail": "response code added"})
        else:
            changes.extend(_schema_changes((orsp[code] or {}).get("schema") or {}, (nrsp[code] or {}).get("schema") or {},
                                           f"response:{code}", direction="response"))
    if sorted(old.get("security") or []) != sorted(new.get("security") or []):
        changes.append({"kind": "security_changed", "level": "breaking", "where": "security",
                        "detail": f"{old.get('security') or []} → {new.get('security') or []}"})
    level = "breaking" if any(c["level"] == "breaking" for c in changes) else ("non_breaking" if changes else "none")
    return changes[:200], level


# ---------------------------------------------------------------------------
# Apply an import
# ---------------------------------------------------------------------------


def apply_import(
    store: Any,
    result: ImportResult,
    *,
    app_id: int | None,
    service_id: int | None = None,
    service_name: str = "",
    created_by: str = "",
    filename: str = "",
    create_cases: bool = False,
    mark_missing_removed: bool | None = None,
) -> dict[str, Any]:
    if service_id:
        service = store.api_get_service(service_id)
        if service is None:
            raise ValueError("service not found")
    else:
        name = (service_name or result.title or "service").strip()[:120]
        service = store.api_find_service(app_id, name)
        if service is None:
            sid = store.api_create_service(app_id=app_id, name=name, base_path=result.base_path,
                                           meta={"suggested_url": result.suggested_url, "security_schemes": result.security_schemes,
                                                 "source_kind": result.kind})
            service = store.api_get_service(sid)
    assert service is not None
    meta = dict(service.get("meta") or {})
    if result.suggested_url and not meta.get("suggested_url"):
        meta["suggested_url"] = result.suggested_url
    if result.security_schemes:
        meta["security_schemes"] = result.security_schemes
    meta["source_kind"] = result.kind
    store.api_update_service(service["id"], {"meta": meta, **({"base_path": result.base_path} if result.base_path and not service.get("base_path") else {})})
    job_id = store.api_create_import_job(app_id=app_id, service_id=service["id"], kind=result.kind, filename=filename, created_by=created_by)
    existing = {(d["method"], d["path"]): d for d in store.api_list_defs(service_id=service["id"], include_removed=True)}
    added, changed, unchanged, restored = [], [], [], []
    seen_keys = set()
    for d in result.defs:
        key = (d["method"], d["path"])
        seen_keys.add(key)
        old = existing.get(key)
        diff: list[dict[str, Any]] = []
        level = "none"
        if old is not None and old.get("fingerprint") != d["fingerprint"]:
            diff, level = diff_defs(old, d)
        def_id, action = store.api_upsert_def(service["id"], d, import_job_id=job_id, diff=diff, change_level=level)
        entry = {"id": def_id, "method": d["method"], "path": d["path"], "summary": d.get("summary") or ""}
        if action == "added":
            added.append(entry)
        elif action == "changed":
            changed.append({**entry, "level": level, "changes": diff[:20]})
        elif action == "restored":
            restored.append(entry)
        else:
            unchanged.append(entry)
    removed = []
    if mark_missing_removed is None:
        mark_missing_removed = result.kind in _FULL_SPEC_KINDS
    if mark_missing_removed:
        gone = [d for key, d in existing.items() if key not in seen_keys and d["status"] != "removed"]
        store.api_mark_removed([d["id"] for d in gone], import_job_id=job_id)
        removed = [{"id": d["id"], "method": d["method"], "path": d["path"], "summary": d.get("summary") or ""} for d in gone]
    impacted_ids = [c["id"] for c in changed if c["level"] == "breaking"] + [r["id"] for r in removed]
    affected = affected_cases(store, impacted_ids)
    created_cases: list[int] = []
    if create_cases and result.cases:
        created_cases = seed_cases(store, result, app_id=app_id, service=service, author=created_by)
    changes = {
        "added": added,
        "changed": changed,
        "removed": removed,
        "restored": restored,
        "breaking": sum(1 for c in changed if c["level"] == "breaking") + len(removed),
        "affected_cases": affected,
    }
    stats = {"total": len(result.defs), "added": len(added), "changed": len(changed), "removed": len(removed),
             "unchanged": len(unchanged), "restored": len(restored), "cases_created": len(created_cases),
             "warnings": result.warnings[:20]}
    store.api_finish_import_job(job_id, service_id=service["id"], stats=stats, changes=changes)
    return {"job_id": job_id, "service": store.api_get_service(service["id"]), "stats": stats, "changes": changes,
            "case_ids": created_cases, "suggested_url": result.suggested_url, "kind": result.kind, "warnings": result.warnings}


def affected_cases(store: Any, def_ids: list[int]) -> list[dict[str, Any]]:
    if not def_ids:
        return []
    wanted = {int(i) for i in def_ids}
    cases, _ = store.api_list_cases(limit=5000)
    return [{"id": c["id"], "title": c["title"], "status": c["status"], "def_ids": sorted(wanted & set(c["api_def_ids"]))}
            for c in cases if wanted & set(c["api_def_ids"])]


def seed_cases(store: Any, result: ImportResult, *, app_id: int | None, service: dict[str, Any], author: str) -> list[int]:
    defs = {(d["method"], d["path"]): d["id"] for d in store.api_list_defs(service_id=service["id"])}
    created = []
    source = "record" if result.kind in ("har", "recording") else "import"
    for raw in result.cases[:300]:
        case = normalize_case({**raw, "service": service["name"]})
        def_ids = [defs[k] for k in step_api_keys(case) if k in defs]
        created.append(store.api_create_case({
            "app_id": app_id, "service_id": service["id"], "title": case["name"], "content": dump_case(case),
            "tags": case.get("tags") or [], "source": source, "api_def_ids": def_ids, "status": "draft",
        }, author=author, change_note=f"imported from {result.kind}"))
    return created


def bind_case_defs(store: Any, case: dict[str, Any], *, app_id: int | None) -> list[int]:
    """Resolve ``api:`` bindings of a parsed case to def ids (for coverage)."""
    keys = step_api_keys(case)
    if not keys:
        return []
    services = store.api_list_services(app_id) if app_id is not None else store.api_list_services()
    ids = []
    for method, path in keys:
        d = store.api_find_def([s["id"] for s in services], method, path)
        if d:
            ids.append(d["id"])
    return sorted(set(ids))


__all__ = ["affected_cases", "apply_import", "bind_case_defs", "diff_defs", "seed_cases"]
