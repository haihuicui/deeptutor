"""App automation on a real phone / emulator, through App 自动化's device sessions.

Ported from the 但问智测 ``mobile-e2e`` skill script (``mobile``). In DeepTutor it is
not run in a sandbox: :mod:`deeptutor.services.appauto.agent.runner` executes it in a
worker thread for the chat agent's ``mobile`` tool, with a fresh copy of this module's
globals per call (API / TOKEN / CHAT / WS are set by the runner; ``print`` is captured).

Commands (the tool's ``command`` argument):
    devices | open [--device ID|serial|name] [--app PACKAGE] [--project NAME] | look
    tap id=… | text=… [index=N] [--long] | input id=… TEXT [--clear] | key back|enter|backspace|tab|hide_keyboard
    swipe up|down|left|right | launch [--clear] | wait id=…|text=… [--gone] [--timeout 10] | do - | close
    check [flows…] [--times 1] [--keep-going] | recheck TC-007 recheck/TC-007.yaml
    save --name NAME [--message TEXT] [--partial] [--unverified REASON] [--replace]
    run [--cases TC-001,TC-002] [--wait 900] | result [N] | pull --name NAME | pull --list | spec | status

Files live in the conversation's workspace: mobile/app.json, mobile/flows/*.yaml,
mobile/subflows/*.yaml, specs/cases.json, specs/map.json (written with the ``mobile_file`` tool).
"""
import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request

API = ""                       # set by the runner: http://127.0.0.1:<backend>/api/appauto
TOKEN = ""                     # set by the runner: a short-lived agent token of the chat user
CHAT = ""                      # set by the runner: the chat session id
STDIN = ""                     # set by the runner: the text for `do -`
WS = "/nonexistent"            # set by the runner: the conversation's workspace
MOBILE = os.path.join(WS, "mobile")
STATE = os.path.join(MOBILE, ".session.json")
CHECKED = os.path.join(MOBILE, ".checked.json")
RESULTS = os.path.join(WS, "e2e", "results")
RANGE_APP = "chat.huice.shop"
MAX_CHARS = 9000
NEED = 1                       # passes a flow needs before it may be stored (the full run executes every flow again)
BUDGET = 40                    # device steps for exploring before the scripts are written
HINT_AT = (6, 12)               # by-hand steps after which the script reminds that flows are checked with `check`, not by hand
STAGE_EVERY = float(os.environ.get("MOBILE_STAGE_EVERY", "180"))      # seconds between two automatic stage saves after `check`
STUCK = 2                      # the same action without any effect this many times: the next try is refused


class Stop(Exception):
    pass


def call(method, path, *, query=None, body=None, timeout=120, raw=False):
    if not API or not TOKEN:
        raise Stop("App 自动化的接口地址或令牌没有准备好（服务端配置问题），请告诉管理员。")
    url = f"{API}/v1{path}"
    if query:
        url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v not in (None, "")})
    headers = {"Authorization": f"Bearer {TOKEN}", "User-Agent": "deeptutor-agent/1.0 (mobile-e2e)"}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=headers), timeout=timeout) as resp:
            blob = resp.read()
            return blob if raw else json.loads(blob).get("data")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            text = json.loads(text).get("message") or text
        except (ValueError, AttributeError):
            pass
        raise Stop(f"平台返回 {e.code}：{text[:1200]}")
    except (urllib.error.URLError, OSError) as e:
        raise Stop(f"连不上平台 {API}：{e}")


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def dump(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=1)


def show(text):
    text = str(text)
    print(text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + f"\n……（输出太长，截掉了 {len(text) - MAX_CHARS} 个字符）")


# --------------------------------------------------------------------------- 会话
def devices():
    return call("GET", "/devices") or []


def pick_device(want):
    items = [d for d in devices() if d.get("platform", "android") == "android"]
    usable = [d for d in items if d.get("session_ready")]
    if want:
        hit = [d for d in items if want in (d["id"], d["serial"]) or want.lower() in (d.get("label") or "").lower() or want.lower() == (d.get("node_name") or "").lower()]
        hit = [d for d in hit if d.get("session_ready")] or hit
        if not hit:
            raise Stop(f"没有找到设备「{want}」。用 `mobile devices` 看有哪些设备。")
        d = hit[0]
        if not d.get("session_ready"):
            raise Stop(f"设备 {d['label']}（{d['node_name']}）现在不能操作：{d.get('session_blocked')}。把这个原因告诉用户，由用户处理。")
        return d
    if not usable:
        why = "；".join(f"{d['label']}（{d['node_name']}）：{d.get('session_blocked')}" for d in items[:5])
        raise Stop("没有可以操作的设备。" + (why if items else "这个空间还没有接入手机或模拟器：请用户到「设备与节点」页点「接入我的电脑」，并接上手机或启动模拟器。"))
    free = [d for d in usable if not d.get("session") and not d.get("run")]
    if len(free or usable) > 1:
        raise Stop("有多台设备可以用，请问用户用哪一台，然后加 --device：\n" + "\n".join(f"  {d['serial']}  {d['label']}  在「{d['node_name']}」上" for d in (free or usable)))
    return (free or usable)[0]


def session(must=True):
    st = load(STATE) or {}
    if st.get("id"):
        try:
            x = call("GET", f"/device-sessions/{st['id']}")
        except Stop:
            x = None
        if x and x["status"] in ("starting", "ready"):
            take_over(x)
            return wait_ready(x)
        if must and st.get("device_id") and st.get("app_id"):       # 闲置 5 分钟或开满 60 分钟会自动结束：接着用同一台设备重新开
            why = (x or {}).get("close_reason") or (x or {}).get("error") or "已经结束"
            print(f"（上一个设备会话{why}，重新开一个，约 15 秒）", flush=True)
            return open_session(st["device_id"], st["app_id"], st.get("project_id", ""))
    if must:
        raise Stop("还没有开设备会话。先执行 `mobile open`。")
    return None


