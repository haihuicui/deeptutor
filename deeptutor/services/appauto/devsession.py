"""设备会话（2.20）：一步一步操作连在助手上的手机。对话式 App 自动化的「手」；这一版先给网页用，接口对访问令牌同样开放。

    POST /v1/device-sessions {device_id, app_id}      开一个会话（只针对一个应用）
    POST /v1/device-sessions/{id}/ops {op, …}         做一步：inspect 读界面 / screenshot 截图 / tap / input / key / swipe / launch / stop_app / assert / wait / flow
    GET  /v1/device-sessions/{id}                     状态、操作记录、到目前为止等价的 Maestro 脚本
    GET  /v1/device-sessions/{id}/screen              最新一张画面
    POST /v1/device-sessions/{id}/close

几条规矩：
- 范围锁：一个会话只操作一个应用。助手每一步之前先看前台是谁，不是这个应用（或系统的权限弹窗）就拒绝——不读、不截图、不操作。
- 没有任意命令：每一步都由平台翻译成 Maestro 命令再交给助手；自己写的流程要过白名单（不能跑脚本、不能读写电脑上的文件、不能操作别的应用）。
- 探索和回归用同一个引擎：点击、输入都是真的 Maestro 命令，所以「这里点得到」就等于「脚本里这样写能跑」。
- 助手那边为每个会话常驻一个 Maestro 进程（maestro mcp），平台和助手之间用长轮询，所以一步是秒级的，不用等几秒一次的普通轮询。
"""
from __future__ import annotations

import asyncio
import logging
import os
import posixpath
import re
import shutil
import time
import uuid

from typing import Optional

import yaml
from fastapi import Depends, Request
from fastapi.responses import FileResponse

from .core import DATA_DIR, Ctx, app, auth, auth_any, db, fail, now, now_plus, ok, row, rows, s

log = logging.getLogger("uvicorn.error")

IDLE = int(os.environ.get("DEEPTUTOR_APPAUTO_SESSION_IDLE", "300"))            # 这么久没有人为操作就自动结束（秒）
MAX_LIFE = int(os.environ.get("DEEPTUTOR_APPAUTO_SESSION_MAX", "3600"))        # 一个会话最长开多久
NODE_GONE = 75                                                     # 助手这么久没来问 = 断了
MIN_NODE = (1, 5, 0)
OPEN = ("starting", "ready")
FINAL = ("done", "failed", "rejected", "canceled")
SCREEN_DIR = os.path.join(DATA_DIR, "devsessions")
MAX_SCREEN = 8 * 1024 * 1024
MAX_TREE = 400_000
_wake: dict = {}       # 会话 id → 有新操作时叫醒助手的长轮询
_done: dict = {}       # 操作 id → 结果回来时叫醒等着的请求

# 自己写的流程里允许出现的命令。没列出的一律不行：runScript / evalScript（执行脚本）、runFlow（读电脑上的文件）、
# startRecording / takeScreenshot / addMedia（在电脑上读写文件）、setLocation / travel / 飞行模式（改设备状态）、带 AI 的断言（会把画面发给第三方）。
FLOW_COMMANDS = {"tapOn", "doubleTapOn", "longPressOn", "inputText", "inputRandomText", "inputRandomNumber", "inputRandomEmail", "inputRandomPersonName", "eraseText", "pressKey", "back",
                 "hideKeyboard", "scroll", "scrollUntilVisible", "swipe", "assertVisible", "assertNotVisible", "extendedWaitUntil", "waitForAnimationToEnd", "launchApp", "stopApp",
                 "killApp", "clearState", "openLink", "copyTextFrom", "pasteText", "setOrientation", "repeat", "retry"}
FLOW_CONFIG = {"appId", "name", "tags"}
KEYS = {"back": "back", "enter": {"pressKey": "Enter"}, "backspace": {"pressKey": "Backspace"}, "tab": {"pressKey": "Tab"}, "hide_keyboard": "hideKeyboard"}
_SIMPLE_VAR = re.compile(r"\$\{[A-Z_][A-Z0-9_]*\}")


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def rx(text: str) -> str:
    """Maestro 按正则匹配文字：把要原样匹配的字转义。"""
    return re.sub(r"([\\.\[\]{}()*+?^$|])", r"\\\1", text)


# --------------------------------------------------------------------------- 把一步操作翻译成 Maestro 命令
def selector(a: dict):
    """定位一个控件：id（最稳）> 文字 > 坐标。"""
    if not isinstance(a, dict):
        fail(400, "缺少要操作的控件")
    out: dict = {}
    if s(a.get("id"), 200):
        out["id"] = s(a.get("id"), 200).split(":id/")[-1]       # 界面结构里是「包名:id/名字」，脚本里只写名字（Maestro 两种都认；短的那种在真机上验证过）
    if s(a.get("text"), 200):
        out["text"] = rx(s(a.get("text"), 200))
    if out:
        if str(a.get("index") or "").isdigit() and int(a["index"]) > 0:
            out["index"] = int(a["index"])
        return out
    p = s(a.get("point"), 40)
    if re.match(r"^\d{1,5}\s*,\s*\d{1,5}$", p) or re.match(r"^\d{1,3}%\s*,\s*\d{1,3}%$", p):
        return {"point": p.replace(" ", "")}
    fail(400, "要指定控件的 id、文字或坐标")


