"""Personal access tokens (``zc_…``): only the hash is stored; the token is shown once.

Used by ``deeptutor_node.py push`` and CI to reach App 自动化 without a browser login.
"""
from __future__ import annotations

import secrets
import uuid

from fastapi import Depends, Request

from .core import TOKEN_PREFIX, Ctx, app, auth, db, fail, hash_token, now, now_plus, ok, row, rows, s

ENV_URL, ENV_TOKEN = "DT_API_URL", "DT_TOKEN"
MAX_TOKENS_PER_USER = 20


def mint(ctx: Ctx, name: str, kind: str = "personal", days: int = 0) -> tuple[str, dict]:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    tid = uuid.uuid4().hex
    db.execute("INSERT INTO api_tokens(id,tenant_id,user_id,user_name,name,kind,token_hash,prefix,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (tid, ctx.tenant_id, ctx.user_id, ctx.user_name, name, kind, hash_token(token), token[:10], now(),
                now_plus(days * 86400) if days > 0 else ""))
    return token, token_out(row("SELECT * FROM api_tokens WHERE id=?", (tid,)))


def token_out(t: dict) -> dict:
    return {k: t[k] for k in ("id", "name", "kind", "prefix", "created_at", "last_used_at", "expires_at", "revoked_at")}


@app.get("/v1/tokens")
async def list_tokens(ctx: Ctx = Depends(auth)):
    ts = rows("SELECT * FROM api_tokens WHERE tenant_id=? AND user_id=? AND revoked_at='' ORDER BY created_at DESC", (ctx.tenant_id, ctx.user_id))
    return ok([token_out(t) for t in ts])


@app.post("/v1/tokens")
async def create_token(request: Request, ctx: Ctx = Depends(auth)):
    body = await request.json()
    name = s(body.get("name"), 60)
    if not name:
        fail(400, "请填写令牌名称")
    try:
        days = min(3650, max(0, int(body.get("expires_in_days") or 0)))
    except (TypeError, ValueError):
        fail(400, "有效天数格式不对")
    n = db.execute("SELECT COUNT(*) FROM api_tokens WHERE tenant_id=? AND user_id=? AND kind='personal' AND revoked_at=''",
                   (ctx.tenant_id, ctx.user_id)).fetchone()[0]
    if n >= MAX_TOKENS_PER_USER:
        fail(400, f"每人最多 {MAX_TOKENS_PER_USER} 个令牌，请先删除不用的")
    token, info = mint(ctx, name, "personal", days)
    return ok({**info, "token": token})


@app.delete("/v1/tokens/{tid}")
async def revoke_token(tid: str, ctx: Ctx = Depends(auth)):
    hit = db.execute("UPDATE api_tokens SET revoked_at=? WHERE id=? AND tenant_id=? AND user_id=? AND revoked_at='' RETURNING id",
                     (now(), tid, ctx.tenant_id, ctx.user_id)).fetchone()
    if not hit:
        fail(404, "令牌不存在")
    return ok()


# --------------------------------------------------------------------------- 沙箱对接
