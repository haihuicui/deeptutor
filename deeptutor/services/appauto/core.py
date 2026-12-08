"""Shared plumbing for App 自动化 (ported from zhice-api ``core.py``).

Differences from the original:
- Storage is one SQLite file (``<data>/user/appauto/appauto.db``); every row carries
  ``tenant_id`` which is the DeepTutor user id, so each user is their own "space".
- Login is DeepTutor's own (JWT header / ``dt_token`` cookie). Personal access
  tokens (``zc_…``) are still accepted by ``auth_any`` for the node ``push`` command
  and CI; nodes authenticate with their node token (``zn_…``) as before.
- ``app`` is an ``APIRouter`` (mounted at ``/api/appauto`` without the global auth
  dependency — every endpoint declares its own auth exactly like the original).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from . import VERSION
from .db import Database

PREFIX = "/api/appauto"
log = logging.getLogger("deeptutor.appauto")
UA = {"User-Agent": "deeptutor-appauto/" + VERSION}
ALLOW_PRIVATE = True


def _data_dir() -> str:
    env = os.environ.get("DEEPTUTOR_APPAUTO_DATA_DIR", "").strip()
    if env:
        return env
    try:
        from deeptutor.services.path_service import PathService

        return str(PathService.get_instance().get_user_root() / "appauto")
    except Exception:  # noqa: BLE001
        return os.path.join(os.getcwd(), "data", "user", "appauto")


DATA_DIR = _data_dir()
# The node / CI facing address, e.g. https://example.com/api/appauto. Empty = derive from the request.
PUBLIC_URL = os.environ.get("DEEPTUTOR_APPAUTO_PUBLIC_URL", "").strip().rstrip("/")

os.makedirs(DATA_DIR, exist_ok=True)
db = Database(os.path.join(DATA_DIR, "appauto.db"))
db.open()
db.migrate(os.path.join(os.path.dirname(__file__), "schema.sql"))

_key_path = os.path.join(DATA_DIR, "secret.key")
if not os.path.exists(_key_path):
    with open(_key_path, "wb") as fh:
        fh.write(Fernet.generate_key())
    os.chmod(_key_path, 0o600)
fernet = Fernet(open(_key_path, "rb").read().strip())


def encrypt(text: str) -> str:
    return fernet.encrypt(text.encode()).decode() if text else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return fernet.decrypt(token.encode()).decode()
    except InvalidToken:
        return ""


def now_plus(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rows(sql: str, params: tuple | list = ()) -> list[dict]:
    return db.rows(sql, params)


def row(sql: str, params: tuple | list = ()) -> Optional[dict]:
    return db.row(sql, params)


def ok(data: Any = None, **extra) -> dict:
    return {"success": True, "data": data, **extra}


def fail(status: int, message: str):
    raise HTTPException(status_code=status, detail=message)


class Refused(Exception):
    """A refusal with a code the page / scripts branch on."""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def refuse(status: int, code: str, message: str, **extra):
    raise Refused(status, code, message, **extra)


def s(value: Any, limit: int = 20000) -> str:
    return ("" if value is None else str(value)).strip()[:limit]


def page_args(request: Request) -> tuple[int, int]:
    try:
        page = max(1, int(request.query_params.get("page", 1)))
        size = min(200, max(1, int(request.query_params.get("page_size", 20))))
    except ValueError:
        page, size = 1, 20
    return page, size


# --------------------------------------------------------------------------- router + error shape
class _ZhiceRoute(APIRoute):
    """Errors come back as ``{"success": false, "message", "error", "detail"}`` like zhice-api."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request):
            started = time.monotonic()
            status = 500
            try:
                resp = await handler(request)
                status = getattr(resp, "status_code", 200)
                return resp
            except HTTPException as exc:
                msg = exc.detail
                status = exc.status_code
                request.state.error = str(msg)
                return JSONResponse(status_code=exc.status_code, headers=getattr(exc, "headers", None),
                                    content={"success": False, "message": msg, "error": msg, "detail": msg})
            except Refused as exc:
                status = exc.status
                request.state.error = exc.message
                return JSONResponse(status_code=exc.status, content={"success": False, "code": exc.code, "message": exc.message,
                                                                     "error": exc.message, "detail": exc.message, **exc.extra})
            finally:
                try:
                    from .access import record
                    record(request, _local_path(self.path_format), status, int((time.monotonic() - started) * 1000))
                except Exception as exc:  # noqa: BLE001  审计写失败不能影响业务请求
                    log.warning("audit: 记录失败 %s", exc)

        return wrapped


app = APIRouter(route_class=_ZhiceRoute)


class Ctx:
    """Caller identity. tenant_id = the DeepTutor user id (each user is their own space)."""

    def __init__(self, tenant_id: str, user_id: str, user_name: str, headers: dict, token: Optional[dict] = None, is_admin: bool = False):
        self.tenant_id, self.user_id, self.user_name, self.headers = tenant_id, user_id, user_name, headers
        self.token = token
        self.is_admin = is_admin
        self.role = "admin"           # a user is the administrator of their own space
        self.write = False
        self.project_id = ""
        self.project_role = ""

    @property
    def via_token(self) -> bool:
        return self.token is not None