def check_flow(text: str, app_id: str, files: Optional[dict] = None, path: str = "") -> tuple:
    """自己写的一段流程：只能针对这个会话的应用，只能用白名单里的命令。返回 (命令列表, 流程的名字)。
    files / path：流程是工程里的一个文件时，把它引用到的子流程一并传来（路径 → 内容），这里把 runFlow 引用展开成内联命令 ——
    助手不读电脑上的任何文件。带条件的 runFlow（when: visible / notVisible）保留成「条件 + 内联命令」。"""
    files = {posixpath.normpath(str(k)): v for k, v in (files or {}).items() if isinstance(v, str)} if isinstance(files, dict) else {}
    if len(text) > 20_000 or len(files) > 60 or sum(len(v) for v in files.values()) > 300_000:
        fail(400, "流程太长了（单个最多 20000 个字符；引用的子流程最多 60 个）")

    def parse(body: str, what: str):
        if "${" in _SIMPLE_VAR.sub("", body):
            fail(400, f"{what}里不能写 ${{…}} 表达式（只允许 ${{大写的变量名}}）")
        try:
            docs = [d for d in yaml.safe_load_all(body) if d is not None]
        except yaml.YAMLError as exc:
            fail(400, f"{what}不是合法的 YAML：{str(exc)[:200]}")
        conf, cmds = ({}, docs[0]) if len(docs) == 1 and isinstance(docs[0], list) else (docs[0], docs[1]) if len(docs) == 2 else (None, None)
        if not isinstance(conf, dict) or not isinstance(cmds, list) or not cmds:
            fail(400, f"{what}的格式不对：应当是「appId: 包名」「---」再接一组以 - 开头的命令（只写命令也可以）")
        if set(conf) - FLOW_CONFIG:
            fail(400, f"{what}开头的配置里不能有：{'、'.join(sorted(map(str, set(conf) - FLOW_CONFIG)))}" + ("（账号密码这类值放到工程的「环境与密钥」里，脚本里写 ${名字}）" if "env" in conf else ""))
        if conf.get("appId") not in (None, app_id):
            fail(400, f"这次会话只能操作 {app_id}，{what}里写的是 {conf.get('appId')}")
        return conf, cmds
    total = [0]

    def walk(items, base: str, depth: int) -> list:
        if not isinstance(items, list) or depth > 5:
            fail(400, "流程里的命令格式不对（或者子流程一层套一层超过 5 层）")
        out = []
        for c in items:
            name, val = (c, None) if isinstance(c, str) else next(iter(c.items())) if isinstance(c, dict) and len(c) == 1 else (None, None)
            if name == "runFlow":
                ref = val if isinstance(val, str) else val.get("file") if isinstance(val, dict) else None
                when = val.get("when") if isinstance(val, dict) else None
                if when is not None and (not isinstance(when, dict) or not when or set(when) - {"visible", "notVisible", "platform"}):
                    fail(400, "runFlow 的条件只能用 visible / notVisible / platform")
                if ref:
                    full = posixpath.normpath(posixpath.join(posixpath.dirname(base), str(ref)))
                    if full not in files:
                        fail(400, f"流程引用了子流程 {ref}，但没有找到这个文件（按 {full} 找的）")
                    body = files[full]
                    env = val.get("env") if isinstance(val, dict) and isinstance(val.get("env"), dict) else {}
                    for k, v in env.items():                       # 调用时给的参数：直接替换进子流程
                        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", str(k)) or not isinstance(v, (str, int, float)) or "${" in _SIMPLE_VAR.sub("", str(v)):
                            fail(400, f"runFlow 的 env 里 {k} 的写法不对（名字用大写，值是普通文字或 ${{另一个变量}}）")
                        body = body.replace("${" + str(k) + "}", str(v))
                    inner = walk(parse(body, f"子流程 {ref} ")[1], full, depth + 1)
                elif isinstance(val, dict) and "commands" in val:
                    inner = walk(val["commands"], base, depth + 1)
                else:
                    fail(400, "runFlow 要么引用一个子流程文件，要么带一组 commands")
                out += [{"runFlow": {"when": when, "commands": inner}}] if when else inner
                continue
            if name not in FLOW_COMMANDS:
                fail(400, f"设备会话里不能用这个命令：{name if name else str(c)[:60]}")
            if isinstance(val, dict):
                if val.get("appId") not in (None, app_id):
                    fail(400, f"这次会话只能操作 {app_id}，{name} 里写的是 {val.get('appId')}")
                if "file" in val or "label" in val and not isinstance(val["label"], str):
                    fail(400, f"{name} 里不能引用文件")
                if "commands" in val:
                    c = {name: {**val, "commands": walk(val["commands"], base, depth + 1)}}
            elif name in ("stopApp", "killApp", "clearState", "launchApp") and val not in (None, app_id):
                fail(400, f"这次会话只能操作 {app_id}，{name} 里写的是 {val}")
            if name == "pressKey" and str(val).lower() not in ("enter", "backspace", "back", "tab"):
                fail(400, f"设备会话里不能按这个键：{val}（可以用 Enter、Backspace、Back、Tab）")
            total[0] += 1
            out.append(c)
        return out
    conf, cmds = parse(text, "流程")
    cmds = walk(cmds, posixpath.normpath(path or "flow.yaml"), 0)
    if total[0] > 200:
        fail(400, "一段流程最多 200 条命令（子流程展开以后）")
    if not cmds:
        fail(400, "流程里没有命令")
    return cmds, s(conf.get("name"), 200)


def build(op: str, a: dict, app_id: str) -> dict:
    """一步操作 → 交给助手的东西：kind（inspect / screenshot / run）、等价的 Maestro 命令。"""
    if op == "inspect":
        return {"kind": "inspect", "cmds": []}
    if op == "screenshot":
        return {"kind": "screenshot", "cmds": []}
    if op == "tap":
        cmds = [{{"long": "longPressOn", "double": "doubleTapOn"}.get(s(a.get("how"), 10), "tapOn"): selector(a)}]
    elif op == "input":
        text = a.get("text")
        if not isinstance(text, str) or not text or len(text) > 500:
            fail(400, "要输入的文字不能为空，最多 500 个字")
        if "${" in _SIMPLE_VAR.sub("", text):
            fail(400, "要输入的文字里，${…} 只能写成 ${大写的变量名}（用来填「环境与密钥」里的值）")
        cmds = ([{"tapOn": selector(a["target"])}] if a.get("target") else []) + ([{"eraseText": 100}] if a.get("clear") else []) + [{"inputText": text}] + (["hideKeyboard"] if a.get("hide_keyboard") else [])
    elif op == "erase":
        cmds = [{"eraseText": max(1, min(500, int(a.get("chars") or 100)))}]
    elif op == "key":
        if a.get("key") not in KEYS:
            fail(400, f"可以按的键：{'、'.join(KEYS)}")
        cmds = [KEYS[a["key"]]]
    elif op == "swipe":
        d = s(a.get("direction"), 10).upper()
        if d not in ("UP", "DOWN", "LEFT", "RIGHT"):
            fail(400, "滑动方向：up / down / left / right")
        cmds = [{"swipe": {"direction": d, "duration": 400}}]
    elif op == "launch":
        cmds = [{"launchApp": {"appId": app_id, "clearState": bool(a.get("clear")), "stopApp": True}}]
    elif op == "stop_app":
        cmds = ["stopApp"]
    elif op == "assert":
        cmds = [{"assertNotVisible" if a.get("not") else "assertVisible": selector(a)}]
    elif op == "wait":
        cmds = [{"extendedWaitUntil": {"notVisible" if a.get("not") else "visible": selector(a), "timeout": max(500, min(30_000, int(a.get("timeout_ms") or 10_000)))}}]
    elif op == "flow":
        cmds, _name = check_flow(a.get("yaml") if isinstance(a.get("yaml"), str) else "", app_id, a.get("files"), s(a.get("path"), 300))
        every = len(cmds)
        if isinstance(a.get("slice"), list) and len(a["slice"]) == 2 and all(isinstance(x, int) for x in a["slice"]):     # 只做其中一段（用来找出失败的是哪一条）
            cmds = cmds[max(0, a["slice"][0]):max(0, a["slice"][1])]
            if not cmds:
                fail(400, f"这段流程展开后一共 {every} 条命令，要做的那一段是空的")
    else:
        fail(400, "不认识的操作。可以用：inspect、screenshot、tap、input、erase、key、swipe、launch、stop_app、assert、wait、flow")
    return {"kind": "run", "cmds": cmds, "total": every if op == "flow" else len(cmds),
            "launch": op == "launch" or (op == "flow" and (cmds[0] == "launchApp" or isinstance(cmds[0], dict) and "launchApp" in cmds[0]))}


PERMISSION_UI = ("com.android.permissioncontroller", "com.google.android.permissioncontroller")
_IME_HINT = ("inputmethod", "keyboard", ".ime", "sogou", "baidu.input", "iflytek", "pinyin")
_KIND = (("EditText", "输入框"), ("ImageButton", "按钮"), ("Button", "按钮"), ("Switch", "开关"), ("CheckBox", "勾选框"), ("RadioButton", "单选"), ("Spinner", "下拉"), ("SeekBar", "滑块"),
         ("ImageView", "图片"), ("WebView", "网页"))


def _same_app(pkg: str, app: str) -> bool:
    return pkg == app or app.startswith(pkg + ".") or pkg.startswith(app + ".")


def own_windows(tree, app_id: str) -> tuple:
    """界面结构里只留这个应用自己的窗口（助手 1.5.1 起自己就这么做；这里再做一遍，旧助手传上来的也不留别的应用的内容）。
    返回 (窗口列表, {"keyboard": 输入法开着, "foreign": [被丢掉的包名]})。"""
    wins, kept, note = [], [], {"keyboard": False, "foreign": []}
    for e in (tree or {}).get("elements") or [] if isinstance(tree, dict) else []:
        if isinstance(e, dict):
            wins += [c for c in e.get("c") or [] if isinstance(c, dict)] if not e.get("b") and not e.get("cls") and not e.get("rid") else [e]
    for w in wins:
        pkgs, ime, stack = set(), False, [w]
        while stack:
            n = stack.pop()
            stack.extend(c for c in n.get("c") or [] if isinstance(c, dict))
            rid = str(n.get("rid") or "")
            if isinstance(n.get("txt"), str) and re.fullmatch(r"[•●∙·*]{2,}[^•●∙·*]", n["txt"]):       # 密码框：最后输入的那个字会明文闪一下（旧助手没有遮）
                n["txt"], n["pwd"] = "•" * len(n["txt"]), True
            if rid.startswith("android:id/input_method"):
                ime = True
            elif ":" in rid and not rid.startswith(("android:", "com.android.systemui:")):
                pkgs.add(rid.split(":", 1)[0])
        other = sorted(x for x in pkgs if not _same_app(x, app_id) and x not in PERMISSION_UI)
        if other or (ime and not any(_same_app(x, app_id) for x in pkgs)):
            if ime or any(h in x for x in other for h in _IME_HINT):
                note["keyboard"] = True
            else:
                note["foreign"] += [x for x in other if x not in note["foreign"]]
            continue
        kept.append(w)
    return kept, note


def _box(n: dict):
    m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", str(n.get("b") or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def outline(tree, app_id: str, keyboard: bool = False, limit: int = 160) -> dict:
    """把界面结构压成给模型看的一份清单：只列有内容的控件（有文字 / 能点 / 能滚动 / 有焦点），纯布局的容器不列；
    每个控件带一个可以直接拿去用的定位方式：id=… 优先；同一个 id 在屏幕上有好几个时带 index（从上到下、从左到右，0 起）；
    没有 id 用 text=…；都没有才给坐标。层级用缩进表示（列表的一行、它里面的文字和按钮）。
    返回 {text, count, keyboard, dialog}。"""
    wins, note = own_windows(tree, app_id)
    nodes: list = []

    def collect(n, depth):
        info = bool(n.get("txt") or n.get("hint") or n.get("a11y") or n.get("clickable") or n.get("scroll") or n.get("focused") or n.get("checked"))
        if info:
            nodes.append((n, depth))
        for c in n.get("c") or []:
            if isinstance(c, dict):
                collect(c, depth + 1 if info else depth)
    every: list = []

    def flat(n):
        every.append(n)
        for c in n.get("c") or []:
            if isinstance(c, dict):
                flat(c)
    for w in wins:
        collect(w, 0)
        flat(w)
    order = lambda n: ((_box(n) or (0, 10 ** 6))[1], (_box(n) or (10 ** 6,))[0])
    by_id: dict = {}
    by_text: dict = {}
    for n in every:
        if n.get("rid"):
            by_id.setdefault(str(n["rid"]).split(":id/")[-1], []).append(n)
        for t in {str(n[k]) for k in ("txt", "hint", "a11y") if n.get(k)}:
            by_text.setdefault(t.lower(), []).append(n)
    for group in list(by_id.values()) + list(by_text.values()):
        group.sort(key=order)
    idx = lambda group, n: next(i for i, x in enumerate(group) if x is n)
    lines = []
    for n, depth in nodes[:limit]:
        cls = str(n.get("cls") or "")
        kind = next((zh for key, zh in _KIND if cls.endswith(key)), "可点" if n.get("clickable") else "可滚动区" if n.get("scroll") and not n.get("txt") else "文字")
        label = str(n.get("txt") or "")
        short = str(n.get("rid") or "").split(":id/")[-1]
        if short:
            sel = f"id={short}" + (f" index={idx(by_id[short], n)}" if len(by_id[short]) > 1 else "")
        elif label or n.get("a11y") or n.get("hint"):
            t = label or str(n.get("a11y") or n.get("hint"))
            sel = 'text="' + t.replace("\n", "\\n")[:80] + '"' + (f" index={idx(by_text[t.lower()], n)}" if len(by_text[t.lower()]) > 1 else "")
            if not label:
                label = ""
        else:
            box = _box(n)
            sel = f"point={(box[0] + box[2]) // 2},{(box[1] + box[3]) // 2}" if box else "（没有可用的定位方式）"
        bits = [kind, sel]
        if label and not sel.startswith('text="'):
            bits.append('"' + label.replace("\n", "⏎")[:80] + '"')
        if n.get("hint") and n.get("hint") != label and not sel.startswith('text="'):
            bits.append(f"提示语「{str(n['hint'])[:40]}」")
        if n.get("a11y") and n.get("a11y") != label and not sel.startswith('text="'):
            bits.append(f"描述「{str(n['a11y'])[:40]}」")
        box = _box(n)
        flags = [zh for key, zh in (("focused", "有焦点"), ("selected", "已选中"), ("checked", "已勾选"), ("pwd", "密码已隐藏")) if n.get(key)]
        flags += ["能点"] if n.get("clickable") and kind in ("文字", "图片") else []
        flags += ["能滚动"] if n.get("scroll") and kind != "可滚动区" else []
        flags += ["不可用"] if n.get("enabled") is False else []
        flags += ["只露出一点，要滑动才看得全"] if box and (box[3] - box[1] < 24 or box[2] - box[0] < 24) else []
        lines.append("  " * min(depth, 5) + "- " + " ".join(bits) + (f"（{'、'.join(flags)}）" if flags else ""))
    top = _box(wins[0]) if len(wins) == 1 else None
    dialog = bool(top and top[1] > 200)
    head = f"界面（{app_id}）：{len(nodes)} 个控件" + ("；这是一个弹窗 / 浮层，它后面的页面现在读不到，先处理它" if dialog else "") + \
           ("；输入法开着，会挡住下半屏（要点下面的控件先收起键盘）" if keyboard or note["keyboard"] else "")
    if len(nodes) > limit:
        lines.append(f"…… 还有 {len(nodes) - limit} 个控件没有列出")
    if not nodes:
        head = f"界面（{app_id}）：没有读到带内容的控件" + ("（读到的是别的应用的界面，已丢弃）" if note["foreign"] else "（可能还在加载，或者是自绘界面）")
    return {"text": head + "\n" + "\n".join(lines), "count": len(nodes), "keyboard": bool(keyboard or note["keyboard"]), "dialog": dialog}


def to_yaml(app_id: str, cmds: list) -> str:
    return f"appId: {app_id}\n---\n" + yaml.safe_dump(cmds, allow_unicode=True, default_flow_style=False, sort_keys=False, width=1000)


# --------------------------------------------------------------------------- 会话的生命周期
def _screen_path(sid: str) -> str:
    return os.path.join(SCREEN_DIR, sid + ".img")


def close(sess: dict, reason: str, status: str = "closed", error: str = "") -> None:
    if sess["status"] not in OPEN:
        return
    db.execute("UPDATE device_sessions SET status=?, close_reason=?, error=?, closed_at=? WHERE id=? AND status IN ('starting','ready')", (status, reason, error[:1000], now(), sess["id"]))
    for o in rows("SELECT id FROM device_ops WHERE session_id=? AND status IN ('queued','sent')", (sess["id"],)):
        db.execute("UPDATE device_ops SET status='canceled', result=?, finished_at=? WHERE id=?", ({"error": "会话已结束"}, now(), o["id"]))
        _fire(_done, o["id"])
    db.execute("UPDATE device_ops SET result = result - 'tree' WHERE session_id=?", (sess["id"],))       # 界面内容和画面只在会话期间保留
    try:
        os.remove(_screen_path(sess["id"]))
    except OSError:
        pass
    _fire(_wake, sess["id"])


def _fire(table: dict, key: str) -> None:
    ev = table.get(key)
    if ev:
        ev.set()


def sweep() -> None:
    """把该结束的会话结束掉：闲置、超时、助手不见了。"""
    for x in rows("SELECT * FROM device_sessions WHERE status IN ('starting','ready')"):
        if x["created_at"] < now_plus(-MAX_LIFE):
            close(x, f"已经开了 {MAX_LIFE // 60} 分钟，自动结束")
        elif x["last_op_at"] < now_plus(-IDLE):
            close(x, f"{IDLE // 60} 分钟没有操作，自动结束")
        elif x["status"] == "starting" and not x["sent_at"] and x["created_at"] < now_plus(-90):
            close(x, "", "failed", "助手没有来领这次会话：它可能离线了，或者正在执行别的任务")
        elif x["status"] == "starting" and x["sent_at"] and x["sent_at"] < now_plus(-300):
            close(x, "", "failed", "启动超过 5 分钟还没有就绪")
        elif x["status"] == "ready" and (x["node_seen_at"] or x["ready_at"]) < now_plus(-NODE_GONE):
            close(x, "", "failed", "助手没有回应（电脑休眠、断网或助手被关闭）")


def close_for(reason: str, node_id: str = "", device_id: str = "") -> None:
    """节点或设备被删除、停用时：它上面开着的会话一并结束。"""
    for x in rows("SELECT * FROM device_sessions WHERE status IN ('starting','ready') AND " + ("node_id=?" if node_id else "device_id=?"), (node_id or device_id,)):
        close(x, reason)


def open_by_device(tenant_id: str) -> dict:
    """设备 id → 正开着的会话。"""
    return {x["device_id"]: x for x in rows("SELECT id, device_id, app_id, created_by_name, status, info FROM device_sessions WHERE tenant_id=? AND status IN ('starting','ready')", (tenant_id,))}


def claim_extra(n: dict) -> dict:
    """节点普通轮询时顺便带走：要它启动的会话。"""
    sweep()                                             # 没人开着页面时，也靠节点的日常轮询把闲置、断线的会话收掉（设备才空得出来）
    # 发出去 10 秒了助手还没有任何动静（连「启动 Maestro」都没报）：多半是那次回答丢了，再发一遍；助手认得会话号，收到过就不会重复开
    new = [x for x in rows("SELECT * FROM device_sessions WHERE node_id=? AND status='starting' ORDER BY created_at LIMIT 6", (n["id"],))
           if not x["sent_at"] or (not (x["info"] or {}).get("step") and x["sent_at"] < now_plus(-10))][:3]
    if not new:
        return {}
    from . import range_mobile
    out = []
    for x in new:
        if not x["sent_at"]:                                # 重发不改时间：「启动超过 5 分钟」还是从第一次发出算
            db.execute("UPDATE device_sessions SET sent_at=?, node_seen_at=? WHERE id=?", (now(), now(), x["id"]))
        else:
            log.info("设备会话 %s：发给助手 10 秒没有动静，重发", x["id"][:8])
        spec = {"id": x["id"], "serial": x["serial"], "app_id": x["app_id"], "idle": IDLE + 120}
        if x["app_id"] == range_mobile.PACKAGE and range_mobile.info()["available"]:
            spec["apk"] = range_mobile.apk_for_node()          # 靶场应用没装（或版本不对）时助手自己装
        out.append(spec)
    return {"device_sessions": out}


def session_out(x: dict, detail: bool = False) -> dict:
    out = {k: x[k] for k in ("id", "node_id", "device_id", "serial", "app_id", "project_id", "env_id", "status", "error", "close_reason", "op_count", "created_by_name", "created_at", "ready_at", "last_op_at", "closed_at")}
    info = x["info"] or {}
    out["info"] = {k: v for k, v in info.items() if k != "screen"}
    out["screen"] = info.get("screen") if x["status"] in OPEN else None
    out["idle_seconds"] = IDLE
    if detail:
        ops = rows("SELECT * FROM device_ops WHERE session_id=? ORDER BY seq DESC LIMIT 200", (x["id"],))[::-1]
        out["ops"] = [op_out(o) for o in ops if not (o["args"] or {}).get("auto")]
        cmds = []
        for c in (c for o in ops if o["status"] == "done" and o["kind"] == "run" for c in (o["cmds"] or [])):
            if cmds and c == cmds[-1] and (c == "launchApp" or isinstance(c, dict) and "launchApp" in c):
                continue                                           # 连着点了两次「启动」：脚本里只留一次（中间隔着别的操作的重新启动照原样保留）
            cmds.append(c)
        out["script"] = to_yaml(x["app_id"], cmds) if cmds else ""
        d = row("SELECT d.*, n.name AS node_name FROM devices d JOIN nodes n ON n.id=d.node_id WHERE d.id=?", (x["device_id"],))
        if d:
            from .devices import label
            out["device"] = {"label": label(d), "screen": d["screen"], "os_version": d["os_version"], "emulator": bool(d["emulator"]), "node_name": d["node_name"]}
    return out


def op_out(o: dict, full: bool = False, view: str = "", app_id: str = "") -> dict:
    res = o["result"] or {}
    out = {k: o[k] for k in ("id", "seq", "op", "status", "ms", "created_by_name", "created_at", "finished_at")}
    out["args"] = {k: v for k, v in (o["args"] or {}).items() if k != "yaml"}
    out["yaml"] = o["yaml"] if o["kind"] == "run" else ""
    out["result"] = res if full and view != "outline" else {k: v for k, v in res.items() if k != "tree"}
    if view == "outline" and res.get("tree"):          # 给模型看的：界面清单代替整棵界面结构
        out["result"]["outline"] = outline(res["tree"], app_id, bool(res.get("keyboard")))
    return out


def _own(ctx: Ctx, sid: str) -> dict:
    x = row("SELECT * FROM device_sessions WHERE id=? AND tenant_id=?", (sid, ctx.tenant_id))
    if not x:
        fail(404, "设备会话不存在")
    return x


async def auth_dev(request: Request) -> Ctx:
    """设备会话的接口：网页登录，或者对话里的专家（沙箱技能脚本的令牌）。个人访问令牌不行 —— 放在 CI 里的令牌泄露了也动不了手机。"""
    ctx = await auth_any(request)
    if ctx.via_token and (ctx.token or {}).get("kind") not in ("sandbox", "official"):      # 自有专家 / 官方共享专家的技能脚本
        fail(403, "设备会话只能在网页上操作，或者由对话里的专家操作；个人访问令牌不能用")
    return ctx


def _can_operate(ctx: Ctx) -> None:
    if ctx.role == "viewer":
        fail(403, "只读成员不能操作设备")


def _audit(ctx: Ctx, action: str, target: str, request: Request) -> None:
    request.state.audit = {"action": action, "target": target}        # 交给审计（core 的路由包装）记一条（动作名和对象用这里给的）


_VAR = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")


def variables(x: dict) -> tuple:
    """这个会话里 ${名字} 能用的值，和回传内容里要打码的值。来源和回归执行一样：空间级密钥 < 工程级 < 环境级，加上环境的普通变量。"""
    from .execution import resolve_env
    env, masks = resolve_env({"tenant_id": x["tenant_id"], "project_id": x["project_id"], "env_id": x["env_id"], "base_url": ""})
    env.pop("DT_ENV_KEYS", None)
    return env, masks


def _mask(value, masks: list):
    if isinstance(value, str):
        for m in masks:
            value = value.replace(m, "***")
        return value
    if isinstance(value, list):
        return [_mask(v, masks) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v, masks) for k, v in value.items()}
    return value


