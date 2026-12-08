"""Web automation — enterprise operations API.

Mounted next to :mod:`deeptutor.api.routers.webauto` under ``/api/webauto``
(authenticated). Covers:

* apps / environments / test accounts (E1–E3)
* script metadata, tags and version history (A1 / A2)
* executions: async queue, reports, artefacts, trace timeline (R1–R5)
* suites, schedules, notifications (S1–S4)
* admin settings + sandbox status (G3 / R6)
* CI tokens (S5) — the token-authenticated trigger lives in ``ci_router``
  (mounted under ``/api/webauto-ci`` *without* the session auth dependency).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import secrets
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from deeptutor.services.path_service import get_path_service
from deeptutor.services.webauto import get_webauto_store
from deeptutor.services.webauto import vault

router = APIRouter()
ci_router = APIRouter()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _root() -> Path:
    """Per-user webauto root (resolved from the request's user context)."""
    return get_path_service().get_user_root() / "webauto"


def _user() -> Any:
    from deeptutor.multi_user.context import get_current_user

    return get_current_user()


def _require_admin() -> None:
    if not _user().is_admin:
        raise HTTPException(status_code=403, detail="admin only")


def _check_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="base_url must start with http:// or https://")
    return url


def _app_or_404(app_id: int) -> dict[str, Any]:
    app = get_webauto_store().get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail="app not found")
    return app


def _env_or_404(env_id: int) -> dict[str, Any]:
    env = get_webauto_store().get_env(env_id)
    if not env:
        raise HTTPException(status_code=404, detail="environment not found")
    return env


_LOGIN_MODES = {"none", "form", "storage_state"}