ROLE_RANK = {"viewer": 0, "member": 1, "lead": 2, "admin": 3}


def _local_path(path: str) -> str:
    return path[len(PREFIX):] if path.startswith(PREFIX) else path


def project_of_path(path: str) -> str:
    parts = [x for x in _local_path(path).split("/") if x]
    if len(parts) < 3 or parts[0] != "v1":
        return ""
    if parts[1] == "projects" and parts[2] not in ("lookup", "import-openapi"):
        return parts[2]
    table = {"plans": "plans", "findings": "findings", "environments": "environments"}.get(parts[1]) or (
        "exec_runs" if parts[1] == "exec" and len(parts) > 3 and parts[2] == "runs" else "")
    if not table:
        return ""
    r = row(f"SELECT project_id FROM {table} WHERE id=?", (parts[3] if table == "exec_runs" else parts[2],))
    return r["project_id"] if r else ""


def project_role(ctx: "Ctx", project_id: str) -> str:
    return "admin" if not ctx.via_token else "member"


def need_role(ctx: "Ctx", role: str, project_id: str = ""):
    have = project_role(ctx, project_id) if project_id else ctx.role
    if ROLE_RANK[have] < ROLE_RANK[role]:
        label = {"member": "成员", "lead": "工程负责人", "admin": "空间管理员"}[role]
        fail(403, f"需要{label}权限才能执行这个操作")


_ARCHIVED_OK = re.compile(r"^/v1/projects/[^/]+(/(archive|unarchive|members(/.*)?))?/?$")
_BINNED_OK = re.compile(r"^/v1/projects/[^/]+(/restore)?/?$")


def _guard_state(method: str, path: str, ctx: "Ctx"):
    p = row("SELECT status, deleted_at FROM projects WHERE id=? AND tenant_id=?", (ctx.project_id, ctx.tenant_id))
    if not p:
        return
    if p["deleted_at"]:
        m = _BINNED_OK.match(path)
        if not m or (not m.group(1) and method != "DELETE"):
            fail(404, "工程不存在")
    elif p["status"] == "archived" and not _ARCHIVED_OK.match(path):
        fail(409, "这个工程已归档，只能查看；取消归档后再操作")


def _enter(request: Request, base: "Ctx") -> "Ctx":
    import copy

    ctx = copy.copy(base)
    path = _local_path(request.url.path)
    ctx.write = request.method not in ("GET", "HEAD", "OPTIONS")
    request.state.ctx = ctx
    if not ctx.write:
        return ctx
    ctx.project_id = project_of_path(path)
    if ctx.project_id:
        ctx.project_role = project_role(ctx, ctx.project_id)
        _guard_state(request.method, path, ctx)
    return ctx


# The DeepTutor login check is installed by the API adapter (``deeptutor.api.routers.appauto``):
# this service layer must not import the API layer. ``async (request) -> (user_id, user_name, is_admin)``;
# it raises (401) when the request is not logged in.
LOGIN_CHECK = None


def set_login_check(check) -> None:
    global LOGIN_CHECK
    LOGIN_CHECK = check


async def _login_ctx(request: Request) -> Ctx:
    """DeepTutor login: the same check as the global ``require_auth`` dependency."""
    if LOGIN_CHECK is None:
        fail(401, "Authentication required")
    uid, name, is_admin = await LOGIN_CHECK(request)
    return Ctx(str(uid), str(uid), str(name or uid), {}, is_admin=bool(is_admin))


async def auth(request: Request) -> Ctx:
    return _enter(request, await _login_ctx(request))


TOKEN_PREFIX = "zc_"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _token_ctx(token: str) -> Ctx:
    t = row("SELECT * FROM api_tokens WHERE token_hash=?", (hash_token(token),))
    if not t or t["revoked_at"] or (t["expires_at"] and t["expires_at"] < now()):
        fail(401, "访问令牌无效或已过期")
    stamp = now()[:16]
    if (t["last_used_at"] or "")[:16] != stamp:
        db.execute("UPDATE api_tokens SET last_used_at=? WHERE id=?", (now(), t["id"]))
    return Ctx(t["tenant_id"], t["user_id"], t["user_name"], {}, token={"id": t["id"], "kind": t["kind"], "scopes": t["scopes"] or []})


async def auth_any(request: Request) -> Ctx:
    """Login or a personal access token."""
    authz = request.headers.get("authorization", "")
    if authz[:7].lower() == "bearer " and authz[7:].strip().startswith(TOKEN_PREFIX):
        return _enter(request, _token_ctx(authz[7:].strip()))
    return await auth(request)


def ctx_for_user(user_id: str, user_name: str = "", is_admin: bool = False) -> Ctx:
    """Identity for in-process callers (the chat tools of the App expert)."""
    ctx = Ctx(str(user_id), str(user_id), user_name or str(user_id), {}, is_admin=is_admin)
    ctx.token = {"id": "", "kind": "sandbox", "scopes": []}      # behaves like the expert's skill-script token
    return ctx


def started_at() -> float:
    return _STARTED


_STARTED = time.time()
