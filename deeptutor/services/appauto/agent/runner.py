"""Runs the ``mobile`` command set for the chat agent (App 自动化's AI expert).

The 但问智测 expert drove devices from a sandbox with a skill script (``mobile.py``)
that called the platform over HTTP with an injected token. DeepTutor has no
per-chat sandbox for this, so the same script (:mod:`.mobile_cli`) runs here:

* in a worker thread (it blocks while polling the device), with a **fresh copy of
  the module globals per call** so concurrent conversations never share state;
* against this server's own App 自动化 API on the loopback interface, with a
  short-lived ``sandbox`` token minted for the chat user (device sessions accept
  only browser logins and these agent tokens — never personal access tokens);
* in a per-conversation workspace ``<data>/agent/<user>/<session>/`` that holds
  ``mobile/`` and ``specs/`` exactly like the sandbox's ``/workspace`` did.

``print`` is captured into the tool result; ``time.sleep`` checks a cancel flag so
a stopped turn stops sending steps to the phone.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import threading
import time as _time
from pathlib import Path
from typing import Optional

from ..core import DATA_DIR, db, now, now_plus, row

AGENT_ROOT = Path(DATA_DIR) / "agent"
DOCS = Path(__file__).with_name("docs")
TOKEN_TTL = 12 * 3600                # an agent token lives 12 h; a new one is minted well before it expires
MAX_OUTPUT = 12000
FILE_ROOTS = ("mobile/", "specs/", "e2e/")
FILE_EXT = (".yaml", ".yml", ".json", ".md", ".txt")
MAX_FILE = 200_000

_code = None
_code_lock = threading.Lock()
_ws_locks: dict[str, threading.Lock] = {}
_ws_locks_guard = threading.Lock()
_tokens: dict[str, tuple[str, float]] = {}
_tokens_guard = threading.Lock()


class Canceled(Exception):
    pass


# --------------------------------------------------------------------------- plumbing
def api_url() -> str:
    explicit = os.environ.get("DEEPTUTOR_APPAUTO_INTERNAL_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    port = (os.environ.get("BACKEND_PORT") or "").strip() or "8001"
    return f"http://127.0.0.1:{port}/api/appauto"


def _safe(part: str) -> str:
    part = re.sub(r"[^A-Za-z0-9_.-]", "_", str(part or ""))[:80].strip(".")
    return part or "default"


def workspace(user_id: str, session_id: str) -> Path:
    ws = AGENT_ROOT / _safe(user_id) / _safe(session_id or "default")
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def _lock_for(ws: Path) -> threading.Lock:
    with _ws_locks_guard:
        return _ws_locks.setdefault(str(ws), threading.Lock())


def agent_token(user_id: str, user_name: str = "") -> str:
    """A ``sandbox`` token of this user, cached in memory. Expired agent tokens are deleted when a new one is minted."""
    from ..core import ctx_for_user
    from ..tokens import mint

    with _tokens_guard:
        hit = _tokens.get(user_id)
        if hit and hit[1] - _time.time() > 600:
            hit_row = row("SELECT revoked_at FROM api_tokens WHERE token_hash=?", (hashlib.sha256(hit[0].encode()).hexdigest(),))
            if hit_row and not hit_row["revoked_at"]:
                return hit[0]
        db.execute("DELETE FROM api_tokens WHERE tenant_id=? AND kind='sandbox' AND expires_at<>'' AND expires_at<?", (str(user_id), now()))
        ctx = ctx_for_user(str(user_id), user_name or str(user_id))
        token, _ = mint(ctx, "对话里的 App 自动化专家", kind="sandbox", days=0)
        db.execute("UPDATE api_tokens SET expires_at=? WHERE token_hash=?", (now_plus(TOKEN_TTL), hashlib.sha256(token.encode()).hexdigest()))
        _tokens[user_id] = (token, _time.time() + TOKEN_TTL)
        return token


def _module_code():
    global _code
    with _code_lock:
        if _code is None:
            path = Path(__file__).with_name("mobile_cli.py")
            _code = compile(path.read_text(encoding="utf-8"), str(path), "exec")
        return _code


class _Clock:
    """Stand-in for the ``time`` module inside one command: ``sleep`` honours the cancel flag."""

    def __init__(self, cancel: threading.Event) -> None:
        self._cancel = cancel

    def time(self) -> float:
        return _time.time()

    def sleep(self, seconds: float) -> None:
        if self._cancel.wait(max(0.0, float(seconds))):
            raise Canceled()
        if self._cancel.is_set():
            raise Canceled()


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    head = text[: MAX_OUTPUT // 3]
    tail = text[-(MAX_OUTPUT * 2 // 3):]
    return f"{head}\n……（中间省略 {len(text) - len(head) - len(tail)} 个字符）……\n{tail}"


# --------------------------------------------------------------------------- the command
HELP = (DOCS / "commands.md")


def run_command(user_id: str, user_name: str, session_id: str, command: str, stdin: str = "",
                cancel: Optional[threading.Event] = None) -> tuple[bool, str]:
    """Run one ``mobile`` command. Returns (ok, output)."""
    command = (command or "").strip()
    if command.startswith("mobile "):
        command = command[len("mobile "):].strip()
    if command.startswith("mobile.py "):
        command = command[len("mobile.py "):].strip()
    if not command or command in ("help", "--help", "-h"):
        return True, HELP.read_text(encoding="utf-8")
    if command.split()[0] == "guide":
        return True, guide(command.split()[1] if len(command.split()) > 1 else "")
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return False, f"[做不了] 命令里的引号没有配对：{exc}"
    ws = workspace(user_id, session_id)
    cancel = cancel or threading.Event()
    out: list[str] = []

    def _print(*args, sep=" ", end="\n", flush=False, file=None):  # noqa: ARG001
        out.append(sep.join(str(a) for a in args) + end)

    g: dict = {"__name__": "deeptutor_appauto_mobile_cli", "__builtins__": __builtins__}
    exec(_module_code(), g)                                     # fresh globals: nothing is shared between calls
    mobile = os.path.join(str(ws), "mobile")
    g.update(
        API=api_url(), TOKEN=agent_token(str(user_id), user_name), CHAT=str(session_id or ""), STDIN=stdin or "",
        WS=str(ws), MOBILE=mobile, STATE=os.path.join(mobile, ".session.json"), CHECKED=os.path.join(mobile, ".checked.json"),
        RESULTS=os.path.join(str(ws), "e2e", "results"), print=_print, time=_Clock(cancel),
    )
    ok_ = True
    lock = _lock_for(ws)
    if not lock.acquire(timeout=5):
        out.append("（上一条设备命令还没做完，等它结束……）\n")
        if not lock.acquire(timeout=1800):
            return False, "[做不了] 上一条设备命令一直没有结束。稍后再试。"
    try:
        args = g["build_parser"]().parse_args(argv)
        g["cmd_" + args.cmd](args)
    except Canceled:
        ok_ = False
        out.append("\n（这一轮对话被停止了，命令已经中断。）\n")
    except g["Stop"] as exc:
        ok_ = False
        out.append(f"[做不了] {exc}\n")
    except Exception as exc:  # noqa: BLE001
        ok_ = False
        out.append(f"[做不了] 内部错误：{type(exc).__name__}: {str(exc)[:500]}\n")
    finally:
        lock.release()
    text = "".join(out).replace(str(ws) + os.sep, "").replace(str(ws), ".")
    return ok_, _clip(text.strip() or "（完成，没有输出）")


def guide(topic: str = "") -> str:
    names = {"": "guide.md", "rules": "guide.md", "workflow": "guide.md", "maestro": "maestro.md", "triage": "triage.md",
             "map": "map.example.json", "flow": "example.flow.yaml", "login": "login.subflow.yaml", "cases": "cases.md",
             "commands": "commands.md"}
    name = names.get(topic.strip().lower())
    if not name:
        return "可以看的说明：" + "、".join(f"`guide {k}`" for k in names if k)
    return (DOCS / name).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- workspace files
def _resolve(ws: Path, path: str) -> Path:
    p = re.sub(r"^/?workspace/", "", str(path or "").strip()).lstrip("/")
    if not p.startswith(FILE_ROOTS):
        raise ValueError(f"文件只能放在 {'、'.join(FILE_ROOTS)} 下，例如 mobile/flows/TC-001-login-ok.yaml")
    full = (ws / p).resolve()
    if not str(full).startswith(str(ws.resolve()) + os.sep):
        raise ValueError("路径不能跳出工作区")
    return full


def file_op(user_id: str, session_id: str, action: str, path: str = "", content: str = "") -> tuple[bool, str]:
    ws = workspace(user_id, session_id)
    action = (action or "").strip().lower()
    try:
        if action == "list":
            rows_ = []
            for root in FILE_ROOTS:
                base = ws / root
                if not base.is_dir():
                    continue
                for f in sorted(base.rglob("*")):
                    if f.is_file() and not any(part.startswith(".") for part in f.relative_to(ws).parts):
                        rows_.append(f"{f.relative_to(ws).as_posix()}  ({f.stat().st_size} B)")
            return True, ("\n".join(rows_) if rows_ else "工作区里还没有文件。") + "\n（流程放 mobile/flows/，公共步骤放 mobile/subflows/，复核流程放 mobile/recheck/，页面地图 specs/map.json，用例 specs/cases.json）"
        full = _resolve(ws, path)
        if action == "read":
            if not full.is_file():
                return False, f"没有这个文件：{path}"
            return True, _clip(full.read_text(encoding="utf-8", errors="replace"))
        if action == "write":
            if not full.name.endswith(FILE_EXT):
                return False, f"只能写这些类型的文件：{' '.join(FILE_EXT)}"
            data = content if isinstance(content, str) else str(content)
            if len(data.encode("utf-8")) > MAX_FILE:
                return False, "文件太大（上限 200 KB）"
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(data, encoding="utf-8")
            hint = ""
            if "/flows/" in "/" + full.relative_to(ws).as_posix() and full.suffix in (".yaml", ".yml"):
                hint = "。写完用 `mobile check " + full.relative_to(ws / "mobile").as_posix() + "` 在设备上跑通"
            return True, f"已写入 {full.relative_to(ws).as_posix()}（{len(data)} 个字符）{hint}"
        if action == "delete":
            if not full.is_file():
                return False, f"没有这个文件：{path}"
            full.unlink()
            return True, f"已删除 {full.relative_to(ws).as_posix()}"
        return False, "action 只能是 list / read / write / delete"
    except ValueError as exc:
        return False, str(exc)


# --------------------------------------------------------------------------- mount gate
def user_has_mobile(user_id: str) -> bool:
    """Mount the expert's tools for users who connected a computer (a node) to App 自动化."""
    mode = os.environ.get("DEEPTUTOR_APPAUTO_AGENT", "").strip().lower()
    if mode in ("off", "0", "false", "no"):
        return False
    if mode in ("always", "on", "1", "true", "yes"):
        return True
    try:
        return bool(row("SELECT 1 AS x FROM nodes WHERE tenant_id=? AND enabled=1 LIMIT 1", (str(user_id),)))
    except Exception:  # noqa: BLE001
        return False


__all__ = ["run_command", "file_op", "guide", "user_has_mobile", "workspace", "agent_token", "api_url", "Canceled"]