def wait_ready(x):
    end = time.time() + 150
    while x["status"] == "starting" and time.time() < end:
        time.sleep(2)
        x = call("GET", f"/device-sessions/{x['id']}")
    if x["status"] != "ready":
        raise Stop("设备会话没有启动起来：" + (x.get("error") or x.get("close_reason") or (x.get("info") or {}).get("step") or "等了 150 秒还没有就绪") + "。把这个原因告诉用户。")
    return x


def take_over(x):
    """The session was opened by another conversation: tell the platform that this one drives it now.
    Whatever that conversation left running (a `check` that outlived its turn) is refused from here on."""
    if not CHAT or (x.get("info") or {}).get("chat") in ("", None, CHAT):
        return
    try:
        r = call("POST", f"/device-sessions/{x['id']}/attach", body={"chat": CHAT})
    except Stop:
        return                      # an older platform does not know this call
    print("（这个会话是另一个对话开的，现在由这边接手" + (f"；它还没做的 {r['dropped']} 步已经作废" if r.get("dropped") else "") + "。）")


def open_session(device_id, app_id, project_id=""):
    try:
        x = call("POST", "/device-sessions", body={"device_id": device_id, "app_id": app_id, "project_id": project_id, "chat": CHAT})
    except Stop as exc:
        cur = next((d.get("session") for d in devices() if d["id"] == device_id and d.get("session")), None)
        if not cur or cur.get("app_id") != app_id:
            raise
        print(f"（这台设备上已经有一个操作 {app_id} 的会话开着，接着用它）")
        x = call("GET", f"/device-sessions/{cur['id']}")
        if not x:
            raise exc
        take_over(x)
    old = load(STATE) or {}
    dump(STATE, {"id": x["id"], "device_id": device_id, "app_id": app_id, "project_id": project_id, "ops": old.get("ops", 0), "checked": old.get("checked", False), "stuck": old.get("stuck") or {}})
    return wait_ready(x)


def action_key(body):
    """What this step acts on (to notice the same action being repeated without effect). Empty for read-only steps."""
    if body.get("op") == "flow":
        acts = re.findall(r"^\s*-\s*((?:tapOn|longPressOn|doubleTapOn|inputText|pressKey|swipe|back|scroll)\b.*(?:\n\s{4,}.*)*)", body.get("yaml") or "", re.M)
        if not acts:
            return ""
        m = re.search(r"\bid:\s*[\"']?([\w.:/-]+)", acts[-1]) or re.search(r"(?:text:|^\w+:)\s*[\"']?([^\"'{}\n]+)", acts[-1])
        verb = {"tapOn": "tap", "longPressOn": "tap", "doubleTapOn": "tap", "inputText": "input", "pressKey": "key"}.get(acts[-1].split(":", 1)[0].strip(), acts[-1].split(":", 1)[0].strip())
        return (verb + " " + (m.group(1).strip() if m else acts[-1]))[:120]
    if body.get("op") in ("inspect", "screenshot", "launch", "wait", "assert"):
        return ""
    tgt = body.get("target") or body
    return f"{body.get('op')} {tgt.get('id') or tgt.get('text') or tgt.get('point') or body.get('key') or body.get('direction') or ''}"[:120]


STUCK_MSG = ("同一个操作（{key}）已经连续 {n} 次没有任何效果：做完以后界面和之前完全一样。{more}"
             "把它记进页面地图的 notes。需求里说它应该有反应的话，这是一个候选缺陷：照常为它写用例和断言（让它在回归里失败），之后用 recheck 复核；现在去做别的。")


def op(sess, body, timeout=180, quiet=False, track=True):
    """One step. Returns the op (status, result incl. outline)."""
    st = load(STATE) or {}
    key = action_key(body) if track else ""
    if key and (st.get("stuck") or {}).get(key, 0) >= STUCK:
        raise Stop(STUCK_MSG.format(key=key, n=st["stuck"][key], more="不再执行它，也不要换一种写法再试同一个控件。"))
    o = call("POST", f"/device-sessions/{sess['id']}/ops", body={**body, "view": "outline", "shot": "after", "wait": 45, "chat": CHAT}, timeout=90)
    end = time.time() + timeout
    while o["status"] in ("queued", "sent") and time.time() < end:
        o = call("GET", f"/device-sessions/{sess['id']}/ops/{o['id']}", query={"wait": 45, "view": "outline"}, timeout=90)
    if o["status"] in ("queued", "sent"):
        raise Stop(f"这一步等了 {timeout} 秒还没有做完。用 `mobile status` 看会话是否还在；所在电脑可能断线了。")
    if not quiet:
        report(o)
    if track:
        res = o.get("result") or {}
        text = (res.get("outline") or {}).get("text") or ("left " + str(res.get("foreground")) if res.get("left_app") else "")
        seen = hashlib.sha1(text.encode()).hexdigest()[:12] if text else ""
        st = load(STATE) or {}
        stuck = st.get("stuck") or {}
        if key and seen and o["status"] != "rejected":
            if seen == st.get("seen"):
                stuck[key] = stuck.get(key, 0) + 1
                print("（做完以后界面和之前完全一样：这个操作在这里没有效果。）" if stuck[key] == 1 else
                      "注意：" + STUCK_MSG.format(key=key, n=stuck[key], more="不要换一种写法再试同一个控件——再试会被拒绝。"))
            else:
                stuck.pop(key, None)
        used = st.get("ops", 0) + 1
        dump(STATE, {**st, "seen": seen or st.get("seen", ""), "stuck": stuck, "ops": used})
        if not st.get("checked") and used in HINT_AT:
            print(f"（已经手工操作了 {used} 次。只测一两个功能时，不用把每个场景先手工走一遍：把用例直接写成流程脚本，"
                  "用 `mobile check --keep-going flows/…` 一次跑完——一条流程 30 – 45 秒，失败的那条会带回当时的界面。）")
        elif not st.get("checked") and used in (BUDGET - 10, BUDGET - 5):
            print(f"（探索已经用了 {used} 步，预算 {BUDGET} 步：还没看的页面挑最重要的看，看完就写页面地图和用例。）")
        elif not st.get("checked") and used >= BUDGET and used % 5 == 0:
            print(f"注意：探索预算 {BUDGET} 步已经用完（现在 {used} 步）。不要再探索：把页面地图写完，设计用例，写流程脚本。脚本写得对不对用 `mobile check` 验证，不是靠继续手工试。")
    return o


