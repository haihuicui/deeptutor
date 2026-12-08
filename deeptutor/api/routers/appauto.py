"""API adapter for App 自动化 (``deeptutor.services.appauto``).

The service package owns its routes, storage and node protocol; this adapter is the
only place that ties it to the DeepTutor login (the service layer must not import
the API layer). ``main.py`` mounts :data:`router` at :data:`PREFIX` without the global
auth dependency — user endpoints check the login through the hook installed here,
node endpoints use node tokens (``zn_…``), and the node script / install scripts and
the 但问商城 range (:data:`range_app`) are public.
"""
from __future__ import annotations

from fastapi import Request

from deeptutor.api.routers.auth import _COOKIE_NAME, require_auth
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.appauto import core as _core
from deeptutor.services.appauto import range_app as _range
from deeptutor.services.appauto.router import PREFIX, router, shutdown, startup


async def _login(request: Request) -> tuple[str, str, bool]:
    await require_auth(request.headers.get("authorization"), request.cookies.get(_COOKIE_NAME), request)
    user = get_current_user()
    return str(user.id), str(user.username or user.id), bool(user.is_admin)


_core.set_login_check(_login)
range_app = _range.app

__all__ = ["PREFIX", "router", "range_app", "startup", "shutdown"]
