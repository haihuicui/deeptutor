"""Event hooks. Run / finding events are logged; external notify channels and defect trackers are not wired in App 自动化."""
from __future__ import annotations

import logging

log = logging.getLogger("deeptutor.appauto")


def emit(tenant_id: str, event: str, payload: dict, notify_ids=None, **kw) -> None:
    log.info("appauto event %s tenant=%s id=%s", event, tenant_id, (payload or {}).get("id"))


async def submit_tracker(integration: dict, variables: dict) -> dict:
    raise RuntimeError("没有配置缺陷系统")


def _record(integration, delivery, ok: bool, text: str) -> None:
    return None