def _clean_login(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    mode = raw.get("mode") if raw.get("mode") in _LOGIN_MODES else "none"
    out: dict[str, Any] = {"mode": mode}
    for key in ("path", "username_selector", "password_selector", "submit_selector", "success_url_contains", "success_selector"):
        value = str(raw.get(key) or "").strip()
        if value:
            out[key] = value[:500]
    return out


# ---------------------------------------------------------------------------
# Apps / environments / credentials
# ---------------------------------------------------------------------------


class AppRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""


class AppPatch(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    description: str | None = None


class EnvRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    base_url: str
    variables: dict[str, str] = Field(default_factory=dict)
    login: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False


class EnvPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    variables: dict[str, str] | None = None
    login: dict[str, Any] | None = None
    is_default: bool | None = None


class CredentialRequest(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    username: str = ""
    password: str = ""
    storage_state: str = ""
    is_default: bool = False


class CredentialPatch(BaseModel):
    label: str | None = None
    username: str | None = None
    password: str | None = None  # None = unchanged, "" = clear
    is_default: bool | None = None


class StorageStateRequest(BaseModel):
    storage_state: str


@router.get("/apps")
async def list_apps():
    return {"apps": get_webauto_store().list_apps()}


@router.post("/apps", status_code=201)
async def create_app(payload: AppRequest):
    app_id = get_webauto_store().create_app(name=payload.name, description=payload.description)
    return _app_or_404(app_id)


@router.patch("/apps/{app_id}")
async def update_app(app_id: int, payload: AppPatch):
    _app_or_404(app_id)
    get_webauto_store().update_app(app_id, name=payload.name, description=payload.description)
    return _app_or_404(app_id)


@router.delete("/apps/{app_id}")
async def delete_app(app_id: int):
    if not get_webauto_store().delete_app(app_id):
        raise HTTPException(status_code=404, detail="app not found")
    return {"deleted": True}


@router.post("/apps/{app_id}/envs", status_code=201)
async def create_env(app_id: int, payload: EnvRequest):
    _app_or_404(app_id)
    env_id = get_webauto_store().create_env(
        app_id=app_id,
        name=payload.name,
        base_url=_check_url(payload.base_url),
        variables=payload.variables,
        login=_clean_login(payload.login),
        is_default=payload.is_default,
    )
    return _env_or_404(env_id)


@router.patch("/envs/{env_id}")
async def update_env(env_id: int, payload: EnvPatch):
    _env_or_404(env_id)
    fields = payload.model_dump(exclude_unset=True)
    if fields.get("base_url") is not None:
        fields["base_url"] = _check_url(fields["base_url"])
    if fields.get("login") is not None:
        fields["login"] = _clean_login(fields["login"])
    get_webauto_store().update_env(env_id, fields)
    return _env_or_404(env_id)


@router.delete("/envs/{env_id}")
async def delete_env(env_id: int):
    if not get_webauto_store().delete_env(env_id):
        raise HTTPException(status_code=404, detail="environment not found")
    return {"deleted": True}


def _validate_state(raw: str) -> str:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail=f"storage_state is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("cookies", []), list):
        raise HTTPException(status_code=422, detail="storage_state must be Playwright storageState JSON ({cookies, origins})")
    return json.dumps(data, ensure_ascii=False)


@router.post("/envs/{env_id}/credentials", status_code=201)
async def create_credential(env_id: int, payload: CredentialRequest):
    _env_or_404(env_id)
    root = _root()
    state = _validate_state(payload.storage_state) if payload.storage_state.strip() else ""
    cred_id = get_webauto_store().create_credential(
        env_id=env_id,
        label=payload.label,
        username=payload.username,
        secret_enc=vault.encrypt(root, payload.password),
        state_enc=vault.encrypt(root, state),
        is_default=payload.is_default,
    )
    return get_webauto_store().get_credential_public(cred_id)


@router.patch("/credentials/{cred_id}")
async def update_credential(cred_id: int, payload: CredentialPatch):
    store = get_webauto_store()
    if not store.get_credential_public(cred_id):
        raise HTTPException(status_code=404, detail="credential not found")
    fields = payload.model_dump(exclude_unset=True)
    if "password" in fields:
        pwd = fields.pop("password")
        if pwd is not None:
            fields["secret_enc"] = vault.encrypt(_root(), pwd)
    store.update_credential(cred_id, fields)
    return store.get_credential_public(cred_id)


@router.delete("/credentials/{cred_id}")
async def delete_credential(cred_id: int):
    if not get_webauto_store().delete_credential(cred_id):
        raise HTTPException(status_code=404, detail="credential not found")
    return {"deleted": True}


@router.put("/credentials/{cred_id}/storage-state")
async def upload_storage_state(cred_id: int, payload: StorageStateRequest):
    store = get_webauto_store()
    if not store.get_credential_public(cred_id):
        raise HTTPException(status_code=404, detail="credential not found")
    store.update_credential(cred_id, {"state_enc": vault.encrypt(_root(), _validate_state(payload.storage_state))})
    return store.get_credential_public(cred_id)


@router.delete("/credentials/{cred_id}/storage-state")
async def clear_storage_state(cred_id: int):
    store = get_webauto_store()
    if not store.get_credential_public(cred_id):
        raise HTTPException(status_code=404, detail="credential not found")
    store.update_credential(cred_id, {"state_enc": ""})
    return store.get_credential_public(cred_id)


@router.post("/credentials/{cred_id}/login-check")
async def login_check(cred_id: int):
    """Log in now (bypassing the cache), store the fresh state, and return a
    screenshot of the landing page (or of the failure)."""
    from deeptutor.services.webauto.executor import LoginError, perform_login

    store = get_webauto_store()
    cred = store.get_credential_secret(cred_id)
    if not cred:
        raise HTTPException(status_code=404, detail="credential not found")
    env = _env_or_404(int(cred["env_id"]))
    mode = (env.get("login") or {}).get("mode") or "none"
    if mode != "form":
        raise HTTPException(status_code=409, detail="login check needs login mode 'form'")
    root = _root()
    started = time.time()
    try:
        state, shot = await perform_login(root, env, cred)
    except LoginError as exc:
        return {"ok": False, "error": str(exc), "screenshot": exc.screenshot_b64, "duration_s": round(time.time() - started, 1)}
    store.update_credential(cred_id, {"state_enc": vault.encrypt(root, state)})
    cookies = len((json.loads(state) or {}).get("cookies") or [])
    return {
        "ok": True,
        "cookies": cookies,
        "screenshot": shot,
        "duration_s": round(time.time() - started, 1),
        "credential": store.get_credential_public(cred_id),
    }


# ---------------------------------------------------------------------------
# Script metadata / tags / versions
# ---------------------------------------------------------------------------


class ScriptMetaRequest(BaseModel):
    app_id: int | None = None
    env_id: int | None = None
    tags: list[str] | None = None


class BulkMetaRequest(BaseModel):
    ids: list[int]
    app_id: int | None = Field(default=None, description="0 = unassign")
    add_tags: list[str] = Field(default_factory=list)
    remove_tags: list[str] = Field(default_factory=list)
    status: str | None = None


class ScriptCreateRequest(BaseModel):
    """Hand-written / imported script (the library is not AI-only)."""

    title: str = Field(min_length=1, max_length=200)
    language: str = Field(default="typescript", pattern="^(typescript|python)$")
    content: str = Field(min_length=1, max_length=200_000)
    module: str = ""
    target_url: str = ""
    notes: str = ""
    app_id: int | None = None
    env_id: int | None = None
    tags: list[str] = Field(default_factory=list)


@router.post("/scripts", status_code=201)
async def create_script(payload: ScriptCreateRequest):
    store = get_webauto_store()
    if payload.app_id:
        _app_or_404(payload.app_id)
    if payload.env_id:
        _env_or_404(payload.env_id)
    user = _user()
    script_id = store.insert_script(
        {
            **payload.model_dump(),
            "status": "draft",
            "version_source": "manual",
            "author": getattr(user, "username", "") or "",
        }
    )
    return store.get_script(script_id)


@router.patch("/scripts/{script_id}/meta")
async def update_script_meta(script_id: int, payload: ScriptMetaRequest):
    store = get_webauto_store()
    if not store.get_script(script_id):
        raise HTTPException(status_code=404, detail="script not found")
    store.set_script_meta(script_id, payload.model_dump(exclude_unset=True))
    return store.get_script(script_id)


@router.post("/scripts/bulk-meta")
async def bulk_script_meta(payload: BulkMetaRequest):
    store = get_webauto_store()
    updated = 0
    for sid in payload.ids:
        script = store.get_script(int(sid))
        if not script:
            continue
        fields: dict[str, Any] = {}
        if payload.app_id is not None:
            fields["app_id"] = payload.app_id or None
        if payload.add_tags or payload.remove_tags:
            tags = (set(script.get("tags") or []) | set(payload.add_tags)) - set(payload.remove_tags)
            fields["tags"] = sorted(tags)
        if fields:
            store.set_script_meta(int(sid), fields)
        if payload.status in ("draft", "validated", "failed", "archived"):
            store.update_script(int(sid), {"status": payload.status})
        updated += 1
    return {"updated": updated}


@router.get("/tags")
async def list_tags():
    return {"tags": get_webauto_store().all_tags()}


@router.get("/scripts/{script_id}/versions")
async def list_versions(script_id: int):
    store = get_webauto_store()
    if not store.get_script(script_id):
        raise HTTPException(status_code=404, detail="script not found")
    return {"versions": store.list_script_versions(script_id)}


@router.post("/scripts/{script_id}/versions/{version}/restore")
async def restore_version(script_id: int, version: int):
    store = get_webauto_store()
    item = store.get_script_version(script_id, version)
    if not item:
        raise HTTPException(status_code=404, detail="version not found")
    store.update_script(
        script_id,
        {"content": item["content"], "version_notes": f"restored from v{version}"},
        version_source="restore",
        author=_user().username,
    )
    return store.get_script(script_id)


@router.get("/scripts-stability")
async def scripts_stability(ids: str = Query(default="")):
    id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()][:200]
    data = get_webauto_store().script_stability(id_list)
    return {"stability": {str(k): v for k, v in data.items()}}


# ---------------------------------------------------------------------------
# Executions
# ---------------------------------------------------------------------------


class ExecRequest(BaseModel):
    script_ids: list[int] = Field(min_length=1, max_length=200)
    env_id: int | None = None
    credential_id: int | None = None
    retries: int = Field(default=0, ge=0, le=3)
    title: str = ""


class RerunRequest(BaseModel):
    failed_only: bool = False


class IdsRequest(BaseModel):
    ids: list[str]


def _engine() -> Any:
    from deeptutor.services.webauto.executor import get_execution_engine

    return get_execution_engine()


def _scripts_for(ids: list[int]) -> list[dict[str, Any]]:
    store = get_webauto_store()
    scripts = [s for s in (store.get_script(int(i)) for i in ids) if s]
    if not scripts:
        raise HTTPException(status_code=404, detail="no scripts found")
    return scripts


def _members_for(store: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-run members of a (possibly mixed) execution: web scripts + API cases."""
    from deeptutor.services.apiauto.store import api_case_member

    members: list[dict[str, Any]] = []
    for item in items:
        if item.get("case_type") == "api_case":
            case = store.api_get_case(int(item["script_id"]))
            if case:
                members.append(api_case_member(case))
        else:
            script = store.get_script(int(item["script_id"]))
            if script:
                members.append({**script, "case_type": "web_script"})
    if not members:
        raise HTTPException(status_code=404, detail="no scripts found")
    return members


@router.post("/exec/runs", status_code=202)
async def create_exec_run(payload: ExecRequest):
    if payload.env_id is not None:
        _env_or_404(payload.env_id)
    run_id = _engine().submit(
        get_webauto_store(),
        _root(),
        scripts=_scripts_for(payload.script_ids),
        env_id=payload.env_id,
        credential_id=payload.credential_id,
        kind="script" if len(payload.script_ids) == 1 else "batch",
        title=payload.title,
        trigger="manual",
        triggered_by=_user().username,
        retries=payload.retries,
    )
    return {"run_id": run_id}


@router.get("/exec/runs")
async def list_exec_runs(
    status: str = "",
    suite_id: int | None = None,
    script_id: int | None = None,
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    store = get_webauto_store()
    runs, total = store.list_exec_runs(
        status=status, suite_id=suite_id, script_id=script_id, limit=limit, offset=offset
    )
    if script_id is not None:
        # Per-script history: surface this script's own verdict inside batch runs.
        for run in runs:
            item = next((i for i in store.list_exec_items(run["id"]) if i["script_id"] == script_id), None)
            run["script_item"] = (
                {k: item[k] for k in ("id", "status", "flaky", "duration_s", "attempts")} if item else None
            )
    return {"runs": runs, "total": total}


@router.get("/exec/runs/{run_id}")
async def get_exec_run(run_id: str):
    run = get_webauto_store().get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    store = get_webauto_store()
    if run.get("env_id"):
        env = store.get_env(int(run["env_id"]))
        run["env"] = {"id": env["id"], "name": env["name"], "base_url": env["base_url"], "app_id": env["app_id"]} if env else None
    if run.get("suite_id"):
        suite = store.get_suite(int(run["suite_id"]))
        run["suite"] = {"id": suite["id"], "name": suite["name"]} if suite else None
    run["active"] = _engine().is_active(run_id)
    return run


@router.post("/exec/runs/{run_id}/cancel")
async def cancel_exec_run(run_id: str):
    if not _engine().cancel(run_id):
        raise HTTPException(status_code=409, detail="run is not active")
    return {"cancelling": True}


@router.post("/exec/runs/{run_id}/rerun", status_code=202)
async def rerun_exec_run(run_id: str, payload: RerunRequest | None = None):
    store = get_webauto_store()
    run = store.get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    items = run.get("items") or []
    if payload and payload.failed_only:
        items = [i for i in items if i["status"] in ("failed", "error", "cancelled")]
    if not items:
        raise HTTPException(status_code=409, detail="nothing to re-run")
    new_id = _engine().submit(
        store,
        _root(),
        scripts=_members_for(store, items),
        env_id=run.get("env_id"),
        credential_id=run.get("credential_id"),
        kind=run.get("kind") or "batch",
        title=(run.get("title") or "") + (" · 重跑失败" if payload and payload.failed_only else " · 重跑"),
        suite_id=run.get("suite_id"),
        trigger="manual",
        triggered_by=_user().username,
        retries=int(run.get("retries") or 0),
    )
    return {"run_id": new_id}


@router.post("/exec/runs/delete")
async def delete_exec_runs(payload: IdsRequest):
    import shutil

    from deeptutor.services.webauto.executor import SAFE_NAME_RE, artifacts_root

    deleted = get_webauto_store().delete_exec_runs(payload.ids)
    base = artifacts_root(_root())
    for rid in payload.ids:
        if SAFE_NAME_RE.match(rid) and not get_webauto_store().get_exec_run(rid, with_items=False):
            shutil.rmtree(base / rid, ignore_errors=True)
    return {"deleted": deleted}


@router.get("/exec/runs/{run_id}/items/{item_id}/artifacts/{name}")
async def get_artifact(run_id: str, item_id: int, name: str, download: bool = False):
    from deeptutor.services.webauto.executor import resolve_artifact

    path = resolve_artifact(_root(), run_id, item_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    media = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webm": "video/webm",
        ".zip": "application/zip",
        ".md": "text/markdown; charset=utf-8",
    }.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media, filename=name if download else None)


@router.get("/exec/runs/{run_id}/items/{item_id}/trace/{name}")
async def get_trace(run_id: str, item_id: int, name: str):
    from deeptutor.services.webauto.executor import resolve_artifact
    from deeptutor.services.webauto.trace import read_trace

    path = resolve_artifact(_root(), run_id, item_id, name)
    if path is None or path.suffix != ".zip":
        raise HTTPException(status_code=404, detail="trace not found")
    try:
        return read_trace(path)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"unreadable trace: {exc}") from exc


@router.get("/exec/runs/{run_id}/items/{item_id}/trace/{name}/res/{sha1}")
async def get_trace_resource(run_id: str, item_id: int, name: str, sha1: str):
    from deeptutor.services.webauto.executor import resolve_artifact
    from deeptutor.services.webauto.trace import read_resource

    path = resolve_artifact(_root(), run_id, item_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail="trace not found")
    found = read_resource(path, sha1)
    if not found:
        raise HTTPException(status_code=404, detail="resource not found")
    data, media = found
    return Response(content=data, media_type=media, headers={"Cache-Control": "private, max-age=86400"})


@router.get("/exec/overview")
async def exec_overview(days: int = Query(default=14, ge=1, le=90)):
    store = get_webauto_store()
    overview = store.exec_overview(days=days)
    runs, total = store.list_exec_runs(limit=8)
    overview["recent_runs"] = runs
    overview["total_runs"] = total
    overview["apps"] = len(store.list_apps())
    overview["suites"] = len(store.list_suites())
    overview["queue"] = _engine().queue_snapshot()
    return overview


# ---------------------------------------------------------------------------
# Suites
# ---------------------------------------------------------------------------


class SuiteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    app_id: int | None = None
    env_id: int | None = None
    credential_id: int | None = None
    script_ids: list[int] = Field(default_factory=list)
    tag_filter: list[str] = Field(default_factory=list)
    api_case_ids: list[int] = Field(default_factory=list)
    api_tag_filter: list[str] = Field(default_factory=list)
    retries: int = Field(default=0, ge=0, le=3)
    schedule_cron: str = ""
    schedule_enabled: bool = False
    notify: dict[str, Any] = Field(default_factory=dict)


class SuitePatch(BaseModel):
    name: str | None = None
    description: str | None = None
    app_id: int | None = None
    env_id: int | None = None
    credential_id: int | None = None
    script_ids: list[int] | None = None
    tag_filter: list[str] | None = None
    api_case_ids: list[int] | None = None
    api_tag_filter: list[str] | None = None
    retries: int | None = Field(default=None, ge=0, le=3)
    schedule_cron: str | None = None
    schedule_enabled: bool | None = None
    notify: dict[str, Any] | None = None


class SuiteRunRequest(BaseModel):
    env_id: int | None = None
    credential_id: int | None = None
    failed_only: bool = False


def _clean_notify(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    when = raw.get("when") if raw.get("when") in ("always", "failure", "change") else "failure"
    return {"when": when, "channel_ids": [str(c) for c in raw.get("channel_ids") or []][:10]}


def _schedule_fields(fields: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    from deeptutor.services.webauto.scheduler import next_fire_time, validate_cron

    cron = fields.get("schedule_cron", (existing or {}).get("schedule_cron", ""))
    enabled = fields.get("schedule_enabled", (existing or {}).get("schedule_enabled", False))
    if cron and not validate_cron(cron):
        raise HTTPException(status_code=422, detail=f"invalid cron expression: {cron}")
    if enabled and not cron:
        raise HTTPException(status_code=422, detail="schedule needs a cron expression")
    fields["next_run_at"] = next_fire_time(cron) if enabled and cron else None
    return fields


def _suite_view(suite: dict[str, Any]) -> dict[str, Any]:
    store = get_webauto_store()
    scripts = store.resolve_suite_scripts(suite)
    suite = dict(suite)
    suite["resolved_count"] = len(scripts)
    suite["last_run"] = store.get_exec_run(suite["last_run_id"], with_items=False) if suite.get("last_run_id") else None
    return suite


@router.get("/suites")
async def list_suites():
    return {"suites": [_suite_view(s) for s in get_webauto_store().list_suites()]}


@router.get("/suites/{suite_id}")
async def get_suite(suite_id: int):
    store = get_webauto_store()
    suite = store.get_suite(suite_id)
    if not suite:
        raise HTTPException(status_code=404, detail="suite not found")
    view = _suite_view(suite)
    view["scripts"] = [
        {k: s.get(k) for k in ("id", "title", "module", "language", "status", "tags", "version", "app_id", "case_type")}
        for s in store.resolve_suite_scripts(suite)
    ]
    return view


@router.post("/suites", status_code=201)
async def create_suite(payload: SuiteRequest):
    fields = payload.model_dump()
    fields["notify"] = _clean_notify(fields.get("notify"))
    fields["owner"] = {"username": _user().username}
    fields = _schedule_fields(fields)
    suite_id = get_webauto_store().create_suite(fields)
    return await get_suite(suite_id)


@router.patch("/suites/{suite_id}")
async def update_suite(suite_id: int, payload: SuitePatch):
    store = get_webauto_store()
    suite = store.get_suite(suite_id)
    if not suite:
        raise HTTPException(status_code=404, detail="suite not found")
    fields = payload.model_dump(exclude_unset=True)
    if "notify" in fields:
        fields["notify"] = _clean_notify(fields["notify"])
    if "schedule_cron" in fields or "schedule_enabled" in fields:
        fields = _schedule_fields(fields, suite)
    store.update_suite(suite_id, fields)
    return await get_suite(suite_id)


@router.delete("/suites/{suite_id}")
async def delete_suite(suite_id: int):
    if not get_webauto_store().delete_suite(suite_id):
        raise HTTPException(status_code=404, detail="suite not found")
    return {"deleted": True}


def _run_suite(store: Any, root: Path, suite: dict[str, Any], payload: SuiteRunRequest, *, trigger: str, by: str) -> str:
    scripts = store.resolve_suite_scripts(suite)
    if payload.failed_only and suite.get("last_run_id"):
        last = store.get_exec_run(suite["last_run_id"]) or {}
        failed = {(i.get("case_type") or "web_script", i["script_id"]) for i in last.get("items") or []
                  if i["status"] in ("failed", "error")}
        scripts = [s for s in scripts if (s.get("case_type") or "web_script", s["id"]) in failed]
    if not scripts:
        raise HTTPException(status_code=409, detail="suite has no runnable scripts")
    return _engine().submit(
        store,
        root,
        scripts=scripts,
        env_id=payload.env_id or suite.get("env_id"),
        credential_id=payload.credential_id or (suite.get("credential_id") if not payload.env_id else None),
        kind="suite" if all((s.get("case_type") or "web_script") == "web_script" for s in scripts) else (
            "api" if all(s.get("case_type") == "api_case" for s in scripts) else "mixed"),
        title=suite["name"],
        suite_id=suite["id"],
        trigger=trigger,
        triggered_by=by,
        retries=int(suite.get("retries") or 0),
    )


@router.post("/suites/{suite_id}/run", status_code=202)
async def run_suite(suite_id: int, payload: SuiteRunRequest | None = None):
    store = get_webauto_store()
    suite = store.get_suite(suite_id)
    if not suite:
        raise HTTPException(status_code=404, detail="suite not found")
    run_id = _run_suite(store, _root(), suite, payload or SuiteRunRequest(), trigger="manual", by=_user().username)
    return {"run_id": run_id}


# ---------------------------------------------------------------------------
# Admin settings + sandbox
# ---------------------------------------------------------------------------


class SettingsPatch(BaseModel):
    max_parallel: int | None = None
    timeout_s: int | None = None
    login_state_ttl_h: int | None = None
    artifacts_keep_days: int | None = None
    public_base_url: str | None = None
    sandbox: dict[str, Any] | None = None
    notify_channels: list[dict[str, Any]] | None = None


class NotifyTestRequest(BaseModel):
    channel_id: str


def _public_settings(data: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    # Webhook URLs embed their secret token — show only a prefix to non-admins.
    if not _user().is_admin:
        data["notify_channels"] = [
            {**c, "url": c["url"][:32] + "…"} for c in data.get("notify_channels") or []
        ]
    return data


@router.get("/settings")
async def get_settings():
    from deeptutor.services.webauto.sandbox import get_sandbox
    from deeptutor.services.webauto.settings import load_settings

    return {
        "settings": _public_settings(load_settings()),
        "sandbox": get_sandbox(_root() / "sandbox").status(),
        "queue": _engine().queue_snapshot(),
        "is_admin": _user().is_admin,
    }


@router.put("/settings")
async def put_settings(payload: SettingsPatch):
    from deeptutor.services.webauto.settings import save_settings

    _require_admin()
    return {"settings": save_settings(payload.model_dump(exclude_none=True))}


@router.post("/settings/notify-test")
async def notify_test(payload: NotifyTestRequest):
    from deeptutor.services.webauto.notify import send_to_channel
    from deeptutor.services.webauto.settings import load_settings

    channel = next((c for c in load_settings()["notify_channels"] if c["id"] == payload.channel_id), None)
    if not channel:
        raise HTTPException(status_code=404, detail="channel not found")
    body = "### Web 自动化通知测试\n- 这是一条来自「但问智能 · Web 自动化」的测试消息，收到即表示通道配置正确。"
    ok, detail = await send_to_channel(channel, "Web 自动化通知测试", body, {"id": "test", "status": "passed"}, "")
    return {"ok": ok, "detail": detail}


# ---------------------------------------------------------------------------
# CI tokens (S5)
# ---------------------------------------------------------------------------


def _tokens_file() -> Path:
    from deeptutor.services.path_service import PathService

    return PathService.get_instance().get_settings_dir() / "webauto_ci_tokens.json"


def _load_tokens() -> list[dict[str, Any]]:
    path = _tokens_file()
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_tokens(tokens: list[dict[str, Any]]) -> None:
    path = _tokens_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TokenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.get("/ci/tokens")
async def list_ci_tokens():
    me = _user()
    tokens = [t for t in _load_tokens() if me.is_admin or t.get("user_id") == me.id]
    return {"tokens": [{k: t.get(k) for k in ("id", "name", "prefix", "username", "created_at", "last_used_at")} for t in tokens]}


@router.post("/ci/tokens", status_code=201)
async def create_ci_token(payload: TokenRequest):
    me = _user()
    token = "dtwa_" + secrets.token_urlsafe(32)
    entry = {
        "id": secrets.token_hex(6),
        "name": payload.name.strip(),
        "prefix": token[:10],
        "hash": _hash(token),
        "user_id": me.id,
        "username": me.username,
        "db_path": str(_root() / "webauto.db"),
        "created_at": time.time(),
        "last_used_at": None,
    }
    tokens = _load_tokens()
    tokens.append(entry)
    _save_tokens(tokens)
    return {"id": entry["id"], "name": entry["name"], "token": token}


@router.delete("/ci/tokens/{token_id}")
async def delete_ci_token(token_id: str):
    me = _user()
    tokens = _load_tokens()
    keep = [t for t in tokens if not (t["id"] == token_id and (me.is_admin or t.get("user_id") == me.id))]
    if len(keep) == len(tokens):
        raise HTTPException(status_code=404, detail="token not found")
    _save_tokens(keep)
    return {"deleted": True}


def _ci_auth(authorization: str | None) -> tuple[Any, Path, dict[str, Any]]:
    from deeptutor.services.webauto.store import get_store_for_path

    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token.startswith("dtwa_"):
        raise HTTPException(status_code=401, detail="missing or malformed CI token")
    digest = _hash(token)
    tokens = _load_tokens()
    for entry in tokens:
        if secrets.compare_digest(entry.get("hash", ""), digest):
            entry["last_used_at"] = time.time()
            _save_tokens(tokens)
            db = Path(entry["db_path"])
            return get_store_for_path(db), db.parent, entry
    raise HTTPException(status_code=401, detail="invalid CI token")


@ci_router.post("/suites/{suite_id}/run", status_code=202)
async def ci_run_suite(
    suite_id: int,
    payload: SuiteRunRequest | None = None,
    authorization: str | None = Header(default=None),
):
    """CI / release-pipeline trigger: ``Authorization: Bearer dtwa_…``."""
    store, root, entry = _ci_auth(authorization)
    suite = store.get_suite(suite_id)
    if not suite:
        raise HTTPException(status_code=404, detail="suite not found")
    run_id = _run_suite(store, root, suite, payload or SuiteRunRequest(), trigger="api", by=f"token:{entry['name']}")
    return {"run_id": run_id, "status_url": f"/api/webauto-ci/runs/{run_id}"}


@ci_router.get("/runs/{run_id}")
async def ci_get_run(run_id: str, format: str = "json", authorization: str | None = Header(default=None)):
    """Run status for pipelines; ``?format=junit`` returns JUnit XML."""
    store, _root_path, _entry = _ci_auth(authorization)
    run = store.get_exec_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    if format == "junit":
        from deeptutor.services.apiauto.junit import run_to_junit

        return Response(content=run_to_junit(store, run), media_type="application/xml")
    return {
        "id": run["id"],
        "status": run["status"],
        "finished": run["status"] in ("passed", "failed", "error", "cancelled"),
        "stats": run["stats"],
        "items": [
            {k: i.get(k) for k in ("script_id", "script_title", "case_type", "status", "flaky", "duration_s", "error")}
            for i in run.get("items") or []
        ],
    }