def report(o, label=""):
    res = o.get("result") or {}
    ms = (res.get("ms") or {}).get("total") or o.get("ms") or 0
    head = {"done": "完成", "failed": "没有成功", "rejected": "被拦下", "canceled": "已取消"}.get(o["status"], o["status"])
    print(f"[{label or o['op']}] {head}（{ms / 1000:.1f} 秒）")
    if o["status"] != "done":
        print("原因：" + str(res.get("error") or res.get("tree_error") or "（没有给出原因）")[:1200])
    if res.get("left_app"):
        print(f"这一步之后前台变成了 {res.get('foreground')}，不是被测应用：别的应用的界面不读也不操作。用 `mobile key back` 或 `mobile launch` 回到被测应用。")
    elif res.get("outline"):
        show(res["outline"]["text"])
    elif res.get("tree_error") and o["status"] == "done":
        print("界面没有读到：" + res["tree_error"] + "。等一两秒后 `mobile look`。")


def selector(tokens):
    sel, rest = {}, []
    for t in tokens:
        m = re.match(r"^(id|text|index|point)=(.*)$", t, re.S)
        if m and (m.group(1) != "text" or not rest):
            sel[m.group(1)] = int(m.group(2)) if m.group(1) == "index" and m.group(2).isdigit() else m.group(2)
        else:
            rest.append(t)
    if not any(k in sel for k in ("id", "text", "point")):
        raise Stop("要说明操作哪个控件：id=控件标识（优先）、text=界面上的文字，或 point=x,y（最后的办法）。照 `look` 输出里每一行给出的写法抄。")
    return sel, rest


# --------------------------------------------------------------------------- 命令：看和操作
def cmd_devices(args):
    items = devices()
    if not items:
        print("这个空间还没有接入任何设备。请用户到平台「设备与节点」页点「接入我的电脑」，按向导装好助手，再接上手机或启动模拟器。")
        return
    for d in items:
        state = "可以操作" if d.get("session_ready") else "不能操作：" + (d.get("session_blocked") or "")
        if d.get("session"):
            state += f"；{d['session']['by']} 正在上面操作 {d['session']['app_id']}"
        if d.get("run"):
            state += f"；正在执行任务 #{d['run']['seq']}"
        print(f"- {d['serial']}  {d['label']}  Android {d.get('os_version') or '?'}  {'模拟器' if d.get('emulator') else '真机'}  在「{d['node_name']}」上  → {state}")
    print(f"\n练手用的靶场应用「但问商城」（{RANGE_APP}）在任何一台上都能直接用：开会话时没装会自动装上。测别的应用需要它的包名，且已经装在设备上。")


def cmd_open(args):
    app = args.app or (load(os.path.join(MOBILE, "app.json")) or {}).get("appId") or RANGE_APP
    pid = project_id(args.project, quiet=True) if args.project else (load(STATE) or {}).get("project_id", "")
    cur = session(must=False)
    if cur and cur["app_id"] == app:
        print(f"设备会话已经开着（{cur['serial']}，应用 {app}）。")
    else:
        if cur:
            call("POST", f"/device-sessions/{cur['id']}/close")
        d = pick_device(args.device)
        print(f"正在 {d['label']}（{d['node_name']}）上开设备会话，应用 {app}，约 15 秒……", flush=True)
        cur = open_session(d["id"], app, pid)
        info = cur.get("info") or {}
        print(f"就绪：Maestro {info.get('maestro')}，应用版本 {info.get('app_version')}。用户可以在平台「设备与节点」里点这台设备的「操作」看实时画面，也可以随时在那里结束会话。")
    if not os.path.exists(os.path.join(MOBILE, "app.json")):
        dump(os.path.join(MOBILE, "app.json"), {"appId": app})
    op(cur, {"op": "launch"})


def cmd_look(args):
    op(session(), {"op": "inspect"})


def cmd_tap(args):
    sel, _ = selector(args.target)
    op(session(), {"op": "tap", **sel, **({"how": "long"} if args.long else {})})


def cmd_input(args):
    sel, rest = selector(args.target) if any(re.match(r"^(id|text|point)=", t) for t in args.target) else ({}, args.target)
    if len(rest) != 1:
        raise Stop("写成：mobile input id=控件标识 \"要输入的文字\"（文字里有空格要加引号）。只给文字、不给控件时输入到当前有焦点的输入框。")
    body = {"op": "input", "text": rest[0], "clear": args.clear, "hide_keyboard": not args.keep_keyboard}
    if sel:
        body["target"] = sel
    op(session(), body)


def cmd_key(args):
    op(session(), {"op": "key", "key": args.key})


def cmd_swipe(args):
    op(session(), {"op": "swipe", "direction": args.direction})


def cmd_launch(args):
    op(session(), {"op": "launch", "clear": args.clear})


def cmd_wait(args):
    sel, _ = selector(args.target)
    op(session(), {"op": "wait", **sel, "not": args.gone, "timeout_ms": int(args.timeout * 1000)})


def cmd_close(args):
    st = load(STATE) or {}
    if st.get("id"):
        try:
            x = call("POST", f"/device-sessions/{st['id']}/close")
            print(f"设备会话已结束（共 {x.get('op_count', 0)} 步）。")
        except Stop as exc:
            print(f"结束会话时：{exc}")
        dump(STATE, {**st, "id": ""})
    else:
        print("没有开着的设备会话。")


