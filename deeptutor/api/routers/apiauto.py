"""API automation (接口自动化) — REST API under ``/api/apiauto`` (authenticated).

Assets (import / services / defs / versions / change events / dependency
graph), environment config + auth profiles, cases (versions, datasets,
debug, AI edit), executions (shared webauto execution engine), intelligent
generation jobs, failure analysis, governance (overview, coverage, flaky,
approvals, audit, defects, settings).

``ci_router`` (``/api/apiauto-ci``, CI-token auth) offers an OpenAPI
breaking-change check for pull requests.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from deeptutor.services.webauto import get_webauto_store

router = APIRouter()
ci_router = APIRouter()

_MAX_DOC = 15 * 1024 * 1024


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _store() -> Any:
    return get_webauto_store()


def _root() -> Path:
    from deeptutor.api.routers.webauto_ops import _root as wa_root

    return wa_root()


def _user() -> Any:
    from deeptutor.multi_user.context import get_current_user

    return get_current_user()


def _require_admin() -> None:
    if not _user().is_admin:
        raise HTTPException(status_code=403, detail="admin only")


def _engine() -> Any:
    from deeptutor.services.webauto.executor import get_execution_engine

    return get_execution_engine()


def _case_or_404(case_id: int) -> dict[str, Any]:
    case = _store().api_get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="case not found")
    return case


def _env_or_404(env_id: int) -> dict[str, Any]:
    env = _store().get_env(env_id)
    if not env:
        raise HTTPException(status_code=404, detail="environment not found")
    return env


def _dsl_or_422(content: str) -> dict[str, Any]:
    from deeptutor.services.apiauto.dsl import DslError, parse_case

    try:
        return parse_case(content)
    except DslError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "issues": exc.issues}) from exc


async def _fetch_doc(url: str) -> str:
    """Download an API document (public hosts only — SSRF guard)."""
    import httpx

    from deeptutor.services.apiauto.security import EgressDenied, EgressPolicy, host_of

    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="url must start with http:// or https://")
    policy = EgressPolicy(allowed_hosts={host_of(url)}, allow_entries=[], allow_private=False)
    try:
        await asyncio.to_thread(policy.check, url)
    except EgressDenied as exc:
        raise HTTPException(status_code=422, detail=f"blocked: {exc}") from exc
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            resp = await client.get(url, headers={"Accept": "application/json, application/yaml, */*"})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"download failed: {exc}") from exc
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"download failed: HTTP {resp.status_code}")
    if len(resp.content) > _MAX_DOC:
        raise HTTPException(status_code=413, detail="document too large")
    return resp.text


# ---------------------------------------------------------------------------
# Assets
# ---------------------------------------------------------------------------


class ImportRequest(BaseModel):
    text: str = ""
    url: str = ""
    kind: str = "auto"
    app_id: int | None = None
    service_id: int | None = None
    service_name: str = ""
    filename: str = ""
    create_cases: bool = False
    mark_missing_removed: bool | None = None


@router.post("/import")
async def import_doc(payload: ImportRequest):
    from deeptutor.services.apiauto.assets import apply_import
    from deeptutor.services.apiauto.importers import import_document

    text = payload.text
    if not text and payload.url:
        text = await _fetch_doc(payload.url.strip())
    if not text.strip():
        raise HTTPException(status_code=422, detail="provide text or url")
    if len(text) > _MAX_DOC:
        raise HTTPException(status_code=413, detail="document too large")
    try:
        result = import_document(text, kind=payload.kind or "auto", source_url=payload.url or "")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not result.defs:
        raise HTTPException(status_code=422, detail={"message": "no interfaces found", "warnings": result.warnings[:10]})
    try:
        out = apply_import(_store(), result, app_id=payload.app_id, service_id=payload.service_id,
                           service_name=payload.service_name, created_by=_user().username,
                           filename=payload.filename or payload.url, create_cases=payload.create_cases,
                           mark_missing_removed=payload.mark_missing_removed)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _store().api_audit(_user().username, "assets.import", f"service:{out['service']['id']}",
                       {"kind": result.kind, "stats": out["stats"]})
    return out


class RecordImportRequest(BaseModel):
    run_id: str
    item_id: int
    app_id: int | None = None
    service_name: str = ""
    create_cases: bool = True


@router.post("/import/recording")
async def import_recording(payload: RecordImportRequest):
    """Turn the XHR/fetch traffic of a web-automation trace into assets + a flow draft."""
    from deeptutor.services.apiauto.assets import apply_import
    from deeptutor.services.apiauto.recording import import_from_trace
    from deeptutor.services.webauto.executor import resolve_artifact

    store = _store()
    run = store.get_exec_run(payload.run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    item = next((i for i in run.get("items") or [] if i["id"] == payload.item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="item not found")
    trace = next((a for a in item.get("artifacts") or [] if str(a.get("name", "")).endswith(".zip")), None)
    path = resolve_artifact(_root(), payload.run_id, payload.item_id, trace["name"]) if trace else None
    if path is None:
        raise HTTPException(status_code=404, detail="no trace recorded for this execution (traces are kept on failure)")
    result = await asyncio.to_thread(import_from_trace, path, title=payload.service_name or item.get("script_title") or "recording")
    if not result.defs:
        raise HTTPException(status_code=422, detail="no XHR/fetch traffic found in the trace")
    return apply_import(store, result, app_id=payload.app_id, service_name=payload.service_name or result.title,
                        created_by=_user().username, filename=f"trace:{payload.run_id}/{payload.item_id}",
                        create_cases=payload.create_cases, mark_missing_removed=False)


class ServiceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    app_id: int | None = None
    base_path: str = ""
    description: str = ""


class ServicePatch(BaseModel):
    name: str | None = None
    app_id: int | None = None
    base_path: str | None = None
    description: str | None = None
    owner: str | None = None
    # business success envelope; {"enabled": false} disables (and stops auto-detection)
    envelope: dict[str, Any] | None = None
    # business-rule knowledge base (P2-C): one rule per line, optional ids ("R3: …")
    business_rules: str | None = Field(default=None, max_length=20000)


class EnvelopeDetectRequest(BaseModel):
    env_id: int | None = None
    save: bool = False


@router.get("/services")
async def list_services(app_id: int | None = None):
    return {"services": _store().api_list_services(app_id)}


@router.post("/services", status_code=201)
async def create_service(payload: ServiceRequest):
    store = _store()
    if store.api_find_service(payload.app_id, payload.name):
        raise HTTPException(status_code=409, detail="service already exists")
    sid = store.api_create_service(app_id=payload.app_id, name=payload.name, base_path=payload.base_path,
                                   description=payload.description)
    return store.api_get_service(sid)


@router.patch("/services/{service_id}")
async def update_service(service_id: int, payload: ServicePatch):
    store = _store()
    if not store.api_get_service(service_id):
        raise HTTPException(status_code=404, detail="service not found")
    fields = payload.model_dump(exclude_unset=True)
    env = fields.pop("envelope", None)
    if "envelope" in payload.model_fields_set:
        from deeptutor.services.apiauto.envelope import normalize

        meta = dict(store.api_get_service(service_id).get("meta") or {})
        if env is None or not env.get("enabled", True):
            meta["envelope"] = {"enabled": False}
        else:
            clean = normalize({**env, "source": "manual"})
            if clean is None:
                raise HTTPException(status_code=422, detail="envelope needs code_path ($.…) and at least one success value")
            meta["envelope"] = clean
        fields["meta"] = meta
        store.api_audit(_user().username, "service.envelope", f"service:{service_id}", meta["envelope"])
    rules_text = fields.pop("business_rules", None)
    if "business_rules" in payload.model_fields_set:
        from deeptutor.services.apiauto.expectations import parse_rules

        meta = dict(fields.get("meta") or store.api_get_service(service_id).get("meta") or {})
        meta["business_rules"] = (rules_text or "").strip()
        fields["meta"] = meta
        store.api_audit(_user().username, "service.business_rules", f"service:{service_id}",
                        {"rules": len(parse_rules(meta["business_rules"]))})
    store.api_update_service(service_id, fields)
    return store.api_get_service(service_id)


@router.get("/services/{service_id}/rules")
async def service_rules(service_id: int):
    """Parsed business-rule knowledge base of a service (ids as cited by ``ref``)."""
    from deeptutor.services.apiauto.expectations import parse_rules

    row = _store().api_get_service(service_id)
    if not row:
        raise HTTPException(status_code=404, detail="service not found")
    text = str((row.get("meta") or {}).get("business_rules") or "")
    return {"text": text, "rules": parse_rules(text)}


@router.post("/services/{service_id}/envelope/detect")
async def detect_envelope(service_id: int, payload: EnvelopeDetectRequest):
    """Suggest the business envelope from recent responses (+ safe GET probes when an env is given)."""
    from deeptutor.services.apiauto import envelope as envelope_mod
    from deeptutor.services.apiauto.generate import GenJob

    store = _store()
    row = store.api_get_service(service_id)
    if not row:
        raise HTTPException(status_code=404, detail="service not found")
    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    defs = store.api_list_defs(service_id=service_id)
    by_id = {d["id"]: f"{d['method']} {d['path']}" for d in defs}
    pairs = [(by_id.get(i, str(i)), st, b) for i, st, b in store.api_response_samples(list(by_id))]
    probed = 0
    if payload.env_id is not None and len({k for k, _s, b in pairs if isinstance(b, dict)}) < 2:
        job = GenJob(store, _root(), "detect", {"env_id": payload.env_id}, actor=_user().username)
        extra = await job._probe(defs, row["name"])
        probed = len(extra)
        pairs += extra
    found = envelope_mod.detect(pairs)
    if found and payload.save:
        meta = {**(row.get("meta") or {}), "envelope": found}
        store.api_update_service(service_id, {"meta": meta})
        store.api_audit(_user().username, "service.envelope_detect", f"service:{service_id}", found)
    return {"envelope": found, "samples": len(pairs), "probed": probed,
            "description": envelope_mod.describe(envelope_mod.normalize(found)) if found else ""}


@router.delete("/services/{service_id}")
async def delete_service(service_id: int):
    if not _store().api_delete_service(service_id):
        raise HTTPException(status_code=404, detail="service not found")
    _store().api_audit(_user().username, "service.delete", f"service:{service_id}")
    return {"deleted": True}


@router.get("/defs")
async def list_defs(service_id: int | None = None, app_id: int | None = None, q: str = "", tag: str = "",
                    include_removed: bool = False):
    store = _store()
    defs = store.api_list_defs(service_id=service_id, app_id=app_id, q=q, tag=tag, include_removed=include_removed)
    counts: dict[int, int] = {}
    cases, _ = store.api_list_cases(limit=5000)
    for c in cases:
        for d in c["api_def_ids"]:
            counts[d] = counts.get(d, 0) + 1
    for d in defs:
        d["case_count"] = counts.get(d["id"], 0)
    return {"defs": defs}


class DefRequest(BaseModel):
    service_id: int
    method: str
    path: str
    summary: str = ""
    description: str = ""
    params: list[dict[str, Any]] = Field(default_factory=list)
    body: dict[str, Any] = Field(default_factory=dict)
    responses: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    security: list[str] = Field(default_factory=list)


@router.post("/defs", status_code=201)
async def create_def(payload: DefRequest):
    from deeptutor.services.apiauto.importers import fingerprint, normalize_path

    store = _store()
    if not store.api_get_service(payload.service_id):
        raise HTTPException(status_code=404, detail="service not found")
    data = payload.model_dump()
    data["method"] = payload.method.upper()
    data["path"] = normalize_path(payload.path)
    data["source"] = "manual"
    data["fingerprint"] = fingerprint(data)
    def_id, _ = store.api_upsert_def(payload.service_id, data)
    return store.api_get_def(def_id)


@router.get("/defs/{def_id}")
async def get_def(def_id: int):
    store = _store()
    d = store.api_get_def(def_id)
    if not d:
        raise HTTPException(status_code=404, detail="interface not found")
    d["service"] = store.api_get_service(d["service_id"])
    cases, _ = store.api_list_cases(def_id=def_id, limit=2000)  # "全部执行" runs exactly this list
    d["cases"] = [{k: c[k] for k in ("id", "app_id", "title", "status", "last_status", "source")} for c in cases]
    return d


@router.get("/defs/{def_id}/versions")
async def def_versions(def_id: int):
    return {"versions": _store().api_list_def_versions(def_id)}


@router.delete("/defs/{def_id}")
async def delete_def(def_id: int):
    if not _store().api_delete_def(def_id):
        raise HTTPException(status_code=404, detail="interface not found")
    return {"deleted": True}


@router.get("/changes")
async def list_changes(app_id: int | None = None, service_id: int | None = None, limit: int = Query(default=50, le=200)):
    return {"changes": _store().api_list_import_jobs(app_id=app_id, service_id=service_id, limit=limit)}


@router.get("/changes/{job_id}")
async def get_change(job_id: int):
    job = _store().api_get_import_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="change event not found")
    return job


@router.post("/changes/{job_id}/impact")
async def change_impact(job_id: int):
    from deeptutor.services.apiauto.assets import affected_cases

    job = _store().api_get_import_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="change event not found")
    ch = job.get("changes") or {}
    ids = [c["id"] for c in ch.get("changed") or [] if c.get("level") == "breaking"] + [c["id"] for c in ch.get("removed") or []]
    all_changed = [c["id"] for c in ch.get("changed") or []]
    return {"breaking_def_ids": ids, "affected_cases": affected_cases(_store(), ids),
            "touched_cases": affected_cases(_store(), all_changed)}


@router.get("/graph")
async def dependency_graph(service_id: int | None = None, app_id: int | None = None):
    from deeptutor.services.apiauto.rules import dependency_graph as graph

    return graph(_store().api_list_defs(service_id=service_id, app_id=app_id))


# ---------------------------------------------------------------------------
# Environment config + auth profiles
# ---------------------------------------------------------------------------


class EnvConfigRequest(BaseModel):
    services: dict[str, str] | None = None
    variables: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    protection: str | None = None
    egress_allow: list[str] | None = None
    allow_private: bool | None = None
    qps_limit: float | None = Field(default=None, ge=0.2, le=200)
    timeout_s: float | None = Field(default=None, ge=1, le=300)
    verify_tls: bool | None = None


@router.get("/envs/{env_id}/config")
async def get_env_config(env_id: int):
    env = _env_or_404(env_id)
    cfg = _store().api_get_env_config(env_id)
    cfg["env"] = {"id": env["id"], "name": env["name"], "base_url": env["base_url"], "app_id": env["app_id"]}
    return cfg


@router.put("/envs/{env_id}/config")
async def put_env_config(env_id: int, payload: EnvConfigRequest):
    from deeptutor.services.apiauto.store import PROTECTION_LEVELS

    _env_or_404(env_id)
    fields = payload.model_dump(exclude_unset=True)
    if "protection" in fields and fields["protection"] not in PROTECTION_LEVELS:
        raise HTTPException(status_code=422, detail=f"protection must be one of {PROTECTION_LEVELS}")
    if ("allow_private" in fields or "protection" in fields) and not _user().is_admin:
        current = _store().api_get_env_config(env_id)
        if fields.get("allow_private") and not current.get("allow_private"):
            raise HTTPException(status_code=403, detail="only admins can allow private network targets")
        if current.get("protection") == "production" and fields.get("protection", "production") != "production":
            raise HTTPException(status_code=403, detail="only admins can lower the production protection level")
    for url in (fields.get("services") or {}).values():
        if not str(url).startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail=f"service url must start with http(s)://: {url}")
    cfg = _store().api_put_env_config(env_id, fields)
    _store().api_audit(_user().username, "env.config", f"env:{env_id}", {k: v for k, v in fields.items() if k != "headers"})
    return cfg


class AuthProfileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: str = "none"
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    ttl_s: int = Field(default=1800, ge=30, le=604800)
    is_default: bool = False


class AuthProfilePatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    config: dict[str, Any] | None = None
    secrets: dict[str, str] | None = None  # None = unchanged; keys with "" are removed
    ttl_s: int | None = Field(default=None, ge=30, le=604800)
    is_default: bool | None = None


def _encrypt_secrets(secrets: dict[str, str]) -> str:
    from deeptutor.services.webauto import vault

    clean = {k: v for k, v in (secrets or {}).items() if v not in (None, "")}
    return vault.encrypt(_root(), json.dumps(clean, ensure_ascii=False)) if clean else ""


def _decrypt_secrets(enc: str) -> dict[str, str]:
    from deeptutor.services.webauto import vault

    if not enc:
        return {}
    raw = vault.decrypt(_root(), enc)
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"value": raw}
    except json.JSONDecodeError:
        return {"value": raw}


@router.get("/envs/{env_id}/auth-profiles")
async def list_auth_profiles(env_id: int):
    _env_or_404(env_id)
    profiles = _store().api_list_auth_profiles(env_id, with_secret=True)
    for p in profiles:
        p["secret_keys"] = sorted(_decrypt_secrets(p.pop("secret_enc", "")).keys())
    return {"profiles": profiles}


@router.post("/envs/{env_id}/auth-profiles", status_code=201)
async def create_auth_profile(env_id: int, payload: AuthProfileRequest):
    from deeptutor.services.apiauto.store import AUTH_KINDS

    _env_or_404(env_id)
    if payload.kind not in AUTH_KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of {AUTH_KINDS}")
    store = _store()
    if any(p["name"] == payload.name for p in store.api_list_auth_profiles(env_id)):
        raise HTTPException(status_code=409, detail="profile name already used in this environment")
    pid = store.api_create_auth_profile(env_id=env_id, name=payload.name, kind=payload.kind, config=payload.config,
                                        secret_enc=_encrypt_secrets(payload.secrets), ttl_s=payload.ttl_s,
                                        is_default=payload.is_default)
    store.api_audit(_user().username, "auth.create", f"auth:{pid}", {"env_id": env_id, "kind": payload.kind})
    return store.api_get_auth_profile(pid)


@router.patch("/auth-profiles/{profile_id}")
async def update_auth_profile(profile_id: int, payload: AuthProfilePatch):
    from deeptutor.services.apiauto.engine import clear_token_cache

    store = _store()
    current = store.api_get_auth_profile(profile_id, with_secret=True)
    if not current:
        raise HTTPException(status_code=404, detail="profile not found")
    fields = payload.model_dump(exclude_unset=True)
    if payload.secrets is not None:
        merged = {**_decrypt_secrets(current.get("secret_enc") or ""), **payload.secrets}
        fields["secret_enc"] = _encrypt_secrets(merged)
    fields.pop("secrets", None)
    store.api_update_auth_profile(profile_id, fields)
    clear_token_cache()
    store.api_audit(_user().username, "auth.update", f"auth:{profile_id}", {"fields": sorted(fields)})
    return store.api_get_auth_profile(profile_id)


@router.delete("/auth-profiles/{profile_id}")
async def delete_auth_profile(profile_id: int):
    if not _store().api_delete_auth_profile(profile_id):
        raise HTTPException(status_code=404, detail="profile not found")
    return {"deleted": True}


@router.post("/auth-profiles/{profile_id}/test")
async def test_auth_profile(profile_id: int):
    from deeptutor.services.apiauto.engine import CaseRunner, load_environment

    store = _store()
    profile = store.api_get_auth_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="profile not found")
    env = load_environment(store, _root(), profile["env_id"])
    async with CaseRunner(store, _root(), env, actor=_user().username) as runner:
        return await runner.test_auth(profile["name"])


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


class CaseRequest(BaseModel):
    title: str = ""
    content: str
    kind: str = "dsl"
    app_id: int | None = None
    service_id: int | None = None
    tags: list[str] = Field(default_factory=list)
    priority: str = "P2"
    status: str = "draft"
    requirement_ref: str = ""
    test_point_ids: list[int] = Field(default_factory=list)


class CasePatch(BaseModel):
    title: str | None = None
    content: str | None = None
    kind: str | None = None
    app_id: int | None = None
    service_id: int | None = None
    tags: list[str] | None = None
    priority: str | None = None
    status: str | None = None
    requirement_ref: str | None = None
    test_point_ids: list[int] | None = None
    change_note: str = ""
    confirm_expectation_change: bool = False
    # publish although the assertion strength is below the publish gate (audited)
    force_publish: bool = False


def _bind(content: str, kind: str, app_id: int | None) -> tuple[dict[str, Any] | None, list[int]]:
    from deeptutor.services.apiauto.assets import bind_case_defs

    if kind == "python":
        return None, []
    case = _dsl_or_422(content)
    return case, bind_case_defs(_store(), case, app_id=app_id)


@router.get("/cases")
async def list_cases(app_id: int | None = None, service_id: int | None = None, status: str = "", source: str = "",
                     tag: str = "", q: str = "", def_id: int | None = None, gen_job_id: str = "",
                     strength: str = Query(default="", description="none|status|business|data|cross, 'weak' (< business) or 'pending' (待确认 expectations)"),
                     limit: int = Query(default=200, ge=1, le=2000), offset: int = Query(default=0, ge=0)):
    from deeptutor.services.apiauto.quality import StrengthIndex, level_index

    store = _store()
    filters = dict(app_id=app_id, service_id=service_id, status=status, source=source, tag=tag, q=q, def_id=def_id,
                   gen_job_id=gen_job_id)
    if strength:
        cases, _ = store.api_list_cases(**filters, limit=5000, offset=0)
    else:
        cases, total = store.api_list_cases(**filters, limit=limit, offset=offset)
    idx = StrengthIndex(store)
    for c in cases:
        c["strength"] = idx.of(c)
    if strength:
        if strength == "weak":
            cases = [c for c in cases if c["strength"]["index"] < level_index("business") and not c["strength"].get("unknown")]
        elif strength == "pending":
            cases = [c for c in cases if c["strength"].get("pending")]
        else:
            cases = [c for c in cases if c["strength"]["level"] == strength]
        total = len(cases)
        cases = cases[offset:offset + limit]
    for c in cases:
        c.pop("content", None)
    return {"cases": cases, "total": total}


def _publish_gate(rows: list[dict[str, Any]], *, force: bool) -> None:
    """P0/P1 cases need enough assertion strength to be published (settings → publish gate)."""
    from deeptutor.services.apiauto.quality import StrengthIndex, level_index
    from deeptutor.services.apiauto.settings import load_api_settings

    settings = load_api_settings()
    need = settings["publish_min_strength"]
    if need == "none" or not rows:
        return
    idx = StrengthIndex(_store())
    weak = []
    for row in rows:
        if row.get("priority") not in settings["publish_gate_priorities"]:
            continue
        st = idx.of(row)
        if not st.get("unknown") and st["index"] < level_index(need):
            weak.append({"id": row.get("id"), "title": row.get("title"), "priority": row.get("priority"), "strength": st["level"]})
    if not weak:
        return
    if not force:
        raise HTTPException(status_code=409, detail={
            "code": "weak_assertions", "required": need, "cases": weak[:50],
            "message": f"{len(weak)} 个 {'/'.join(settings['publish_gate_priorities'])} 用例断言强度低于「{need}」，不能直接发布"})
    _store().api_audit(_user().username, "case.publish_weak", ",".join(str(w["id"]) for w in weak[:50]),
                       {"required": need, "cases": weak[:50]})


@router.post("/cases", status_code=201)
async def create_case(payload: CaseRequest):
    case, def_ids = _bind(payload.content, payload.kind, payload.app_id)
    title = payload.title or (case or {}).get("name") or "untitled"
    fields = payload.model_dump()
    fields.update(title=title, api_def_ids=def_ids, source="manual")
    if case and not payload.tags:
        fields["tags"] = case.get("tags") or []
    # DSL header values apply unless the request set them explicitly
    if case and "priority" not in payload.model_fields_set and case.get("priority"):
        fields["priority"] = str(case["priority"])
    if case and "requirement_ref" not in payload.model_fields_set and case.get("requirement_ref"):
        fields["requirement_ref"] = str(case["requirement_ref"])
    if fields["status"] not in ("draft", "validated", "published"):
        fields["status"] = "draft"
    cid = _store().api_create_case(fields, author=_user().username)
    return _store().api_get_case(cid)


@router.get("/cases/{case_id}")
async def get_case(case_id: int):
    case = _case_or_404(case_id)
    store = _store()
    case["defs"] = [{k: d[k] for k in ("id", "method", "path", "summary", "service_name")}
                    for d in store.api_list_defs(ids=case["api_def_ids"])] if case["api_def_ids"] else []
    case["datasets"] = store.api_list_datasets(case_id)
    case["history"] = store.api_case_items(case_id, limit=10)
    from deeptutor.services.apiauto.quality import StrengthIndex

    case["strength"] = StrengthIndex(store).of(case)
    case["expectations"] = []
    if case.get("kind") == "dsl":
        from deeptutor.services.apiauto.dsl import DslError, parse_case
        from deeptutor.services.apiauto.expectations import list_expectations

        try:
            case["expectations"] = list_expectations(parse_case(case["content"]))
        except DslError:
            pass
    return case


class ExpectationDecision(BaseModel):
    action: str = Field(pattern="^(confirm|reject)$")
    keys: list[str] | None = None  # "step.assert" indexes; None = every pending expectation
    note: str = ""


@router.post("/cases/{case_id}/expectations")
async def decide_expectations(case_id: int, payload: ExpectationDecision):
    """Confirm (→ source ``reviewed``) or reject (remove) 待确认 expectations (P2-C). Audited, new version."""
    from deeptutor.services.apiauto.dsl import DslError, dump_case, parse_case
    from deeptutor.services.apiauto.expectations import resolve

    store = _store()
    row = _case_or_404(case_id)
    if row["kind"] != "dsl":
        raise HTTPException(status_code=422, detail="only DSL cases have expectations")
    try:
        case = parse_case(row["content"])
    except DslError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    me = _user().username
    new_case, changed = resolve(case, payload.keys, payload.action, actor=me)
    if not changed:
        raise HTTPException(status_code=422, detail="no matching pending expectation")
    verb = "确认" if payload.action == "confirm" else "删除"
    store.api_update_case(case_id, {"content": dump_case(new_case)}, author=me,
                          change_note=f"{verb} {len(changed)} 条待确认期望" + (f"：{payload.note}" if payload.note else ""),
                          approved_by=me)
    store.api_audit(me, f"case.expectation_{payload.action}", f"case:{case_id}", {"changed": changed, "note": payload.note})
    return await get_case(case_id)


class StrengthenRequest(BaseModel):
    case_ids: list[int] = Field(min_length=1)
    env_id: int


@router.post("/cases/strengthen", status_code=202)
async def strengthen_cases(payload: StrengthenRequest):
    """AI assertion strengthening (P2-C): add-only, verified in the environment, never saved here."""
    from deeptutor.services.apiauto.strengthen import start_strengthen

    _env_or_404(payload.env_id)
    try:
        job_id = start_strengthen(_store(), _root(), payload.case_ids, env_id=payload.env_id, actor=_user().username)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"job_id": job_id}


@router.get("/strengthen/jobs/{job_id}")
async def get_strengthen_job(job_id: str):
    job = _store().api_get_gen_job(job_id)
    if not job or job["source_kind"] != "strengthen":
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.patch("/cases/{case_id}")
async def update_case(case_id: int, payload: CasePatch):
    from deeptutor.services.apiauto.dsl import DslError, business_expectations, parse_case

    store = _store()
    current = _case_or_404(case_id)
    fields = payload.model_dump(exclude_unset=True)
    note = fields.pop("change_note", "") or ""
    confirm = fields.pop("confirm_expectation_change", False)
    force_publish = fields.pop("force_publish", False)
    me = _user().username
    target_status = fields.get("status", current["status"])
    if target_status == "published" and (current["status"] != "published" or "content" in fields or "priority" in fields):
        _publish_gate([{**current, **{k: v for k, v in fields.items() if k in ("content", "priority", "kind", "service_id")}}],
                      force=force_publish)
    if "content" in fields and fields["content"] != current["content"]:
        kind = fields.get("kind") or current["kind"]
        new_case, def_ids = _bind(fields["content"], kind, fields.get("app_id", current["app_id"]))
        fields["api_def_ids"] = def_ids
        if new_case is not None and current["kind"] == "dsl":
            try:
                old_exp = business_expectations(parse_case(current["content"]))
            except DslError:
                old_exp = None
            new_exp = business_expectations(new_case)
            if old_exp is not None and old_exp != new_exp:
                if current["source"] in ("ai", "rule") and current["status"] in ("validated", "published") and not confirm:
                    raise HTTPException(status_code=409, detail={
                        "message": "business expectations changed — confirm explicitly",
                        "code": "expectation_change", "before": old_exp, "after": new_exp})
                store.api_audit(me, "case.expectation_change", f"case:{case_id}",
                                {"before": old_exp, "after": new_exp, "note": note})
    if fields.get("status") == "published" and current["status"] != "published":
        store.api_audit(me, "case.publish", f"case:{case_id}", {"from": current["status"]})
    store.api_update_case(case_id, fields, author=me, change_note=note or "edited",
                          approved_by=me if confirm else "")
    return await get_case(case_id)


class IdsRequest(BaseModel):
    ids: list[int]


class BulkStatusRequest(BaseModel):
    ids: list[int]
    status: str
    force_publish: bool = False


@router.post("/cases/delete")
async def delete_cases(payload: IdsRequest):
    n = _store().api_delete_cases(payload.ids)
    _store().api_audit(_user().username, "case.delete", ",".join(str(i) for i in payload.ids[:50]), {"count": n})
    return {"deleted": n}


@router.post("/cases/bulk-status")
async def bulk_status(payload: BulkStatusRequest):
    from deeptutor.services.apiauto.store import CASE_STATUSES

    if payload.status not in CASE_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {CASE_STATUSES}")
    store = _store()
    if payload.status == "published":
        rows, _ = store.api_list_cases(ids=payload.ids, limit=5000)
        _publish_gate([r for r in rows if r["status"] != "published"], force=payload.force_publish)
    for cid in payload.ids:
        store.api_update_case(cid, {"status": payload.status})
    store.api_audit(_user().username, f"case.status.{payload.status}", ",".join(str(i) for i in payload.ids[:50]),
                    {"count": len(payload.ids)})
    return {"updated": len(payload.ids)}


@router.get("/cases/{case_id}/versions")
async def case_versions(case_id: int):
    _case_or_404(case_id)
    return {"versions": _store().api_list_case_versions(case_id)}


class RollbackRequest(BaseModel):
    version: int


@router.post("/cases/{case_id}/rollback")
async def rollback_case(case_id: int, payload: RollbackRequest):
    store = _store()
    _case_or_404(case_id)
    old = store.api_get_case_version(case_id, payload.version)
    if not old:
        raise HTTPException(status_code=404, detail="version not found")
    store.api_update_case(case_id, {"content": old["content"]}, author=_user().username,
                          change_note=f"rollback to v{payload.version}")
    store.api_audit(_user().username, "case.rollback", f"case:{case_id}", {"to": payload.version})
    return await get_case(case_id)


class DebugRequest(BaseModel):
    env_id: int | None = None
    content: str | None = None  # unsaved editor content
    kind: str | None = None
    row_index: int | None = None
    dataset_id: int | None = None


async def _debug(case_row: dict[str, Any], payload: DebugRequest) -> dict[str, Any]:
    from deeptutor.services.apiauto.engine import CaseRunner, load_environment

    store = _store()
    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    env = load_environment(store, _root(), payload.env_id, app_id=case_row.get("app_id"))
    rows = None
    if payload.dataset_id:
        ds = store.api_get_dataset(payload.dataset_id)
        rows = ds["rows"] if ds else None
    async with CaseRunner(store, _root(), env, run_id="debug", case_id=case_row.get("id"), actor=_user().username) as runner:
        result = await runner.run_case(case_row, dataset_rows=rows, row_index=payload.row_index)
    result["env"] = {"id": env.env_id, "name": env.env_name, "services": env.services, "protection": env.protection}
    return result


@router.post("/cases/{case_id}/debug")
async def debug_case(case_id: int, payload: DebugRequest):
    case = _case_or_404(case_id)
    if payload.content is not None:
        case = {**case, "content": payload.content, "kind": payload.kind or case["kind"]}
    return await _debug(case, payload)


@router.post("/debug")
async def debug_adhoc(payload: DebugRequest):
    if not payload.content:
        raise HTTPException(status_code=422, detail="content required")
    return await _debug({"id": None, "content": payload.content, "kind": payload.kind or "dsl"}, payload)


class ValidateRequest(BaseModel):
    content: str


@router.post("/validate-dsl")
async def validate_dsl(payload: ValidateRequest):
    from deeptutor.services.apiauto.dsl import DslError, parse_case, step_api_keys

    try:
        case = parse_case(payload.content)
    except DslError as exc:
        return {"ok": False, "issues": exc.issues}
    store = _store()
    unknown = []
    sids = [s["id"] for s in store.api_list_services()]
    for method, path in step_api_keys(case):
        if not store.api_find_def(sids, method, path):
            unknown.append(f"{method} {path}")
    return {"ok": True, "issues": [], "warnings": [f"interface not in assets: {u}" for u in unknown], "case": case}


@router.get("/cases/{case_id}/datasets")
async def list_datasets(case_id: int):
    return {"datasets": _store().api_list_datasets(case_id)}


class DatasetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    rows: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/cases/{case_id}/datasets", status_code=201)
async def create_dataset(case_id: int, payload: DatasetRequest):
    _case_or_404(case_id)
    did = _store().api_save_dataset(case_id, payload.name, payload.rows[:1000])
    return _store().api_get_dataset(did)


@router.put("/datasets/{dataset_id}")
async def update_dataset(dataset_id: int, payload: DatasetRequest):
    ds = _store().api_get_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail="dataset not found")
    _store().api_save_dataset(ds["case_id"], payload.name, payload.rows[:1000], dataset_id=dataset_id)
    return _store().api_get_dataset(dataset_id)


@router.delete("/datasets/{dataset_id}")
async def delete_dataset(dataset_id: int):
    if not _store().api_delete_dataset(dataset_id):
        raise HTTPException(status_code=404, detail="dataset not found")
    return {"deleted": True}


class AiEditRequest(BaseModel):
    instruction: str = Field(min_length=2, max_length=2000)


@router.post("/cases/{case_id}/ai-edit")
async def ai_edit(case_id: int, payload: AiEditRequest):
    from deeptutor.services.apiauto.ai import AiUnavailable, BudgetExceeded
    from deeptutor.services.apiauto.analyze import ai_edit_case

    case = _case_or_404(case_id)
    if case["kind"] != "dsl":
        raise HTTPException(status_code=422, detail="AI editing supports DSL cases only")
    try:
        out = await ai_edit_case(_store(), case, payload.instruction)
        _store().api_record_ai_usage("ai_edit", out.get("tokens") or 0, actor=_user().username, detail={"case_id": case_id})
        return out
    except (AiUnavailable, BudgetExceeded, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/tags")
async def list_tags():
    return {"tags": _store().api_case_tags()}


# ---------------------------------------------------------------------------
# Executions
# ---------------------------------------------------------------------------


class RunRequest(BaseModel):
    case_ids: list[int] = Field(min_length=1)
    env_id: int | None = None
    retries: int = Field(default=0, ge=0, le=3)
    title: str = ""


@router.post("/runs", status_code=202)
async def create_run(payload: RunRequest):
    from deeptutor.services.apiauto.store import api_case_member

    store = _store()
    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    cases, _ = store.api_list_cases(ids=payload.case_ids, limit=5000)
    if not cases:
        raise HTTPException(status_code=404, detail="no cases found")
    members = [api_case_member(c) for c in sorted(cases, key=lambda c: payload.case_ids.index(c["id"]))]
    run_id = _engine().submit(store, _root(), scripts=members, env_id=payload.env_id, credential_id=None, kind="api",
                              title=payload.title or (members[0]["title"] if len(members) == 1 else f"{len(members)} 个接口用例"),
                              trigger="manual", triggered_by=_user().username, retries=payload.retries)
    return {"run_id": run_id}


@router.get("/runs")
async def list_runs(status: str = "", limit: int = Query(default=30, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    runs, total = _store().api_list_runs(status=status, limit=limit, offset=offset)
    return {"runs": runs, "total": total}


@router.get("/runs/{run_id}")
async def get_run(run_id: str):
    store = _store()
    run = store.get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    if run.get("env_id"):
        env = store.get_env(int(run["env_id"]))
        run["env"] = {"id": env["id"], "name": env["name"], "base_url": env["base_url"]} if env else None
    run["active"] = _engine().is_active(run_id)
    run["clusters"] = store.api_list_clusters(run_id)
    run["defects"] = store.api_list_defects(run_id=run_id)
    return run


@router.get("/runs/{run_id}/junit")
async def run_junit(run_id: str):
    from deeptutor.services.apiauto.junit import run_to_junit

    run = _store().get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    return Response(content=run_to_junit(_store(), run), media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="junit-{run_id}.xml"'})


@router.post("/runs/{run_id}/analyze")
async def analyze(run_id: str):
    from deeptutor.services.apiauto.analyze import analyze_run

    if not _store().get_exec_run(run_id, with_items=False):
        raise HTTPException(status_code=404, detail="run not found")
    out = await analyze_run(_store(), run_id)
    _store().api_record_ai_usage("analyze", out.get("tokens") or 0, actor=_user().username, detail={"run_id": run_id})
    return out


class RepairRequest(BaseModel):
    item_ids: list[int] | None = None
    cluster_id: int | None = None
    env_id: int | None = None


@router.get("/runs/{run_id}/repair/gates")
async def repair_gates(run_id: str):
    """Whether each failed API item may be repaired by AI (and why not)."""
    from deeptutor.services.apiauto.dsl import DslError, parse_case
    from deeptutor.services.apiauto.repair import gate

    store = _store()
    run = store.get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    out: dict[int, Any] = {}
    for it in run.get("items") or []:
        if it.get("case_type") != "api_case" or it.get("status") not in ("failed", "error"):
            continue
        row = store.api_get_case(int(it["script_id"]))
        case = None
        if row and row["kind"] == "dsl":
            try:
                case = parse_case(row["content"])
            except DslError:
                case = None
        out[it["id"]] = gate(store.api_list_step_results(it["id"]), case)
    return {"items": out}


@router.post("/runs/{run_id}/repair", status_code=202)
async def repair_run(run_id: str, payload: RepairRequest):
    """AI repair of failed items (cluster-aware, verified in the same environment). Proposals are never saved here."""
    from deeptutor.services.apiauto.repair import start_repair

    store = _store()
    if not store.get_exec_run(run_id, with_items=False):
        raise HTTPException(status_code=404, detail="run not found")
    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    try:
        job_id = start_repair(store, _root(), run_id, actor=_user().username, item_ids=payload.item_ids,
                              cluster_id=payload.cluster_id, env_id=payload.env_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"job_id": job_id}


@router.get("/repair/jobs/{job_id}")
async def get_repair_job(job_id: str):
    job = _store().api_get_gen_job(job_id)
    if not job or job["source_kind"] != "repair":
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/runs/{run_id}/recluster")
async def recluster(run_id: str):
    from deeptutor.services.apiauto.runexec import cluster_failures

    return {"clusters": cluster_failures(_store(), run_id)}


@router.get("/items/{item_id}/steps")
async def item_steps(item_id: int):
    return {"steps": _store().api_list_step_results(item_id)}


@router.get("/items/{item_id}/compare")
async def item_compare(item_id: int):
    from deeptutor.services.apiauto.analyze import compare_last_pass

    store = _store()
    with store._lock:
        row = store._conn.execute("SELECT id, run_id, script_id, script_version FROM web_exec_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="item not found")
    return compare_last_pass(store, dict(row))


class DefectFromItem(BaseModel):
    run_id: str
    item_id: int


@router.post("/defects/from-item", status_code=201)
async def defect_from_item(payload: DefectFromItem):
    store = _store()
    run = store.get_exec_run(payload.run_id)
    item = next((i for i in (run or {}).get("items") or [] if i["id"] == payload.item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="item not found")
    steps = store.api_list_step_results(item["id"])
    bad = next((s for s in steps if s["status"] in ("failed", "error")), None) or {}
    expected = "; ".join(f"{a.get('type')}: {a.get('expected')}" for a in bad.get("assertions") or [] if not a.get("passed"))
    body = "\n".join([
        f"**用例**：#{item['script_id']} {item['script_title']}（执行 {payload.run_id}）",
        f"**请求**：`{bad.get('method', '')} {bad.get('url', '')}`",
        f"**期望**：{expected or '-'}",
        f"**实际**：HTTP {(bad.get('response') or {}).get('status')} — {bad.get('error') or item.get('error') or ''}",
        "**复现（curl）**：", "```bash", bad.get("curl") or "", "```",
    ])
    did = store.api_create_defect({"run_id": payload.run_id, "item_id": item["id"], "case_id": item["script_id"],
                                   "title": f"[接口] {item['script_title']} 失败"[:200], "body_md": body,
                                   "created_by": _user().username})
    return store.api_get_defect(did)


@router.get("/defects")
async def list_defects(run_id: str = ""):
    return {"defects": _store().api_list_defects(run_id=run_id)}


class DefectPatch(BaseModel):
    title: str | None = None
    body_md: str | None = None
    severity: str | None = None
    status: str | None = None


@router.patch("/defects/{defect_id}")
async def update_defect(defect_id: int, payload: DefectPatch):
    store = _store()
    if not store.api_get_defect(defect_id):
        raise HTTPException(status_code=404, detail="defect not found")
    store.api_update_defect(defect_id, **payload.model_dump(exclude_unset=True))
    return store.api_get_defect(defect_id)


class DefectPushRequest(BaseModel):
    target: str = "webhook"


@router.post("/defects/{defect_id}/push")
async def push_defect(defect_id: int, payload: DefectPushRequest):
    """Reserved interface (phase 3: ZenTao / Jira / TAPD webhooks)."""
    store = _store()
    if not store.api_get_defect(defect_id):
        raise HTTPException(status_code=404, detail="defect not found")
    store.api_update_defect(defect_id, push_target=payload.target, push_result="not_implemented")
    return {"ok": False, "reason": "defect push is reserved for phase 3 (webhook to ZenTao / Jira / TAPD)",
            "target": payload.target}


# ---------------------------------------------------------------------------
# Intelligent generation
# ---------------------------------------------------------------------------


class GenerateRequest(BaseModel):
    source_kind: str = "defs"  # defs | service | test_points
    app_id: int | None = None
    service_id: int | None = None
    def_ids: list[int] = Field(default_factory=list)
    point_ids: list[int] = Field(default_factory=list)
    env_id: int | None = None
    strategies: list[str] = Field(default_factory=list)
    per_api: int = Field(default=6, ge=1, le=30)
    use_rules: bool = True
    use_ai: bool = True
    validate_cases: bool = Field(default=True, alias="validate")
    budget_tokens: int | None = Field(default=None, ge=1000, le=5_000_000)
    hint: str = Field(default="", max_length=2000)
    repair_rule_cases: bool = False

    model_config = {"populate_by_name": True}


@router.post("/generate", status_code=202)
async def generate(payload: GenerateRequest):
    from deeptutor.services.apiauto.generate import start_job

    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    if payload.source_kind == "test_points" and not payload.point_ids:
        raise HTTPException(status_code=422, detail="select test points")
    config = payload.model_dump(by_alias=False)
    config["validate"] = config.pop("validate_cases")
    if not config["strategies"]:
        config.pop("strategies")
    job_id = start_job(_store(), _root(), config, actor=_user().username)
    return {"job_id": job_id}


@router.post("/generate/preview")
async def generate_preview(payload: GenerateRequest):
    """Zero-token estimate: rule-case count + rough AI token estimate."""
    from deeptutor.services.apiauto import rules
    from deeptutor.services.apiauto.ai import ai_available
    from deeptutor.services.apiauto.settings import load_api_settings

    store = _store()
    if payload.def_ids:
        defs = store.api_list_defs(ids=payload.def_ids)
    elif payload.service_id:
        defs = store.api_list_defs(service_id=payload.service_id)
    else:
        defs = store.api_list_defs(app_id=payload.app_id) if payload.app_id is not None else store.api_list_defs()
    strategies = payload.strategies or list(rules.DEFAULT_STRATEGIES)
    rule_n = 0
    if payload.use_rules and payload.source_kind != "test_points":
        all_defs = store.api_list_defs()
        rule_n = len(rules.generate_rule_cases(defs, strategies=strategies, per_api=payload.per_api, all_defs=all_defs))
        if "crud_chain" in strategies:
            rule_n += len(rules.crud_chains(defs, all_defs=all_defs))
    batches = (len(defs) + 7) // 8 + 1 if payload.source_kind != "test_points" else (len(payload.point_ids) + 5) // 6
    est = batches * 7000 if payload.use_ai else 0
    settings = load_api_settings()
    return {"defs": len(defs), "rule_cases": rule_n, "ai_batches": batches if payload.use_ai else 0,
            "estimated_tokens": est, "budget_tokens": min(payload.budget_tokens or settings["ai_job_budget_tokens"],
                                                          settings["ai_job_budget_tokens"]),
            "ai_available": ai_available()}


@router.get("/generate/jobs")
async def list_gen_jobs(limit: int = Query(default=30, le=100)):
    return {"jobs": _store().api_list_gen_jobs(limit)}


@router.get("/generate/jobs/{job_id}")
async def get_gen_job(job_id: str):
    job = _store().api_get_gen_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    if job["case_ids"]:
        cases, _ = _store().api_list_cases(ids=job["case_ids"], limit=5000)
        for c in cases:
            c.pop("content", None)
        job["cases"] = sorted(cases, key=lambda c: c["id"])
    return job


@router.post("/generate/jobs/{job_id}/cancel")
async def cancel_gen_job(job_id: str):
    from deeptutor.services.apiauto.generate import cancel_job

    if not cancel_job(job_id):
        raise HTTPException(status_code=409, detail="job is not running")
    return {"cancelling": True}


class ResolveRequest(BaseModel):
    case_id: int
    decision: str  # accept_actual | keep_expectation | discard
    note: str = ""


@router.post("/generate/resolve")
async def resolve_uncertain(payload: ResolveRequest):
    """Human decision for a "待确认" case (§5.4): keep the expectation (→ defect
    suspicion), accept the actual behaviour (expectation rewritten from the
    validation evidence, audited), or discard."""
    from deeptutor.services.apiauto.dsl import dump_case, parse_case

    store = _store()
    case = _case_or_404(payload.case_id)
    meta = dict(case.get("meta") or {})
    gen = dict(meta.get("gen") or {})
    me = _user().username
    if payload.decision == "discard":
        store.api_update_case(case["id"], {"status": "archived"})
    elif payload.decision == "keep_expectation":
        gen["category"] = "defect"
        gen["resolved_by"] = me
        store.api_update_case(case["id"], {"meta": {**meta, "gen": gen}})
    elif payload.decision == "accept_actual":
        items = store.api_case_items(case["id"], limit=1)
        observed = gen.get("observed_status")
        if not observed and items:
            steps = store.api_list_step_results(items[0]["id"])
            bad = next((s for s in steps if s["status"] == "failed"), None)
            observed = (bad or {}).get("response", {}).get("status")
        if not observed:
            raise HTTPException(status_code=409, detail="no observed result to accept — debug-run the case first")
        parsed = parse_case(case["content"])
        for step in parsed.get("steps") or []:
            for a in step.get("assert") or []:
                if "status" in a:
                    a["status"] = int(observed)
        new_content = dump_case(parsed)
        store.api_update_case(case["id"], {"content": new_content, "meta": {**meta, "gen": {**gen, "category": "passed",
                                                                                             "resolved_by": me}}},
                              author=me, change_note=f"expectation confirmed by {me}: status {observed}", approved_by=me)
        store.api_audit(me, "case.expectation_change", f"case:{case['id']}",
                        {"decision": "accept_actual", "status": observed, "note": payload.note})
    else:
        raise HTTPException(status_code=422, detail="decision must be accept_actual / keep_expectation / discard")
    return await get_case(case["id"])


@router.get("/test-point-batches")
async def test_point_batches():
    try:
        from deeptutor.services.testcase.store import get_testcase_store

        return {"batches": get_testcase_store().list_batches(limit=50)}
    except Exception as exc:  # noqa: BLE001
        return {"batches": [], "error": str(exc)}


@router.get("/test-points")
async def test_points(batch_id: str, only_api: bool = True):
    from deeptutor.services.testcase.store import get_testcase_store

    points, total = get_testcase_store().list_points(batch_id=batch_id, limit=1000)
    if only_api:
        points = [p for p in points if str((p.get("automation_candidate") or {}).get("target") or "").lower() == "api"]
    cases, _ = _store().api_list_cases(limit=5000)
    linked: dict[int, list[int]] = {}
    for c in cases:
        for pid in c["test_point_ids"]:
            linked.setdefault(int(pid), []).append(c["id"])
    return {"points": [{**{k: p.get(k) for k in ("id", "title", "intent", "module", "test_category", "priority_suggested",
                                                 "automation_candidate", "review_status", "point_key", "batch_id")},
                        "case_ids": linked.get(p["id"], [])} for p in points], "total": total}


# ---------------------------------------------------------------------------
# Governance
# ---------------------------------------------------------------------------


@router.get("/overview")
async def overview(days: int = Query(default=14, ge=1, le=90)):
    from deeptutor.services.apiauto.quality import LEVELS, StrengthIndex, level_index
    from deeptutor.services.apiauto.settings import load_api_settings

    store = _store()
    out = store.api_overview(days=days)
    cases, _ = store.api_list_cases(limit=5000)
    idx = StrengthIndex(store)
    gate = load_api_settings()["publish_gate_priorities"]
    dist = {name: 0 for name in LEVELS}
    weak_core = 0
    pending_cases = 0
    for c in cases:
        if c["status"] == "archived":
            continue
        st = idx.of(c)
        if st.get("unknown"):
            continue
        dist[st["level"]] += 1
        pending_cases += 1 if st.get("pending") else 0
        if c.get("priority") in gate and st["index"] < level_index("business"):
            weak_core += 1
    out["strength"] = {"levels": dist, "weak_core": weak_core, "gate_priorities": gate, "pending_cases": pending_cases}
    return out


@router.get("/coverage")
async def coverage(app_id: int | None = None):
    store = _store()
    defs = store.api_list_defs(app_id=app_id)
    cases, _ = store.api_list_cases(app_id=app_id, limit=5000)
    by_def: dict[int, list[dict[str, Any]]] = {}
    for c in cases:
        for d in c["api_def_ids"]:
            by_def.setdefault(d, []).append(c)
    rows = []
    for d in defs:
        cs = by_def.get(d["id"], [])
        documented = sorted(str(k) for k in (d.get("responses") or {}))
        rows.append({"id": d["id"], "method": d["method"], "path": d["path"], "summary": d["summary"],
                     "service_name": d.get("service_name"), "cases": len(cs),
                     "published": sum(1 for c in cs if c["status"] == "published"),
                     "validated": sum(1 for c in cs if c["status"] == "validated"),
                     "last_status": next((c["last_status"] for c in cs if c["last_status"]), ""),
                     "documented_statuses": documented})
    covered = sum(1 for r in rows if r["published"] or r["validated"])
    return {"total": len(rows), "covered": covered, "ratio": round(covered / len(rows), 3) if rows else None, "defs": rows}


@router.get("/flaky")
async def flaky():
    from deeptutor.services.apiauto.runexec import flaky_stats
    from deeptutor.services.apiauto.settings import load_api_settings

    store = _store()
    window = int(load_api_settings()["flaky_window"])
    cases, _ = store.api_list_cases(limit=5000)
    out = []
    for c in cases:
        if not c["last_status"]:
            continue
        stats = flaky_stats(store, c["id"], window)
        if stats["runs"] >= 3 and (stats["flaky"] >= 1 or stats["flips"] >= 2):
            out.append({"id": c["id"], "title": c["title"], "status": c["status"], **stats})
    return {"cases": sorted(out, key=lambda x: (-(x["flaky"] + x["flips"]), x["id"])), "window": window}


class ApprovalRequest(BaseModel):
    env_id: int
    reason: str = Field(min_length=2, max_length=500)
    hours: float = Field(default=2, gt=0, le=72)
    case_ids: list[int] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)
    all: bool = False


class ApprovalDecision(BaseModel):
    approve: bool


@router.get("/approvals")
async def list_approvals(env_id: int | None = None):
    return {"approvals": _store().api_list_approvals(env_id)}


@router.post("/approvals", status_code=201)
async def request_approval(payload: ApprovalRequest):
    _env_or_404(payload.env_id)
    aid = _store().api_create_approval(env_id=payload.env_id, requester=_user().username,
                                       scope={"case_ids": payload.case_ids, "methods": [m.upper() for m in payload.methods],
                                              "all": payload.all}, reason=payload.reason, hours=payload.hours)
    _store().api_audit(_user().username, "approval.request", f"approval:{aid}", payload.model_dump())
    return {"id": aid}


@router.post("/approvals/{approval_id}/decide")
async def decide_approval(approval_id: int, payload: ApprovalDecision):
    _require_admin()
    _store().api_decide_approval(approval_id, approver=_user().username, approve=payload.approve)
    _store().api_audit(_user().username, "approval.approve" if payload.approve else "approval.reject", f"approval:{approval_id}")
    return {"ok": True}


@router.get("/audit")
async def audit(limit: int = Query(default=200, le=1000)):
    return {"entries": _store().api_list_audit(limit)}


class ApiSettingsPatch(BaseModel):
    egress_allow: list[str] | None = None
    ai_job_budget_tokens: int | None = None
    ai_daily_budget_tokens: int | None = None
    repair_rounds: int | None = None
    flaky_window: int | None = None
    auto_quarantine: bool | None = None
    network_retries: int | None = None
    max_body_bytes: int | None = None
    latency_drift_ratio: float | None = None
    api_parallel: int | None = None
    publish_min_strength: str | None = None
    publish_gate_priorities: list[str] | None = None


@router.get("/settings")
async def get_api_settings():
    from deeptutor.services.apiauto.ai import ai_available
    from deeptutor.services.apiauto.settings import load_api_settings

    return {**load_api_settings(), "ai_available": ai_available(),
            "daily_tokens_used": _store().api_tokens_since(__import__("time").time() - 86400)}


@router.put("/settings")
async def put_api_settings(payload: ApiSettingsPatch):
    from deeptutor.services.apiauto.settings import save_api_settings

    _require_admin()
    data = save_api_settings(payload.model_dump(exclude_unset=True))
    _store().api_audit(_user().username, "settings.update", "apiauto", payload.model_dump(exclude_unset=True))
    return data


# ---------------------------------------------------------------------------
# CI: OpenAPI breaking-change check
# ---------------------------------------------------------------------------


class OpenApiDiffRequest(BaseModel):
    text: str
    service_id: int | None = None
    service_name: str = ""
    app_id: int | None = None
    fail_on_breaking: bool = True


@ci_router.post("/openapi-diff")
async def ci_openapi_diff(payload: OpenApiDiffRequest, authorization: str | None = Header(default=None)):
    """Compare a proposed API document with the stored assets — nothing is saved.
    Returns 200 with ``ok=false`` when breaking changes exist (pipelines check ``ok``)."""
    from deeptutor.api.routers.webauto_ops import _ci_auth
    from deeptutor.services.apiauto.assets import affected_cases, diff_defs
    from deeptutor.services.apiauto.importers import import_document

    store, _root_path, entry = _ci_auth(authorization)
    try:
        result = import_document(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.service_id:
        service = store.api_get_service(payload.service_id)
    else:
        wanted = (payload.service_name or result.title or "").strip()
        rows = store.api_list_services(payload.app_id) if payload.app_id is not None else store.api_list_services()
        matches = [s for s in rows if s["name"] == wanted]
        if len(matches) > 1:
            raise HTTPException(status_code=409, detail="service name is ambiguous — pass service_id or app_id")
        service = matches[0] if matches else None
    if service is None:
        raise HTTPException(status_code=404, detail="service not found — import the baseline first")
    existing = {(d["method"], d["path"]): d for d in store.api_list_defs(service_id=service["id"])}
    added, changed, removed = [], [], []
    seen = set()
    for d in result.defs:
        key = (d["method"], d["path"])
        seen.add(key)
        old = existing.get(key)
        if old is None:
            added.append(f"{d['method']} {d['path']}")
        elif old.get("fingerprint") != d["fingerprint"]:
            changes, level = diff_defs(old, d)
            if level != "none":
                changed.append({"api": f"{d['method']} {d['path']}", "id": old["id"], "level": level, "changes": changes[:20]})
    for key, d in existing.items():
        if key not in seen:
            removed.append({"api": f"{d['method']} {d['path']}", "id": d["id"]})
    breaking_ids = [c["id"] for c in changed if c["level"] == "breaking"] + [r["id"] for r in removed]
    breaking = len(breaking_ids)
    return {"ok": not (payload.fail_on_breaking and breaking), "service": service["name"], "added": added,
            "changed": changed, "removed": removed, "breaking": breaking,
            "affected_cases": affected_cases(store, breaking_ids), "checked_by": f"token:{entry['name']}"}
