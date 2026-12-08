"""Test server for App 自动化: the real router + a fake DeepTutor login (Bearer tok-<user>)."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from deeptutor.services.appauto import core
from deeptutor.services.appauto.router import PREFIX, router, shutdown, startup

USERS = {"tok-alice": ("alice", "Alice", False), "tok-bob": ("bob", "Bob", False), "tok-admin": ("local-admin", "admin", True)}


async def _fake_login(request: Request) -> core.Ctx:
    authz = request.headers.get("authorization", "")
    user = USERS.get(authz[7:].strip()) if authz[:7].lower() == "bearer " else None
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return core.Ctx(user[0], user[0], user[1], {}, is_admin=user[2])


core._login_ctx = _fake_login


@asynccontextmanager
async def lifespan(_app):
    await startup()
    yield
    await shutdown()


app = FastAPI(lifespan=lifespan)
app.include_router(router, prefix=PREFIX)