def cmd_status(args):
    st = load(STATE) or {}
    x = None
    if st.get("id"):
        try:
            x = call("GET", f"/device-sessions/{st['id']}")
        except Stop:
            pass
    if x:
        print(f"设备会话：{x['status']}，设备 {x['serial']}，应用 {x['app_id']}，已做 {x['op_count']} 步" + (f"，结束原因：{x.get('close_reason') or x.get('error')}" if x["status"] not in ("starting", "ready") else "（闲置 5 分钟自动结束，下一条命令会自动重开）"))
    else:
        print("设备会话：没有")
    checked = load(CHECKED) or {}
    flows = flow_files()
    if flows:
        print(f"流程脚本 {len(flows)} 个：")
        for f in flows:
            c = checked.get(rel(f)) or {}
            ok_now = c.get("sha") == flow_sha(f)
            print(f"  {rel(f)}  " + (f"已跑通 {c.get('passes', 0)} 次" if ok_now and c.get("passes") else "改过之后还没跑通" if c else "还没在设备上跑过"))
    p = load(os.path.join(MOBILE, ".project.json")) or {}
    if p.get("id"):
        print(f"测试项目：{p.get('name')}，第 {p.get('version')} 版（已经恢复到这个对话里）")
    show_progress()
    list_projects(p.get("id") or "")


def list_projects(current=""):
    """测试项目里已经有哪些移动端工程。有同一个 App 的就先 pull，在它的基础上做；不要另写一套再按同名入库（平台会拒绝）。"""
    try:
        items = projects()
    except Stop as e:
        print(f"测试项目：读不到（{e}）")
        return
    others = [x for x in items if x.get("id") != current]
    if not items:
        print("测试项目里还没有移动端工程：这是第一次测，写完跑通后 `mobile save --name \"应用名\"`。")
    elif others:
        print("测试项目里已有的移动端工程（是同一个 App 就先恢复再做，不要重写一套）：")
        for x in others[:20]:
            print(f"  「{x.get('name')}」第 {x.get('latest_seq') or 0} 版  →  mobile pull --name \"{x.get('name')}\"")


# --------------------------------------------------------------------------- 流程脚本
def inside(path):
    root = os.path.abspath(WS)
    return os.path.abspath(path).startswith(root + os.sep)


def rel(path):
    return os.path.relpath(os.path.abspath(path), WS).replace(os.sep, "/")


def flow_files():
    out = []
    base = os.path.join(MOBILE, "flows")
    for cur, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        out += [os.path.join(cur, f) for f in sorted(files) if f.endswith((".yaml", ".yml")) and not f.startswith("_")]
    return out


def yaml_files():
    """Every YAML under mobile/: sent along so the platform can expand runFlow references (the helper never reads files)."""
    out = {}
    for cur, dirs, files in os.walk(MOBILE):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("results", "node_modules")]
        for f in files:
            if f.endswith((".yaml", ".yml")):
                full = os.path.join(cur, f)
                if os.path.getsize(full) <= 20000:
                    out[rel(full)] = open(full, encoding="utf-8").read()
    return out


def flow_sha(path):
    """Changes when the flow or any subflow changes."""
    files = yaml_files()
    own = rel(path)
    subs = "".join(f"{k}\n{v}\n" for k, v in sorted(files.items()) if "/flows/" not in "/" + k and "/recheck/" not in "/" + k)
    return hashlib.sha1((files.get(own, "") + "\n--\n" + subs).encode()).hexdigest()[:16]


def resolve_flow(name):
    name = re.sub(r"^/?workspace/", "", str(name).strip())
    for cand in (os.path.join(WS, name), os.path.join(MOBILE, name), os.path.join(MOBILE, "flows", name)):
        full = os.path.abspath(cand)
        if inside(full) and os.path.isfile(full):
            return full
    hit = [f for f in flow_files() if name in os.path.basename(f)]
    if len(hit) == 1:
        return hit[0]
    raise Stop(f"没有找到流程文件 {name}。流程放在 mobile/flows/ 下（用 mobile_file 写）。" + (f"名字里带这个词的有：{'、'.join(os.path.basename(h) for h in hit)}" if hit else ""))


def pin_failure(o):
    """Which command failed, judged from Maestro's message. Returns (number, command text) only when exactly one
    command of the flow can be meant; otherwise None and the caller replays the flow in pieces."""
    hits, items = suspects(o)
    return (hits[0] + 1, items[hits[0]].strip()) if len(hits) == 1 else None


def suspects(o):
    """The commands (0-based) that Maestro's message can be about, and the flow's top-level commands as text."""
    msg = str((o.get("result") or {}).get("error") or "")
    a = re.search(r'Assertion is false: (?:id: (\S+)|"(.*)") is (not )?visible', msg)
    e = re.search(r"Element not found: (Id|Text) matching regex: (.+?)\s*$", msg, re.M)
    if not a and not e:
        return [], []
    by_id = bool(a.group(1)) if a else e.group(1) == "Id"
    target = (a.group(1) or a.group(2)) if a else e.group(2)
    if not target:
        return [], []
    items = [t for t in re.split(r"(?m)^(?=- )", (o.get("yaml") or "").split("---\n", 1)[-1]) if t.strip()]
    hits = []
    for i, t in enumerate(items):
        verb = t[2:].split(":", 1)[0].strip()
        part = t.split("commands:", 1)[1] if verb == "runFlow" and "commands:" in t else "" if verb == "runFlow" else t
        if not (re.search(r"\bid:\s*[\"']?" + re.escape(target) + r"[\"']?\s*$", part, re.M) if by_id else target in part):
            continue
        if verb == "runFlow":
            hits.append(i)
        elif a and a.group(3):
            if verb == "assertNotVisible" or (verb == "extendedWaitUntil" and "notVisible:" in t):
                hits.append(i)
        elif a:
            if verb == "assertVisible" or (verb == "extendedWaitUntil" and "notVisible:" not in t):
                hits.append(i)
        elif not verb.startswith("assert") and verb != "extendedWaitUntil":
            hits.append(i)
    return hits, items


def never_came_up(o):
    """The flow began with launchApp and the app's screen never appeared (Android says the app is in front, the screen is not
    its screen). No command after the launch can have worked: this is not a script error."""
    res = o.get("result") or {}
    return bool(res.get("tree_error")) and not res.get("left_app") and not res.get("outline") and bool((o.get("args") or {}).get("launch"))