@app.post("/v1/device-sessions")
async def create_session(request: Request, ctx: Ctx = Depends(auth_dev)):
    """在一台设备上开一个会话。body: {device_id, app_id}。app_id 是要操作的应用的包名；是靶场应用时助手会自动装好。"""
    _can_operate(ctx)
    body = await request.json()
    sweep()
    from . import devices as devmod
    d = row("SELECT d.*, n.name AS node_name FROM devices d JOIN nodes n ON n.id=d.node_id WHERE d.id=? AND d.tenant_id=?", (s(body.get("device_id"), 64), ctx.tenant_id))
    if not d:
        fail(404, "设备不存在")
    app_id = s(body.get("app_id"), 150)
    pid, eid = s(body.get("project_id"), 64), s(body.get("env_id"), 64)
    if pid:
        from .projects import get_project
        get_project(ctx, pid)
    if eid and not (pid and row("SELECT id FROM environments WHERE id=? AND project_id=?", (eid, pid))):
        fail(400, "这个环境不属于所选的工程")
    if not re.match(r"^[A-Za-z][\w]*(\.[A-Za-z][\w]*)+$", app_id):
        fail(400, "请填写要操作的应用的包名，例如 chat.huice.shop")
    n = row("SELECT * FROM nodes WHERE id=?", (d["node_id"],))
    if not n["allow_sessions"]:
        fail(403, f"节点「{n['name']}」的设置里关掉了「允许在网页和对话里操作这台电脑上的手机」")
    if not n["enabled"] or n["last_seen_at"] < now_plus(-90):
        fail(400, f"节点「{n['name']}」不在线")
    if _ver((n["info"] or {}).get("version", "")) < MIN_NODE:
        fail(400, f"这台电脑上的助手是 {(n['info'] or {}).get('version') or '旧版本'}，设备会话需要 {'.'.join(map(str, MIN_NODE))} 以上。助手空闲时会自己更新，也可以在它的状态页点「更新助手」")
    if not (n["info"] or {}).get("maestro"):
        fail(400, "这台电脑上没有找到 Maestro，先在它的状态页把环境装好")
    if d["state"] != "online" or not d["enabled"] or d["last_seen_at"] < now_plus(-90):
        fail(400, "这台设备现在不可用（离线、未授权或被停用）")
    cur = open_by_device(ctx.tenant_id).get(d["id"])
    if cur:
        fail(409, f"{cur['created_by_name'] or '有人'}正在这台设备上操作 {cur['app_id']}，等会话结束或让对方先结束")
    run = devmod.busy_devices(ctx.tenant_id).get(d["id"]) or row("SELECT id, seq FROM exec_runs WHERE node_id=? AND status='running'", (n["id"],))
    if run:
        fail(409, f"这台电脑正在执行任务 #{run['seq']}，等它跑完再开会话")
    if row("SELECT id FROM node_actions WHERE node_id=? AND type IN ('probe','prepare','update') AND status IN ('queued','sent','running') AND created_at>=?", (n["id"], now_plus(-1800))):
        fail(409, "这台电脑上的助手正在做别的事（探测、安装工具或更新），等它做完再试")
    sid = uuid.uuid4().hex
    via = "agent" if ctx.via_token else "page"            # 谁开的：对话里的专家（用沙箱令牌）还是人在页面上
    db.execute("INSERT INTO device_sessions(id,tenant_id,node_id,device_id,serial,app_id,project_id,env_id,info,created_by,created_by_name,created_at,last_op_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (sid, ctx.tenant_id, n["id"], d["id"], d["serial"], app_id, pid, eid, {"via": via, "chat": s(body.get("chat"), 80)}, ctx.user_id, ctx.user_name, now(), now()))
    db.execute("UPDATE nodes SET watch_until=? WHERE id=?", (now_plus(120), n["id"]))       # 让助手这两分钟问得勤一点，会话启动得快
    _audit(ctx, "打开设备会话", f"{devmod.label(d)}（{n['name']}）：{app_id}" + ("（对话里的专家发起）" if via == "agent" else ""), request)
    return ok(session_out(_own(ctx, sid), detail=True))


@app.get("/v1/device-sessions")
async def list_sessions(ctx: Ctx = Depends(auth_dev), device_id: str = ""):
    sweep()
    items = rows("SELECT * FROM device_sessions WHERE tenant_id=?" + (" AND device_id=?" if device_id else "") + " ORDER BY created_at DESC LIMIT 30", [ctx.tenant_id] + ([device_id] if device_id else []))
    return ok({"items": [session_out(x) for x in items]})


@app.get("/v1/device-sessions/{sid}")
async def get_session(sid: str, ctx: Ctx = Depends(auth_dev)):
    sweep()
    return ok(session_out(_own(ctx, sid), detail=True))


@app.delete("/v1/device-sessions/{sid}")
@app.post("/v1/device-sessions/{sid}/close")
async def close_session(sid: str, request: Request, ctx: Ctx = Depends(auth_dev)):
    _can_operate(ctx)
    x = _own(ctx, sid)
    if x["status"] in OPEN:
        close(x, f"{ctx.user_name} 结束了会话")
        _audit(ctx, "结束设备会话", f"{x['serial']}：{x['app_id']}（{x['op_count']} 步）", request)
    return ok(session_out(_own(ctx, sid), detail=True))


async def _wait_op(oid: str, seconds: float) -> dict:
    end = time.time() + seconds
    ev = _done.setdefault(oid, asyncio.Event())
    try:
        while True:
            ev.clear()
            o = row("SELECT * FROM device_ops WHERE id=?", (oid,))
            left = end - time.time()
            if o["status"] in FINAL or left <= 0:
                return o
            try:
                await asyncio.wait_for(ev.wait(), min(left, 2))
            except asyncio.TimeoutError:
                pass
    finally:
        _done.pop(oid, None)


def _same_chat(x: dict, chat: str) -> None:
    """一个设备会话同一时间只听一个对话的。

    真机上见过：用户停掉一轮对话后，沙箱里那条命令还在后台一条一条地发操作；用户开了新对话，两边抢同一台设备，
    新对话的每一步都要排队（多等了两分钟）。新对话接手会话以后，旧对话再发来的操作在这里被拒绝，那条命令就停了。"""
    owner = (x["info"] or {}).get("chat") or ""
    if chat and owner and chat != owner:
        fail(409, "这个设备会话已经由另一个对话接手，这边的操作停止。不要重试；需要接着做时重新执行 `mobile.py open`")


@app.post("/v1/device-sessions/{sid}/attach")
async def attach(sid: str, request: Request, ctx: Ctx = Depends(auth_dev)):
    """另一个对话接着用这个会话。body: {chat}。之前那个对话还没开始做的操作作废，它再发来的操作会被拒绝。"""
    _can_operate(ctx)
    x = _own(ctx, sid)
    chat = s((await request.json()).get("chat"), 80)
    if x["status"] not in OPEN:
        fail(409, "会话已经结束：" + (x["error"] or x["close_reason"] or ""))
    dropped = 0
    if chat and chat != ((x["info"] or {}).get("chat") or ""):
        for o in rows("SELECT id FROM device_ops WHERE session_id=? AND status='queued'", (sid,)):
            db.execute("UPDATE device_ops SET status='canceled', result=?, finished_at=? WHERE id=? AND status='queued'", ({"error": "另一个对话接手了这个会话"}, now(), o["id"]))
            _fire(_done, o["id"])
            dropped += 1
        db.execute("UPDATE device_sessions SET info = info || ?, last_op_at=? WHERE id=?", ({"chat": chat, "via": "agent" if ctx.via_token else (x["info"] or {}).get("via", "page")}, now(), sid))
        _audit(ctx, "接手设备会话", f"{x['app_id']}（另一个对话接着用）", request)
    return ok({**session_out(row("SELECT * FROM device_sessions WHERE id=?", (sid,))), "dropped": dropped})


@app.post("/v1/device-sessions/{sid}/ops")
async def create_op(sid: str, request: Request, ctx: Ctx = Depends(auth_dev)):
    """做一步。body: {op, …这一步的参数, shot: 做完顺便截一张图, wait: 最多等几秒（默认 45）}。
    做完会带回最新的界面结构（result.tree）。没等到结果时 status 还是 sent，可以再用 GET …/ops/{id} 取。"""
    _can_operate(ctx)
    x = _own(ctx, sid)
    body = await request.json()
    if x["status"] == "starting":
        fail(409, "会话还在启动，稍等几秒")
    if x["status"] not in OPEN:
        fail(409, "会话已经结束：" + (x["error"] or x["close_reason"] or ""))
    op = s(body.get("op"), 20)
    _same_chat(x, s(body.get("chat"), 80))
    args = {k: v for k, v in body.items() if k not in ("op", "wait", "view", "chat")}
    plan = build(op, args, x["app_id"])
    if op == "flow":
        args = {**{k: v for k, v in args.items() if k != "files"}, "commands": plan["total"]}       # 子流程的内容不存（已经展开进命令里了）
        if "runFlow" in yaml.safe_dump(plan["cmds"]) and _ver((row("SELECT info FROM nodes WHERE id=?", (x["node_id"],))["info"] or {}).get("version", "")) < (1, 5, 1):
            fail(400, "带条件的 runFlow 需要助手 1.5.1 以上。助手空闲时会自己更新，也可以在它的状态页点「更新助手」")
    if row("SELECT count(*) AS n FROM device_ops WHERE session_id=? AND status IN ('queued','sent')", (sid,))["n"] >= 4:
        fail(409, "前面的操作还没做完，等一下")
    oid = uuid.uuid4().hex
    text = to_yaml(x["app_id"], plan["cmds"]) if plan["kind"] == "run" else ""
    names = set(_VAR.findall(text))
    if names:
        missing = sorted(names - set(variables(x)[0]))
        if missing:
            fail(400, f"没有找到这些变量或密钥：{'、'.join(missing)}。" + ("先在工程的「环境与密钥」里加上" if x["project_id"] else "开会话时选一个工程，就能用它的「环境与密钥」"))
    with db.tx():
        seq = db.execute("UPDATE device_sessions SET op_count=op_count+1" + ("" if args.get("auto") else ", last_op_at=?") + " WHERE id=? RETURNING op_count", ([] if args.get("auto") else [now()]) + [sid]).fetchone()[0]
        db.execute("INSERT INTO device_ops(id,session_id,tenant_id,seq,op,args,kind,cmds,yaml,created_by,created_by_name,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (oid, sid, ctx.tenant_id, seq, op, {**args, "launch": True} if plan.get("launch") else args, plan["kind"], plan["cmds"], text, ctx.user_id, ctx.user_name, now()))
    _fire(_wake, sid)
    try:
        wait = max(0.0, min(50.0, float(body.get("wait", 45))))
    except (TypeError, ValueError):
        wait = 45.0
    t0 = time.time()
    o = await _wait_op(oid, wait)
    return ok({**op_out(o, full=True, view=s(body.get("view"), 20), app_id=x["app_id"]), "round_trip_ms": int((time.time() - t0) * 1000)})


@app.get("/v1/device-sessions/{sid}/ops/{oid}")
async def get_op(sid: str, oid: str, ctx: Ctx = Depends(auth_dev), wait: float = 0, view: str = ""):
    x = _own(ctx, sid)
    if not row("SELECT id FROM device_ops WHERE id=? AND session_id=?", (oid, sid)):
        fail(404, "没有这一步")
    return ok(op_out(await _wait_op(oid, max(0.0, min(50.0, wait))), full=True, view=view, app_id=x["app_id"]))


@app.get("/v1/device-sessions/{sid}/screen")
async def get_screen(sid: str, ctx: Ctx = Depends(auth_dev)):
    x = _own(ctx, sid)
    scr = (x["info"] or {}).get("screen")
    if x["status"] not in OPEN or not scr or not os.path.isfile(_screen_path(sid)):
        fail(404, "还没有画面")
    return FileResponse(_screen_path(sid), media_type=scr.get("mime") or "image/png", headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- 助手这一侧
def _node_session(n: dict, sid: str):
    return row("SELECT * FROM device_sessions WHERE id=? AND node_id=?", (s(sid, 64), n["id"]))


async def _node(request: Request) -> dict:
    from .execution import node_auth
    return await node_auth(request)


@app.post("/v1/node/device/state")
async def node_device_state(request: Request, n: dict = Depends(_node)):
    """助手报告一个会话的状态。body: {session, status: ready | failed | closed, info, error}。"""
    body = await request.json()
    x = _node_session(n, body.get("session"))
    if not x:
        fail(404, "没有这个会话")
    status = body.get("status")
    if x["status"] not in OPEN:
        return ok({"status": x["status"]})
    if status == "ready":
        info = body.get("info") if isinstance(body.get("info"), dict) else {}
        info = {s(k, 30): (v if isinstance(v, (int, float, bool)) else s(v, 300)) for k, v in list(info.items())[:20]}
        db.execute("UPDATE device_sessions SET status='ready', info = info || ?, ready_at=?, node_seen_at=?, last_op_at=? WHERE id=?", ({**info, "step": ""}, now(), now(), now(), x["id"]))
    elif status == "failed":
        close(x, "", "failed", s(body.get("error"), 1000) or "助手没能启动这次会话")
    elif status == "closed":
        close(x, s(body.get("reason"), 200) or "助手结束了会话")
    else:
        db.execute("UPDATE device_sessions SET node_seen_at=?, info = info || ? WHERE id=?", (now(), {"step": s(body.get("step"), 200)}, x["id"]))
    return ok({"status": _node_session(n, x["id"])["status"]})


@app.post("/v1/node/device/poll")
async def node_device_poll(request: Request, n: dict = Depends(_node)):
    """助手为一个会话来取下一步（长轮询：没有就等着，最多 wait 秒）。回答 {ops, close}。"""
    body = await request.json()
    sid = s(body.get("session"), 64)
    try:
        wait = max(0.0, min(25.0, float(body.get("wait", 20))))
    except (TypeError, ValueError):
        wait = 20.0
    end = time.time() + wait
    ev = _wake.setdefault(sid, asyncio.Event())
    sweep()
    while True:
        ev.clear()
        x = _node_session(n, sid)
        if not x or x["status"] not in OPEN:
            _wake.pop(sid, None)
            return ok({"ops": [], "close": True, "reason": (x or {}).get("close_reason") or (x or {}).get("error") or ""})
        db.execute("UPDATE device_sessions SET node_seen_at=? WHERE id=?", (now(), sid))
        # 'sent' 也再发一遍：助手一步一步做，手里有活的时候不会来取下一步；它来取而这一步还没有结果，说明上一次的回答在路上丢了
        # （真机实测：约 2% 的回答到不了助手）。不重发的话这一步永远没人做，会话干等到闲置超时。
        ops = rows("SELECT * FROM device_ops WHERE session_id=? AND status IN ('queued','sent') ORDER BY seq LIMIT 4", (sid,))
        if ops:
            again = [o for o in ops if o["status"] == "sent"]
            if again:
                log.info("设备会话 %s：第 %s 步发出去以后助手没有收到，重发", sid[:8], "、".join(str(o["seq"]) for o in again))
                db.execute("UPDATE device_sessions SET info = info || ? WHERE id=?", ({"resent": int((x["info"] or {}).get("resent") or 0) + len(again)}, sid))
            db.execute(f"UPDATE device_ops SET status='sent', sent_at=? WHERE id IN ({','.join('?' * len(ops))})", [now()] + [o["id"] for o in ops])
            env = variables(x)[0] if any("${" in o["yaml"] for o in ops) else {}
            return ok({"close": False, "ops": [{"id": o["id"], "vars": {k: env[k] for k in set(_VAR.findall(o["yaml"])) if k in env}, "kind": o["kind"], "yaml": o["yaml"], "launch": bool((o["args"] or {}).get("launch")), "shot": "after" if (o["args"] or {}).get("shot") == "after" else bool((o["args"] or {}).get("shot")),
                                                "inspect": (o["args"] or {}).get("inspect") is not False, "timeout": 180} for o in ops]})
        left = end - time.time()
        if left <= 0:
            return ok({"ops": [], "close": False})
        try:
            await asyncio.wait_for(ev.wait(), min(left, 5))
        except asyncio.TimeoutError:
            pass


@app.post("/v1/node/device/result")
async def node_device_result(request: Request, n: dict = Depends(_node)):
    """助手交回一步的结果。body: {op, status: done | failed | rejected, result}。"""
    body = await request.json()
    o = row("SELECT o.* FROM device_ops o JOIN device_sessions x ON x.id=o.session_id WHERE o.id=? AND x.node_id=?", (s(body.get("op"), 64), n["id"]))
    if not o:
        fail(404, "没有这一步")
    if o["status"] in FINAL:
        return ok()
    status = body.get("status") if body.get("status") in ("done", "failed", "rejected") else "failed"
    res = body.get("result") if isinstance(body.get("result"), dict) else {}
    import json
    masks = variables(row("SELECT * FROM device_sessions WHERE id=?", (o["session_id"],)))[1]
    if masks:
        res = _mask(res, sorted(set(masks), key=len, reverse=True))      # 助手已经打过码；平台再打一遍，不依赖助手
    if isinstance(res.get("tree"), dict) and isinstance(res["tree"].get("elements"), list):
        sess = row("SELECT app_id FROM device_sessions WHERE id=?", (o["session_id"],))
        wins, note = own_windows(res["tree"], sess["app_id"])
        if note["foreign"] or note["keyboard"]:          # 旧助手（1.5.0）会把输入法、还没退场的上一个应用的界面一起传上来：不保存
            res = {**res, "tree": {"elements": [{"c": wins}]} if wins else None, **({"keyboard": True} if note["keyboard"] else {}),
                   **({"tree_note": f"读到的是别的应用的界面（{'、'.join(note['foreign'][:3])}），没有保存"} if note["foreign"] and not wins else {})}
    if len(json.dumps(res.get("tree"), ensure_ascii=False)) > MAX_TREE:
        res = {**res, "tree": None, "tree_note": "界面结构太大，没有保存"}
    ms = (res.get("ms") or {}).get("total") if isinstance(res.get("ms"), dict) else 0
    db.execute("UPDATE device_ops SET status=?, result=?, ms=?, finished_at=? WHERE id=?", (status, res, int(ms or 0), now(), o["id"]))
    db.execute("UPDATE device_sessions SET node_seen_at=? WHERE id=?", (now(), o["session_id"]))
    _fire(_done, o["id"])
    return ok()


@app.post("/v1/node/device/screen")
async def node_device_screen(request: Request, session: str = "", op: str = "", n: dict = Depends(_node)):
    """助手传上来一张画面（原始图片）。只留最新的一张，会话结束就删。"""
    x = _node_session(n, session)
    if not x or x["status"] not in OPEN:
        fail(404, "没有这个会话")
    raw = await request.body()
    mime = "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg" if raw[:2] == b"\xff\xd8" else ""
    if not mime or len(raw) > MAX_SCREEN:
        fail(400, "画面不是 PNG / JPEG，或者太大")
    os.makedirs(SCREEN_DIR, exist_ok=True)
    tmp = _screen_path(x["id"]) + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(raw)
    os.replace(tmp, _screen_path(x["id"]))
    seq = int(((x["info"] or {}).get("screen") or {}).get("seq") or 0) + 1
    scr = {"seq": seq, "at": now(), "mime": mime, "bytes": len(raw), "op": s(op, 64)}
    db.execute("UPDATE device_sessions SET info = info || ? WHERE id=?", ({"screen": scr}, x["id"]))
    return ok(scr)


def cleanup_files() -> None:
    """启动时：删掉已经结束的会话留下的画面（正常在结束那一刻就删了，这里兜底）。还开着的会话的画面留着。"""
    try:
        names = os.listdir(SCREEN_DIR)
    except OSError:
        return
    alive = {x["id"] for x in rows("SELECT id FROM device_sessions WHERE status IN ('starting','ready')")}
    for name in names:
        if name.rsplit(".", 1)[0] not in alive:
            try:
                os.remove(os.path.join(SCREEN_DIR, name))
            except OSError:
                pass
