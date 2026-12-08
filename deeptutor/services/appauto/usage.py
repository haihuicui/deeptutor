"""Quota hooks (the original meters a hosted platform; DeepTutor runs on your own server: unlimited)."""
from __future__ import annotations

import os

STANDBY_WAIT = float(os.environ.get("DEEPTUTOR_APPAUTO_STANDBY_WAIT", "15") or 15)


def is_operator(ctx) -> bool:
    return bool(getattr(ctx, "is_admin", False)) and not ctx.via_token


def exec_quota(tenant_id: str) -> dict:
    return {"used_seconds": 0, "limit_seconds": 0, "over": False}


def check_exec(tenant_id: str, user: tuple = ("", "")) -> None:
    return None