def run_flow(sess, text, path, label, locate=True, adhoc=False):
    """Run a whole flow as one step. On failure, find the failing command by running the commands one by one."""
    files = yaml_files()
    body = {"op": "flow", "yaml": text, "files": files, "path": path}
    o = op(sess, body, timeout=600, quiet=True, track=adhoc)
    total = (o.get("args") or {}).get("commands") or 0
    if o["status"] == "done":
        return True, o, total
    if o["status"] == "failed" and never_came_up(o):
        if not (o.get("result") or {}).get("relaunched"):          # an older helper does not start the app again by itself
            print(f"[{label}] 应用没有启动起来（设备的问题，不是脚本的问题），再执行一次……", flush=True)
            o = op(sess, body, timeout=600, quiet=True, track=adhoc)
            if o["status"] == "done":
                return True, o, total
        if never_came_up(o):
            print(f"[{label}] 应用两次都没有启动起来：屏幕上一直不是被测应用的界面。这不是脚本的问题，不要改脚本。"
                  "先 `mobile launch` 确认应用能打开，再 check 这一条；还是不行就停下来告诉用户设备上应用起不来。")
            return False, o, total
    res = o.get("result") or {}
    print(f"[{label}] 没有通过。Maestro 的说法：" + str(res.get("error") or "（没有给出原因）")[:900])
    if o["status"] == "rejected" or not locate or total < 2 or total > 60:
        report(o, label)
        return False, o, total
    hit = pin_failure(o)
    if hit:                                   # Maestro's message names one command: no need to replay the flow step by step
        print(f"没有通过的是第 {hit[0]} 条命令（共 {total} 条）：\n" + "\n".join("    " + ln for ln in hit[1].splitlines()))
        print("失败时的界面（照这个改脚本）：")
        report(o, f"第 {hit[0]} 条")
        return False, o, total
    cand, _items = suspects(o)
    cuts = sorted({0, total} | {c for c in cand if 0 <= c < total} | {c + 1 for c in cand if 0 <= c < total}) if len(cand) > 1 else list(range(total + 1))
    if len(cand) > 1:           # the message fits several commands: replay in pieces that end at each of them, not one by one
        print(f"报错对得上流程里的 {len(cand)} 条命令（第 {'、'.join(str(c + 1) for c in cand)} 条）。分 {len(cuts) - 1} 段执行来确定是哪一条……", flush=True)
    else:
        print(f"从报错看不出是哪一条命令。逐条执行来找（共 {total} 条）……", flush=True)
    for lo, hi in zip(cuts, cuts[1:]):
        step = op(sess, {**body, "slice": [lo, hi], "inspect": True}, timeout=600 if hi - lo > 1 else 240, quiet=True, track=False)
        if step["status"] != "done":
            name = f"第 {lo + 1} 条" if hi - lo == 1 else f"第 {lo + 1} – {hi} 条"
            print(f"{name}命令没有通过：\n" + "\n".join("    " + ln for ln in (step.get("yaml") or "").split("---\n", 1)[-1].strip().splitlines()))
            print("原因：" + str((step.get("result") or {}).get("error") or "")[:900])
            print("这一段执行后的界面（照这个改脚本）：")
            report(step, name)
            return False, step, total
    print("逐条执行时全部通过了，但整段执行失败：多半是时机问题（上一步的结果还没出来就做了下一步）。在出问题的地方加 `extendedWaitUntil` 等某个控件出现，不要加固定的等待。")
    return False, o, total


def cmd_do(args):
    if args.file == "-":
        text, path = STDIN, "mobile/flows/_adhoc.yaml"
        if not text.strip():
            raise Stop("`do -` 要把几条 Maestro 命令（YAML 列表）放在 mobile 工具的 stdin 参数里。")
    else:
        full = resolve_flow(args.file)
        text, path = open(full, encoding="utf-8").read(), rel(full)
    ok_, o, _ = run_flow(session(), text, path, "do", locate=False, adhoc=True)
    if ok_:
        report(o, "do")


