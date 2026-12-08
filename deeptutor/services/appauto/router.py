"""Entry point used by ``deeptutor/api/main.py``: the router plus startup / shutdown.

Importing this module imports every App 自动化 module so their endpoints register on
``core.app``. Mount it with ``app.include_router(router, prefix=PREFIX)`` — *without*
the global auth dependency: user endpoints check DeepTutor login themselves, node
endpoints use node tokens (``zn_…``) and a few (node script, install scripts) are public.
"""
from __future__ import annotations

import os

from . import core
from . import projects  # noqa: F401  工程（Maestro 流程）和版本
from . import library  # noqa: F401  工程库：归档、回收站
from . import execution  # noqa: F401  环境、凭据、计划、执行、问题、节点
from . import devices  # noqa: F401  节点连着的手机和模拟器
from . import assist  # noqa: F401  助手：配对接入、自检、下发动作、示例
from . import devsession  # noqa: F401  设备会话：一步一步操作手机
from . import range_mobile  # noqa: F401  移动端靶场「但问商城」
from . import stability  # noqa: F401  不稳定用例统计与隔离
from . import tokens  # noqa: F401  个人访问令牌（zc_…）
from . import access  # noqa: F401  操作审计
from . import scheduler
from .core import PREFIX, app as router, log

__all__ = ["router", "PREFIX", "startup", "shutdown"]


@router.get("/health")
async def health():
    try:
        schema = core.db.schema_version()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": str(exc)[:200]}
    return {"status": "ok", "version": core.VERSION, "schema": schema}


async def startup() -> None:
    execution.ensure_builtin_node(os.environ.get("DEEPTUTOR_APPAUTO_NODE_TOKEN", "").strip())
    for name, fn in (("工程类型标记", projects.refresh_facets), ("问题单指纹", execution.refingerprint_findings),
                     ("设备会话旧画面", devsession.cleanup_files)):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001  不影响启动
            log.warning("App 自动化启动整理（%s）失败：%s", name, exc)
    if os.environ.get("DEEPTUTOR_APPAUTO_SCHEDULER", "1").strip().lower() not in ("0", "false", "off", "no"):
        scheduler.start()


async def shutdown() -> None:
    try:
        await scheduler.stop()
    finally:
        core.db.close()
