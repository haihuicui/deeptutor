"""Chat tools of App 自动化's AI expert: drive the user's phone / emulator.

``mobile`` runs one command of the ported 但问智测 ``mobile-e2e`` script (device
sessions, flow checks, saving to a test project, regression runs) and
``mobile_file`` edits the conversation's flow workspace. Both are mounted by the
chat loop for users who connected a computer to App 自动化 (``has_mobile``).

The loop injects ``_appauto_user`` ({id, name}) and ``_appauto_session`` (the chat
session id); the commands block while the phone works, so they run in a worker
thread and a cancelled turn sets a flag that stops the polling.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolPromptHints, ToolResult

RULES = (
    "App 自动化（Android 手机/模拟器）。先 `mobile guide` 读完整工作方法再动手。必须遵守：\n"
    "1. 只动被测的那一个 App；被带到别的应用时 `key back` 或 `launch` 回来，不要绕过拦截。\n"
    "2. 有后果的操作（真实下单、支付、发消息、删数据、改账号）先问用户；靶场应用「但问商城」chat.huice.shop 可以随便操作。\n"
    "3. 密码不进对话：脚本里写 `${名字}`，值放在项目的「环境与密钥」里；靶场公开账号 demo / demo123 可以直接写。\n"
    "4. 定位只用看到过的写法（spec 控件清单、界面清单），优先 id > text > 坐标，入库的脚本不许用坐标。\n"
    "5. 每条流程 `check` 跑通才入库；同一条最多改 3 轮；不删断言凑通过。\n"
    "6. 失败先分清是 App 缺陷、脚本问题还是环境问题；缺陷要 `recheck` 复核。\n"
    "只测一两个功能时走快路：status →（靶场）spec → 直接写 3–6 条流程 → `check --keep-going` 一次跑完 → save → 回答。"
)


def _identity(kwargs: dict[str, Any]) -> tuple[str, str, str]:
    user = kwargs.get("_appauto_user") or {}
    uid, name = str(user.get("id") or ""), str(user.get("name") or "")
    if not uid:
        try:
            from deeptutor.multi_user.context import get_current_user

            u = get_current_user()
            uid, name = str(u.id or ""), str(getattr(u, "username", "") or "")
        except Exception:  # noqa: BLE001
            uid = ""
    return uid, name, str(kwargs.get("_appauto_session") or "")


class MobileTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mobile",
            description=(
                "Operate the user's Android phone/emulator through App 自动化 device sessions and manage Maestro "
                "flows: devices, open, look, tap, input, key, swipe, launch, wait, do -, close, check, recheck, save, "
                "run, result, pull, spec, status, guide, help. One command per call, e.g. `tap id=btn_login`, "
                "`check --keep-going flows/TC-001-login-ok.yaml`. Every device step returns the new screen outline.\n"
                + RULES
            ),
            parameters=[
                ToolParameter(name="command", type="string", description="The command line without the leading `mobile`, e.g. `open`, `input id=input_username demo`, `save --name \"但问商城 App\"`."),
                ToolParameter(name="stdin", type="string", required=False, description="Only for `do -`: a YAML list of Maestro commands to run in one go."),
            ],
        )

    def get_prompt_hints(self, language: str = "en") -> ToolPromptHints:
        return ToolPromptHints(
            short_description="Drive the user's phone/emulator (App 自动化) and write/run Maestro flows.",
            when_to_use="The user asks to test a mobile/Android app, explore it on a device, write or fix Maestro flows, or run a mobile regression.",
            guideline=RULES,
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.services.appauto.agent.runner import run_command

        uid, name, session = _identity(kwargs)
        if not uid:
            return ToolResult(content="[做不了] 不知道当前用户是谁。", success=False)
        cancel = threading.Event()
        try:
            ok, text = await asyncio.to_thread(run_command, uid, name, session, str(kwargs.get("command") or ""), str(kwargs.get("stdin") or ""), cancel)
        except asyncio.CancelledError:
            cancel.set()
            raise
        return ToolResult(content=text, success=ok, metadata={"appauto": True})


class MobileFileTool(BaseTool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mobile_file",
            description=(
                "Read/write files of this conversation's App 自动化 workspace: Maestro flows mobile/flows/TC-001-xxx.yaml "
                "(one case per file, starting with `- launchApp: {clearState: true}`), shared steps mobile/subflows/*.yaml, "
                "recheck flows mobile/recheck/*.yaml, the page map specs/map.json and the cases specs/cases.json. "
                "Run flows with the `mobile` tool (`check …`) and store them with `mobile save`."
            ),
            parameters=[
                ToolParameter(name="action", type="string", enum=["list", "read", "write", "delete"], description="What to do."),
                ToolParameter(name="path", type="string", required=False, description="Path starting with mobile/, specs/ or e2e/."),
                ToolParameter(name="content", type="string", required=False, description="Full file content for write."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.services.appauto.agent.runner import file_op

        uid, _name, session = _identity(kwargs)
        if not uid:
            return ToolResult(content="不知道当前用户是谁。", success=False)
        ok, text = await asyncio.to_thread(file_op, uid, session, str(kwargs.get("action") or ""), str(kwargs.get("path") or ""), str(kwargs.get("content") or ""))
        return ToolResult(content=text, success=ok)


__all__ = ["MobileTool", "MobileFileTool", "RULES"]