def cmd_check(args):
    sess = session()
    dump(STATE, {**(load(STATE) or {}), "checked": True})          # 进入写脚本阶段：不再按探索预算提醒
    checked = load(CHECKED) or {}
    names = args.flows or [rel(f) for f in flow_files()]
    if not names:
        raise Stop("mobile/flows/ 下还没有流程脚本（用 mobile_file 写）。")
    good, bad, dead, t0 = [], [], [], time.time()
    for name in names:
        path = resolve_flow(name)
        text = open(path, encoding="utf-8").read()
        if not re.search(r"^\s*-\s*launchApp", text.split("\n---", 1)[-1], re.M):
            print(f"[{rel(path)}] 注意：这条流程没有 launchApp。每条流程都要从 `- launchApp: {{clearState: true}}` 开始，不依赖上一条留下的状态。")
        passes = 0
        for n in range(args.times):
            ok_, o, total = run_flow(sess, text, rel(path), f"{os.path.basename(path)} 第 {n + 1} 次")
            if not ok_:
                if never_came_up(o):
                    dead.append(os.path.basename(path))
                break
            passes += 1
            print(f"[{os.path.basename(path)}] 第 {n + 1} 次通过（{total} 条命令，{((o.get('result') or {}).get('ms') or {}).get('total', 0) / 1000:.1f} 秒）", flush=True)
        checked[rel(path)] = {"sha": flow_sha(path), "passes": passes, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        dump(CHECKED, checked)
        (good if passes >= args.times else bad).append(os.path.basename(path))
        if passes < args.times and not args.keep_going:
            break
    print(f"\n跑通 {len(good)} 条" + (f"；没跑通：{'、'.join(bad)}" if bad else "") + (f"；还有 {len(names) - len(good) - len(bad)} 条没有跑（前面的没过就先停下了，加 --keep-going 可以继续）" if len(good) + len(bad) < len(names) else ""))
    print(f"这次 check 用了 {int(time.time() - t0)} 秒。" + ("全部跑通：`mobile save` 入库，然后把结果告诉用户。" if good and not bad and len(good) == len(names) else ""))
    if good:
        stage_save()
    if dead:
        print(f"其中 {'、'.join(dead)} 是应用没有启动起来，脚本不用改：直接再 check 这{'几' if len(dead) > 1 else '一'}条。")
    if len(bad) > len(dead):
        print("没跑通的：看上面失败那一条前后的界面，改脚本，再 check。同一条最多改 3 轮；还不行就停下来把情况告诉用户，不要硬凑（不要删断言、不要改成只检查页面打开了）。")


def cmd_recheck(args):
    """A defect is confirmed when a flow that asserts the WRONG behaviour passes from a clean start, twice."""
    sess = session()
    path = resolve_flow(args.flow)
    text = open(path, encoding="utf-8").read()
    body = text.split("\n---", 1)[-1]
    asserts = len(re.findall(r"^\s*-\s*(assertVisible|assertNotVisible|extendedWaitUntil)\b", body, re.M))
    rec = {"tool": "mobile", "case_id": args.case, "flow": rel(path), "expects_total": asserts, "expects_held": 0, "verdict": "inconclusive", "steps": [],
           "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if not re.search(r"^\s*-\s*launchApp:\s*(\{[^}]*clearState:\s*true|\s*$)", body, re.M) or "clearState: true" not in body:
        rec["reason"] = "复核流程必须从 `- launchApp: {clearState: true}` 开始（全新的应用状态）"
    elif not asserts:
        rec["reason"] = "复核流程里没有断言：要用 assertVisible / assertNotVisible 写出「错误的表现确实出现了」"
    else:
        passes = 0
        for n in range(2):
            ok_, o, _ = run_flow(sess, text, rel(path), f"复核第 {n + 1} 次", locate=n == 0)
            if not ok_:
                break
            passes += 1
        if passes == 2:
            rec.update(verdict="reproduced", expects_held=asserts,
                       steps=[{"cmd": "expect", "step": ln.strip()[2:].split(":", 1)[0], "expect": {"actual": ln.strip()[2:].split(":", 1)[-1].strip() + " 成立"}}
                              for ln in body.splitlines() if re.match(r"^\s*-\s*(assertVisible|assertNotVisible)\b", ln)][:8])
        else:
            rec.update(verdict="not_reproduced", reason="按复核流程操作，断言的「错误表现」没有出现（或没有稳定出现）")
        rec["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    dump(os.path.join(RESULTS, "recheck", f"{args.case}.json"), rec)
    print({"reproduced": f"已复核：{args.case} 的问题在全新状态下连续 2 次复现（{asserts} 条断言成立）。可以在 triage.json 里记为 product_defect。",
           "not_reproduced": f"没有复现：{args.case} 不能记为产品缺陷。重新判断是脚本问题还是环境问题。",
           "inconclusive": f"复核没有做：{rec.get('reason', '')}"}[rec["verdict"]])


# --------------------------------------------------------------------------- 测试项目和执行
def stage_save():
    """check 跑通了流程之后自动存一版阶段成果（1.1.0）。这一轮对话中途被停掉，跑通的流程和用例也已经在测试项目里。
    出任何问题都不影响 check 本身；工程还没有名字（从没入过库）时只提示一句。"""
    st = load(STATE) or {}
    if time.time() - float(st.get("stage_at") or 0) < STAGE_EVERY:
        return
    name = (load(os.path.join(MOBILE, ".project.json")) or {}).get("name")
    if not name:
        print("已经有流程跑通了，但还没有入库。现在先存一版阶段成果（对话中断也不会丢）：mobile save --partial --name \"工程名\"；之后每次 check 跑通会自动存。")
        return
    try:
        cmd_save(argparse.Namespace(name="", message="", unverified="", replace=False, partial=True))
    except Stop as e:
        print(f"（阶段保存没有成功，不影响继续：{str(e)[:300]}）")
    except Exception as e:  # noqa: BLE001
        print(f"（阶段保存没有成功，不影响继续：{type(e).__name__}）")


def show_progress():
    """这个对话之前在平台上留下了什么（做到一半被停掉后接着做时看）。"""
    if not CHAT:
        return
    try:
        g = call("GET", f"/sessions/{CHAT}/progress")
    except Exception:  # noqa: BLE001  老版本平台没有这个接口
        return
    if g and not g.get("empty"):
        print("这个对话已经留下的：\n" + g.get("text", ""))


def projects():
    lst = call("GET", "/projects", query={"kind": "mobile", "page_size": 200}) or []
    items = lst.get("items", []) if isinstance(lst, dict) else lst
    return [p for p in items if p.get("kind") == "mobile" and p.get("status") != "archived"]


def project_id(name="", quiet=False):
    if name and re.fullmatch(r"[0-9a-f]{32}", name):
        return name
    saved = load(os.path.join(MOBILE, ".project.json")) or {}
    if not name and saved.get("id"):
        return saved["id"]
    items = projects()
    hit = [p for p in items if name and name.lower() == str(p.get("name", "")).lower()] or [p for p in items if name and name.lower() in str(p.get("name", "")).lower()]
    if len(hit) == 1:
        return hit[0]["id"]
    if quiet:
        return ""
    if not name and len(items) == 1:
        return items[0]["id"]
    raise Stop(("没有找到" if not hit else "有多个") + f"移动端工程{'「' + name + '」' if name else ''}。现有：" + ("、".join(p["name"] for p in items[:20]) or "（还没有）") + "。先用 `mobile save --name 工程名` 入库。")


def cmd_save(args):
    flows = flow_files()
    if not flows:
        raise Stop("mobile/flows/ 下没有流程脚本，没有可以入库的东西。")
    checked = load(CHECKED) or {}
    unchecked = [rel(f) for f in flows if not ((checked.get(rel(f)) or {}).get("sha") == flow_sha(f) and (checked.get(rel(f)) or {}).get("passes", 0) >= NEED)]
    partial = bool(getattr(args, "partial", False))          # 阶段保存：还没全部跑通，先把已有的存一版（对话中断也不丢）
    if unchecked and not args.unverified and not partial:
        raise Stop(f"这些流程还没有在设备上跑通（或者跑通之后又改过），不能入库：\n  " + "\n  ".join(unchecked) + f"\n先 `mobile check`。确实跑不通、用户又同意先入库的，加 --unverified \"原因\"（原因会写进版本说明）。")
    cases = load(os.path.join(WS, "specs", "cases.json")) or {}
    ids = {c.get("id") for c in cases.get("cases") or []}
    notes = []
    coords = [rel(f) for f in flows if re.search(r"^\s*(-\s*)?(point|tapOn:\s*\{?\s*point)\s*:", open(f, encoding="utf-8").read(), re.M)]
    if coords:
        notes.append("用了坐标的流程（换机型会失效，要在用例的 automation_reason 里注明）：" + "、".join(coords))
    no_case = [rel(f) for f in flows if not (set(re.findall(r"[A-Z]{2,6}-\d{1,6}", os.path.basename(f) + " " + open(f, encoding="utf-8").read().split("\n---", 1)[0])) & ids)]
    if ids and no_case:
        notes.append("对不上用例编号的流程（文件名或开头的 name 里要带 TC-xxx）：" + "、".join(no_case))
    scripted = set(re.findall(r"[A-Z]{2,6}-\d{1,6}", " ".join(os.path.basename(f) + " " + open(f, encoding="utf-8").read().split("\n---", 1)[0] for f in flows)))
    missing = sorted(c["id"] for c in cases.get("cases") or [] if c.get("automation") != "manual" and c.get("id") not in scripted)
    if missing:
        notes.append("标了自动化但还没有流程的用例：" + "、".join(missing[:30]))
    files = []
    for base, keep in ((MOBILE, (".yaml", ".yml", ".json", ".md")), (os.path.join(WS, "specs"), (".json", ".md"))):
        for cur, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("results", "node_modules", "pages", "recheck")]      # 复核流程断言的是「错误的表现」，不进工程
            for f in sorted(names):
                full = os.path.join(cur, f)
                if f.startswith(".") or not f.endswith(keep) or f in ("library_cases.json", "last_run.json") or os.path.getsize(full) > 400_000:
                    continue
                files.append({"path": rel(full), "content": open(full, encoding="utf-8").read()})
    name = args.name or (load(os.path.join(MOBILE, ".project.json")) or {}).get("name")
    if not name:
        raise Stop("第一次入库要给工程起个名字：mobile save --name \"但问商城 App\"")
    message = (args.message or "对话里生成") + (f"（未跑通：{args.unverified}；{len(unchecked)} 条）" if unchecked and not partial else "")
    if partial:
        message = f"阶段保存：{len(flows)} 条流程里 {len(flows) - len(unchecked)} 条已跑通" + (f"（{args.message}）" if args.message else "")
    saved = load(os.path.join(MOBILE, ".project.json")) or {}
    # base_version：这次是在哪一版的基础上改的（pull 或上一次 save 记下的）。平台用它判断会不会把别人后来存的内容盖掉；
    # 没有 pull 过就按同名入库、又会让项目里已有的用例或流程消失时，平台会拒绝——那时先 pull，不要直接 --replace。
    r = call("POST", "/mobile/projects", body={"name": name, "files": files, "message": message, "replace": bool(args.replace), "session_id": CHAT, "stage": "partial" if partial else "",
                                               **({"base_version": saved.get("version")} if saved.get("version") and (saved.get("name") or "").lower() == name.lower() else {})})
    p, v = r["project"], r["version"]
    dump(os.path.join(MOBILE, ".project.json"), {"id": p["id"], "name": p["name"], "version": v["seq"]})
    st = load(STATE) or {}
    dump(STATE, {**st, "project_id": p["id"], "stage_at": time.time() if partial else st.get("stage_at", 0)})
    if partial:
        print(f"阶段保存：工程「{p['name']}」第 {v['seq']} 版（{len(flows)} 条流程里 {len(flows) - len(unchecked)} 条已跑通）。对话中断也不会丢；全部跑通后 `mobile save` 存成正式版本。")
        return
    print((f"已入库：工程「{p['name']}」第 {v['seq']} 版，{len(files)} 个文件，{len(flows)} 条流程（之前的阶段保存转为正式版本）。" if v.get("promoted")
           else "内容和上一版相同，没有产生新版本。" if r.get("unchanged") else f"已入库：工程「{p['name']}」第 {v['seq']} 版，{len(files)} 个文件，{len(flows)} 条流程。") + "\n在平台「测试项目」里可以看到。")
    for n in notes:
        print("注意：" + n)


def cmd_run(args):
    pid = project_id(args.project)
    st = load(STATE) or {}
    device_id = st.get("device_id") or ""
    if st.get("id"):                                   # 全量执行走平台的执行通道：先把设备让出来
        try:
            call("POST", f"/device-sessions/{st['id']}/close")
        except Stop:
            pass
        dump(STATE, {**st, "id": ""})
    body = {"trigger": "agent", "meta": {"session_id": CHAT} if CHAT else {}}
    if device_id:
        body["device_id"] = device_id
    if args.cases:
        body["case_keys"] = [x.strip() for x in args.cases.split(",") if x.strip()]
    run = call("POST", f"/projects/{pid}/runs", body=body)
    print(f"已触发执行 #{run['seq']}，等设备所在的电脑领取……", flush=True)
    end, r = time.time() + max(30, args.wait), run
    while time.time() < end:
        time.sleep(4)
        r = call("GET", f"/exec/runs/{run['id']}")
        if r["status"] not in ("queued", "running"):
            break
    if r["status"] in ("queued", "running"):
        print(f"执行还没结束（已等 {args.wait} 秒，状态：{'排队中' if r['status'] == 'queued' else '执行中'}）。稍后用 `mobile result {run['seq']}` 看结果。" +
              ("排队没人领取时，请用户看「设备与节点」里设备所在的电脑是否在线。" if r["status"] == "queued" else ""))
        return
    finish(r, partial=bool(args.cases))


def finish(r, partial=False):
    res = r.get("results") or []
    n = {k: sum(1 for x in res if x["status"] == k) for k in ("passed", "failed", "flaky", "skipped")}
    print(f"执行 #{r['seq']}（第 {r.get('version_seq')} 版）：通过 {n['passed']}，失败 {n['failed']}，不稳定 {n['flaky']}，跳过 {n['skipped']}，共 {len(res)} 条")
    fails = [x for x in res if x["status"] in ("failed", "flaky")]
    for x in fails[:30]:
        print(f"\n● {x['case_key']} {str(x['title'])[:80]}（{x['file']}，尝试 {x.get('retries', 0) + 1} 次）")
        for ln in str(x.get("error") or "").splitlines()[:6]:
            print("    " + ln[:300])
    if r["status"] not in ("passed", "failed") and r.get("log_tail"):
        print("\n执行日志末尾：\n" + str(r["log_tail"])[-1200:])
    if not partial:                                    # 报告技能（test-report）读这份汇总
        tests = [{"case_id": x["case_key"] if re.fullmatch(r"[A-Z]{2,6}-\d{1,6}", x["case_key"] or "") else "", "title": x["title"], "file": x["file"], "project": "mobile",
                  "status": x["status"], "duration_ms": x.get("duration_ms") or 0, "attempts": (x.get("retries") or 0) + 1, "error": x.get("error") or "",
                  "error_location": x.get("error_location") or "", "screenshots": []} for x in res]
        dump(os.path.join(RESULTS, "summary.json"), {"start_time": r.get("started_at") or r.get("created_at") or "", "duration_ms": sum(t["duration_ms"] for t in tests), "workers": 1,
                                                     "run": {"seq": r["seq"], "id": r["id"], "version": r.get("version_seq")}, "tests": tests})
        print("\n结果汇总已写到 e2e/results/summary.json（出报告用）。")
    if fails:
        print("失败的每一条都要分清原因（references/triage.md）：重新开会话 `mobile open`，用 `mobile check <流程>` 在设备上重现，看失败那一步的界面。")


def cmd_result(args):
    pid = project_id(args.project)
    lst = call("GET", "/exec/runs", query={"project_id": pid, "page_size": 20}) or {}
    items = lst.get("items", [])
    hit = next((x for x in items if not args.number or x["seq"] == args.number), None)
    if not hit:
        raise Stop("没有找到这次执行。")
    r = call("GET", f"/exec/runs/{hit['id']}")
    if r["status"] in ("queued", "running"):
        print(f"执行 #{r['seq']} 还没结束（{'排队中' if r['status'] == 'queued' else '执行中'}）。")
        return
    finish(r, partial=bool((r.get("selector") or {}).get("case_keys")))


def cmd_pull(args):
    if getattr(args, "list", False):
        return list_projects()
    pid = project_id(args.name)
    p = next((x for x in projects() if x["id"] == pid), {})
    blob = call("GET", f"/projects/{pid}/versions/latest/archive", raw=True, timeout=120)
    n = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar:
            name = m.name[2:] if m.name.startswith("./") else m.name
            if not m.isfile() or ".." in name.split("/") or not name.startswith(("mobile/", "specs/")):
                continue
            full = os.path.join(WS, name)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as fh:
                fh.write(tar.extractfile(m).read())
            n += 1
    cases = load(os.path.join(WS, "specs", "cases.json")) or {}
    if cases.get("cases"):
        dump(os.path.join(WS, "specs", "library_cases.json"), {"version": p.get("latest_seq"), "cases": [{"id": c.get("id"), "title": c.get("title")} for c in cases["cases"]]})
    dump(os.path.join(MOBILE, ".project.json"), {"id": pid, "name": p.get("name"), "version": p.get("latest_seq")})
    print(f"已从测试项目恢复「{p.get('name')}」第 {p.get('latest_seq')} 版：{n} 个文件，{len(flow_files())} 条流程，{len(cases.get('cases') or [])} 条用例。"
          "已有用例的编号不改；恢复出来的流程要先 `mobile check` 才知道现在还能不能跑通。")


def cmd_spec(args):
    print(call("GET", "/range/mobile/spec", raw=True).decode("utf-8", "replace"))       # 需求说明 + 控件清单：不截断


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Stop(f"命令写得不对：{message}。可用的命令见 mobile 工具的说明，或 `mobile help`。")

    def exit(self, status=0, message=None):
        raise Stop(message or "命令写得不对。")


def build_parser():
    ap = _Parser(prog="mobile", add_help=False)
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=_Parser)
    sub.add_parser("devices")
    p = sub.add_parser("open"); p.add_argument("--device", default=""); p.add_argument("--app", default=""); p.add_argument("--project", default="")
    sub.add_parser("look")
    p = sub.add_parser("tap"); p.add_argument("target", nargs="+"); p.add_argument("--long", action="store_true")
    p = sub.add_parser("input"); p.add_argument("target", nargs="+"); p.add_argument("--clear", action="store_true"); p.add_argument("--keep-keyboard", action="store_true")
    p = sub.add_parser("key"); p.add_argument("key", choices=["back", "enter", "backspace", "tab", "hide_keyboard"])
    p = sub.add_parser("swipe"); p.add_argument("direction", choices=["up", "down", "left", "right"])
    p = sub.add_parser("launch"); p.add_argument("--clear", action="store_true")
    p = sub.add_parser("wait"); p.add_argument("target", nargs="+"); p.add_argument("--gone", action="store_true"); p.add_argument("--timeout", type=float, default=10)
    p = sub.add_parser("do"); p.add_argument("file")
    sub.add_parser("close")
    sub.add_parser("status")
    p = sub.add_parser("check"); p.add_argument("flows", nargs="*"); p.add_argument("--times", type=int, default=NEED); p.add_argument("--keep-going", action="store_true")
    p = sub.add_parser("recheck"); p.add_argument("case"); p.add_argument("flow")
    p = sub.add_parser("save"); p.add_argument("--name", default=""); p.add_argument("--message", default=""); p.add_argument("--unverified", default=""); p.add_argument("--replace", action="store_true"); p.add_argument("--partial", action="store_true")
    p = sub.add_parser("run"); p.add_argument("--project", default=""); p.add_argument("--cases", default=""); p.add_argument("--wait", type=int, default=900)
    p = sub.add_parser("result"); p.add_argument("number", nargs="?", type=int, default=0); p.add_argument("--project", default="")
    p = sub.add_parser("pull"); p.add_argument("--name", default=""); p.add_argument("--list", action="store_true")
    sub.add_parser("spec")
    return ap
