"""「DeepTutor 助手」（移植自但问智测 2.18）：连手机的电脑不再复制令牌和命令。

- 配对：已登录的页面生成一次性的接入码 → 安装包带着它在电脑上报到 → 页面上看到是哪台电脑、点确认 → 助手取走节点令牌（只发一次）。
  接入码只能由本空间已登录的成员生成；电脑那边会显示「将接入哪个空间、谁发起的」并要本人点继续。两边各确认一次。
- 自检上屏：助手把自检结果随轮询带上来，页面直接显示，不用在终端里看。
- 动作：页面可以让助手做固定的几件事（重新自检、重启 adb、取回日志、更新、安装 Java / adb / Maestro）。没有任意命令。
- 示例：平台直接建示例工程并排一次执行，不需要访问令牌和 push。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets as pysecrets
import tarfile
import time
import uuid

from fastapi import Depends, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .core import PREFIX, PUBLIC_URL, Ctx, app, auth, auth_any, db, fail, hash_token, now, now_plus, ok, row, rows, s

PAIR_TTL = 600                                   # 接入码有效期（秒）
CLAIM_TTL = 1200                                 # 电脑报到以后，等网页上确认的时间（秒）
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"    # 去掉了 0 O 1 I，念出来、手输都不容易错
CODE_RE = re.compile(r"^[A-Z0-9]{8}$")
ACTIONS = ("doctor", "restart_adb", "logs", "update", "prepare", "probe")
SLOW_ACTIONS = {"prepare": 1800, "probe": 1200}       # 这些动作要做很久：多长时间没有消息才算助手没回应（秒）
TOOLS_MIRROR = os.environ.get("DEEPTUTOR_APPAUTO_TOOLS_MIRROR", "").strip().rstrip("/")     # 自己转存的 maestro.zip 放在哪（可选；GitHub 慢的环境用）
_ROOT = os.path.join(os.path.dirname(__file__), "assets")
# Windows 安装包：assets/installer/DeepTutorNode-Setup.exe（installer/build.sh 生成），也可以用环境变量指定
INSTALLER_WIN = next((p for p in (os.environ.get("DEEPTUTOR_APPAUTO_INSTALLER", ""), os.path.join(_ROOT, "installer", "DeepTutorNode-Setup.exe"))
                      if p and os.path.isfile(p)), "")
NODE_SCRIPT = os.path.join(_ROOT, "node", "deeptutor_node.py")
SAMPLE_NAME = "移动端接入示例"
SAMPLE_FILES = {
    "mobile/app.json": '{"appId": "com.android.settings"}\n',
    "mobile/flows/TC-001-open-settings.yaml": "appId: com.android.settings\nname: TC-001 打开系统设置\n---\n- launchApp\n- takeScreenshot: settings-home\n",
    "mobile/flows/TC-002-expected-failure.yaml": "appId: com.android.settings\nname: TC-002 故意失败（检查截图和日志有没有传上来）\n---\n- launchApp\n- assertVisible: \"这段文字不会出现-ZHICE\"\n",
    "mobile/flows/TC-003-back.yaml": "appId: com.android.settings\nname: TC-003 打开后返回\n---\n- launchApp\n- back\n",
}
_hits: dict[str, list[float]] = {}               # 报到接口按来源限速（进程内；单进程部署够用）


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def api_base(request: Request) -> str:
    """助手连平台用的地址。配置了 DEEPTUTOR_APPAUTO_PUBLIC_URL 就用它，否则按这次请求的来源推出来。"""
    if PUBLIC_URL:
        return PUBLIC_URL
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}{PREFIX}"


def page_url(base: str) -> str:
    return base.split("/api/")[0] + "/app-automation/devices?assist=1"


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "")


def _audit(tenant_id: str, who: str, action: str, target: str, request: Request, via: str = "user", user_id: str = ""):
    from .access import audit_event
    audit_event(tenant_id, who, action, target, via=via, user_id=user_id, method=request.method, route=request.url.path, ip=_ip(request))


def _expire():
    db.execute("UPDATE node_pairings SET status='expired', token_once='' WHERE status IN ('pending','claimed','approved') AND expires_at<?", (now(),))


def pairing_out(p: dict) -> dict:
    left = max(0, int(time.mktime(time.strptime(p["expires_at"], "%Y-%m-%dT%H:%M:%SZ")) - time.mktime(time.gmtime())))
    return {"id": p["id"], "status": p["status"], "machine": p["machine"] or {}, "node_id": p["node_id"], "expires_at": p["expires_at"], "expires_in": left}


def _own_pairing(ctx: Ctx, pid: str) -> dict:
    _expire()
    p = row("SELECT * FROM node_pairings WHERE id=? AND tenant_id=?", (pid, ctx.tenant_id))
    if not p:
        fail(404, "这次接入不存在")
    return p


# --------------------------------------------------------------------------- 配对：页面这一侧
@app.post("/v1/node/pairings")
async def create_pairing(request: Request, ctx: Ctx = Depends(auth)):
    """生成接入码。同一个人之前没用掉的接入码一并作废（一次只接一台）。"""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    _expire()
    waiting = None if body.get("fresh") else row(
        "SELECT * FROM node_pairings WHERE tenant_id=? AND created_by=? AND status='claimed' ORDER BY claimed_at DESC LIMIT 1", (ctx.tenant_id, ctx.user_id))
    if waiting:
        # 已经有一台电脑用上一个接入码报到了，正等着确认（装完以后关掉了页面，或者是从助手的「打开 DeepTutor」进来的）：
        # 接着确认它。以前这里会把它作废，电脑上的助手随即退出，页面上却在等一个没人会用的新接入码。
        return ok({**pairing_out(waiting), "code": "", "resumed": True, "installer": {"windows": "", "filename": ""}, "command": {"windows": "", "unix": ""}})
    # 以前这里会把这个人还没用掉的接入码作废。安装包下载下来以后再打开一次向导（或者从助手的「打开 DeepTutor」进来），
    # 手里那个安装包就废了。现在不动它：没用掉的码到期（10 分钟）自己失效，一小时内能生成的个数有上限。
    if db.execute("SELECT COUNT(*) FROM node_pairings WHERE tenant_id=? AND created_at>=?", (ctx.tenant_id, now_plus(-3600))).fetchone()[0] >= 60:
        fail(429, "一小时内生成的接入码太多了，请稍后再试")
    code = "".join(pysecrets.choice(ALPHABET) for _ in range(8))
    pid = uuid.uuid4().hex
    db.execute("INSERT INTO node_pairings(id,tenant_id,code_hash,space_name,created_by,created_by_name,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (pid, ctx.tenant_id, _h(code), s(body.get("space_name"), 60), ctx.user_id, ctx.user_name, now_plus(PAIR_TTL), now()))
    base = api_base(request)
    return ok({**pairing_out(row("SELECT * FROM node_pairings WHERE id=?", (pid,))), "code": code,
               "installer": {"windows": f"{base}/v1/node/installer/windows?code={code}" if INSTALLER_WIN else "", "filename": f"DeepTutorNode-Setup-{code}.exe"},
               "command": {"windows": f'powershell -ExecutionPolicy Bypass -Command "irm \'{base}/v1/node/install.ps1?c={code}\' | iex"' if INSTALLER_WIN else "",
                           "unix": f'curl -fsSL "{base}/v1/node/install.sh?c={code}" | sh'}})


@app.get("/v1/node/pairings/{pid}")
async def get_pairing(pid: str, ctx: Ctx = Depends(auth)):
    p = _own_pairing(ctx, pid)
    out = pairing_out(p)
    if p["status"] == "pending":
        # 页面在等这个码，电脑却是用这个人早一点下载的那个安装包报到的：告诉页面去确认那一台
        other = row("SELECT * FROM node_pairings WHERE tenant_id=? AND created_by=? AND status='claimed' AND expires_at>=? ORDER BY claimed_at DESC LIMIT 1", (ctx.tenant_id, ctx.user_id, now()))
        if other:
            out["claimed"] = pairing_out(other)
    if p["node_id"]:
        n = row("SELECT * FROM nodes WHERE id=?", (p["node_id"],))
        out["node_online"] = bool(n and n["last_seen_at"] and n["last_seen_at"] >= now_plus(-90))
    return ok(out)


def _approve(p: dict, name: str, reuse: bool):
    """创建节点（或沿用原来的）并生成令牌，令牌留给报到的那个助手取一次。要在事务里调用。返回 (节点 id, 名称, 沿用的旧节点)。"""
    from .execution import NODE_PREFIX
    machine = p["machine"] or {}
    old = row("SELECT * FROM nodes WHERE id=? AND tenant_id=? AND paired=1", (machine.get("prev_node"), p["tenant_id"])) if reuse and machine.get("prev_node") else None
    if not old and db.execute("SELECT COUNT(*) FROM nodes WHERE tenant_id=?", (p["tenant_id"],)).fetchone()[0] >= 50:
        fail(400, "节点数量已达上限（50 个）")
    name = base_name = name or (old["name"] if old else "") or s(machine.get("host"), 50) or "我的电脑"
    i = 2
    while row("SELECT id FROM nodes WHERE tenant_id=? AND name=? AND id<>?", (p["tenant_id"], name, old["id"] if old else "")):
        name, i = f"{base_name} ({i})", i + 1
    token = NODE_PREFIX + pysecrets.token_urlsafe(32)
    if old:     # 同一台电脑重新接入：沿用原来的节点（设置、设备、历史都在），只换令牌
        nid = old["id"]
        db.execute("UPDATE nodes SET name=?, token_hash=?, enabled=1, doctor=? WHERE id=?", (name, hash_token(token), {}, nid))
        db.execute("DELETE FROM node_actions WHERE node_id=? AND status IN ('queued','sent','running')", (nid,))
    else:
        nid = uuid.uuid4().hex
        # 个人电脑：默认只接移动端任务，只用内置的 Maestro 执行器（不执行工程自定义的入口命令）
        db.execute("INSERT INTO nodes(id,tenant_id,name,token_hash,labels,priority,created_by,created_at,paired,accept_kinds,builtin_only) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (nid, p["tenant_id"], name, hash_token(token), [], 0, p["created_by"], now(), 1, ["mobile"], 1))
    db.execute("UPDATE node_pairings SET status='approved', node_id=?, token_once=?, decided_at=?, expires_at=? WHERE id=?", (nid, token, now(), now_plus(PAIR_TTL), p["id"]))
    return nid, name, old


@app.post("/v1/node/pairings/{pid}/approve")
async def approve_pairing(pid: str, request: Request, ctx: Ctx = Depends(auth)):
    """在页面上确认「这是我的电脑」。这时才创建节点、生成令牌；令牌留给报到的那个助手取一次。"""
    from .execution import node_out
    try:
        body = await request.json()
    except ValueError:
        body = {}
    with db.tx():
        p = row("SELECT * FROM node_pairings WHERE id=? AND tenant_id=? FOR UPDATE", (pid, ctx.tenant_id))
        if not p or p["expires_at"] < now():
            fail(410, "接入码已过期，请重新开始")
        if p["status"] != "claimed":
            fail(409, {"pending": "还没有电脑用这个接入码报到", "approved": "已经确认过了", "done": "已经确认过了"}.get(p["status"], "这次接入已结束，请重新开始"))
        machine = p["machine"] or {}
        nid, name, old = _approve(p, s(body.get("name"), 60), body.get("reuse") is not False)
    _audit(ctx.tenant_id, ctx.user_name, "确认电脑接入", f"{name}（{machine.get('os', '')}，来源 {machine.get('ip', '')}{'，沿用原来的节点' if old else ''}）", request, user_id=ctx.user_id)
    return ok({**pairing_out(row("SELECT * FROM node_pairings WHERE id=?", (pid,))), "node": node_out(row("SELECT * FROM nodes WHERE id=?", (nid,)))})


@app.post("/v1/node/pairings/{pid}/reject")
async def reject_pairing(pid: str, request: Request, ctx: Ctx = Depends(auth)):
    p = _own_pairing(ctx, pid)
    if p["status"] in ("pending", "claimed"):
        db.execute("UPDATE node_pairings SET status=?, decided_at=? WHERE id=?", ("rejected" if p["status"] == "claimed" else "canceled", now(), pid))
        if p["status"] == "claimed":
            m = p["machine"] or {}
            _audit(ctx.tenant_id, ctx.user_name, "拒绝电脑接入", f"{m.get('host', '')}（{m.get('os', '')}，来源 {m.get('ip', '')}）", request, user_id=ctx.user_id)
    return ok(pairing_out(row("SELECT * FROM node_pairings WHERE id=?", (pid,))))


# --------------------------------------------------------------------------- 配对：助手这一侧（没有登录，凭接入码）
@app.post("/v1/node/pair")
async def node_pair(request: Request):
    """助手用接入码报到，之后用同一个请求询问结果。第一次报到时带来的 secret 记下来：之后只有它能取走令牌。"""
    ip = _ip(request)
    t = time.time()
    hits = _hits[ip] = [x for x in _hits.get(ip, []) if x > t - 60] + [t]
    if len(_hits) > 5000:
        _hits.clear()
    if len(hits) > 90:      # 正常的助手每 2 秒问一次
        fail(429, "请求太频繁，请稍后再试")
    try:
        body = await request.json()
    except ValueError:
        body = {}
    code, secret = s(body.get("code"), 20).upper(), s(body.get("secret"), 200)
    if not CODE_RE.match(code) or len(secret) < 16:
        fail(400, "接入码格式不对")
    _expire()
    with db.tx():
        p = row("SELECT * FROM node_pairings WHERE code_hash=? FOR UPDATE", (_h(code),))
        if not p or p["status"] in ("expired", "canceled"):
            fail(404, "接入码无效或已过期（10 分钟内有效）。请回到平台页面，在「接入我的电脑」里拿一个新的接入码。")
        if p["status"] == "rejected":
            fail(410, "这次接入在网页上被拒绝了。还要接入的话，请回到平台页面，在「接入我的电脑」里拿一个新的接入码（助手已经装好的话点「打开助手并接入」，不用重新下载）。")
        if p["status"] == "done":
            fail(410, "这个接入码已经用过了。请回到平台页面，在「接入我的电脑」里拿一个新的接入码（助手已经装好的话点「打开助手并接入」，不用重新下载）。")
        if p["status"] == "pending":
            m = body.get("machine") if isinstance(body.get("machine"), dict) else {}
            machine = {k: s(m.get(k), 80) for k in ("host", "os", "version", "user")}
            machine["ip"] = ip
            prev_token = s(body.get("prev_token"), 200)
            old = row("SELECT id, name, enabled FROM nodes WHERE token_hash=? AND tenant_id=? AND paired=1", (hash_token(prev_token), p["tenant_id"])) if prev_token else None
            if old:     # 这台电脑上的助手还留着原来的令牌：是同一个空间里的节点就沿用它，不多出一个
                machine.update(prev_node=old["id"], prev_name=old["name"], prev_by="token" if old["enabled"] else "token-disabled")
            elif machine.get("host"):
                # 令牌已经不在了（接入没走完、重装过系统）：这个空间里有一个同名、现在离线的节点，多半就是它。
                # 只是猜测，所以要在页面上由人确认（可以不勾）。
                same = rows("SELECT id, name FROM nodes WHERE tenant_id=? AND paired=1 AND info->>'host'=? AND (last_seen_at IS NULL OR last_seen_at<?) ORDER BY created_at DESC LIMIT 2",
                            (p["tenant_id"], machine["host"], now_plus(-90)))
                if len(same) == 1:
                    machine.update(prev_node=same[0]["id"], prev_name=same[0]["name"], prev_by="host")
            # 电脑已经报到：给人留足回到网页点「确认接入」的时间（助手那边等 20 分钟）
            db.execute("UPDATE node_pairings SET status='claimed', secret_hash=?, machine=?, claimed_at=?, expires_at=? WHERE id=?", (_h(secret), machine, now(), now_plus(CLAIM_TTL), p["id"]))
            from .access import audit_event
            audit_event(p["tenant_id"], machine.get("host") or "未知电脑", "电脑请求接入", f"{machine.get('os', '')}，助手 {machine.get('version', '')}", via="node", method="POST", route="/v1/node/pair", ip=ip)
            p = row("SELECT * FROM node_pairings WHERE id=?", (p["id"],))
        elif p["secret_hash"] != _h(secret):
            fail(409, "这个接入码已经被另一台电脑使用。请回到平台页面重新下载。")
        if body.get("cancel") and p["status"] == "claimed":       # 电脑那边选了「否」
            db.execute("UPDATE node_pairings SET status='canceled', decided_at=? WHERE id=?", (now(), p["id"]))
            return ok({"status": "canceled"})
        mach = p["machine"] or {}
        known = mach.get("prev_by") == "token"          # 这台电脑本来就是这个空间的节点（它拿得出有效的令牌）
        if p["status"] == "claimed" and body.get("confirm") and known and row("SELECT id FROM nodes WHERE id=? AND tenant_id=? AND paired=1 AND enabled=1", (mach.get("prev_node"), p["tenant_id"])):
            # 电脑上已经点了「是」。网页上的确认是为了防止陌生的电脑混进来；这台本来就在里面，重新接入不带来任何新权限，直接沿用原来的节点。
            from .access import audit_event
            nid, name, _ = _approve(p, "", True)
            audit_event(p["tenant_id"], name, "电脑重新接入", f"沿用原来的节点（{mach.get('os', '')}，来源 {ip}，接入码由 {p['created_by_name']} 生成）", via="node", method="POST", route="/v1/node/pair", ip=ip)
            p = row("SELECT * FROM node_pairings WHERE id=?", (p["id"],))
        base = api_base(request)
        out = {"status": p["status"], "space": p["space_name"] or f"空间 {p['tenant_id']}", "space_id": p["tenant_id"], "by": p["created_by_name"], "page": page_url(base), "api": base,
               "prev_name": mach.get("prev_name", "") if known else "", "known": known}
        if p["status"] == "approved":
            n = row("SELECT * FROM nodes WHERE id=?", (p["node_id"],))
            if not n or not p["token_once"]:
                fail(410, "这次接入已失效，请重新开始")
            out.update(token=p["token_once"], node_id=n["id"], node_name=n["name"], settings=settings_of(n))
            db.execute("UPDATE node_pairings SET status='done', token_once='' WHERE id=?", (p["id"],))
    return ok(out)


# --------------------------------------------------------------------------- 安装包和安装脚本
@app.get("/v1/node/installer/windows")
async def installer_windows(request: Request):
    """Windows 安装包。所有人拿到的是同一个文件，接入码只在文件名里（安装程序从自己的文件名读出来）。"""
    if not INSTALLER_WIN:
        fail(404, "这个部署里没有带 Windows 安装包")
    code = s(request.query_params.get("code"), 20).upper()
    return FileResponse(INSTALLER_WIN, media_type="application/octet-stream", filename=f"DeepTutorNode-Setup-{code}.exe" if CODE_RE.match(code) else "DeepTutorNode-Setup.exe")


INSTALL_SH = """#!/bin/sh
# DeepTutor 助手：macOS / Linux 的一行命令安装。只往当前用户的目录里放文件，不需要管理员权限。
set -e
API="__API__"; CODE="__CODE__"
DIR="${DT_HOME:-$HOME/.deeptutor-node}"
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null; then PY=$(command -v "$c"); break; fi
done
if [ -z "$PY" ]; then
  echo "没有找到 Python 3.8 或更高版本。macOS 上运行 xcode-select --install 可以装上；装好以后回到网页重新复制这行命令。" >&2
  exit 1
fi
mkdir -p "$DIR"
curl -fsSL "$API/v1/node/script" -o "$DIR/deeptutor_node.py"
exec "$PY" "$DIR/deeptutor_node.py" setup --code "$CODE" --api "$API"
"""

INSTALL_PS1 = """# DeepTutor 助手：Windows 的一行命令安装（下载安装包并静默安装；接入时仍会弹出确认框）
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$f = Join-Path $env:TEMP 'DeepTutorNode-Setup-__CODE__.exe'
Invoke-WebRequest -Uri '__API__/v1/node/installer/windows?code=__CODE__' -OutFile $f -UseBasicParsing
Start-Process -FilePath $f -ArgumentList '/S' -Wait
Remove-Item $f -ErrorAction SilentlyContinue
"""


def _script(template: str, request: Request) -> PlainTextResponse:
    code = s(request.query_params.get("c"), 20).upper()
    if not CODE_RE.match(code):
        fail(400, "接入码格式不对")
    return PlainTextResponse(template.replace("__API__", api_base(request)).replace("__CODE__", code))


@app.get("/v1/node/install.sh")
async def install_sh(request: Request):
    return _script(INSTALL_SH, request)


@app.get("/v1/node/install.ps1")
async def install_ps1(request: Request):
    if not INSTALLER_WIN:
        fail(404, "这个部署里没有带 Windows 安装包")
    return _script(INSTALL_PS1, request)


def release() -> dict:
    """当前随服务发布的节点程序：版本和校验值。助手据此自己更新。"""
    try:
        raw = open(NODE_SCRIPT, "rb").read()
    except OSError:
        return {"version": "", "sha256": ""}
    m = re.search(rb'^VERSION = "([^"]+)"', raw, re.M)
    return {"version": m.group(1).decode() if m else "", "sha256": hashlib.sha256(raw).hexdigest()}


# --------------------------------------------------------------------------- 助手轮询时带来 / 带走的东西
def settings_of(n: dict) -> dict:
    return {"builtin_only": bool(n["builtin_only"]), "auto_update": bool(n["auto_update"]), "accept_kinds": n["accept_kinds"] or []}


def on_claim(n: dict, body: dict) -> None:
    """节点每次轮询：记下它带来的自检结果。"""
    d = body.get("doctor")
    if isinstance(d, dict) and d.get("checks") is not None:
        doc = {"verdict": s(d.get("verdict"), 20), "version": s(d.get("version"), 20),
               "checks": [{k: s(c.get(k), 300) for k in ("id", "title", "status", "detail")} for c in (d.get("checks") or [])[:40] if isinstance(c, dict)],
               "next_steps": [{k: s(x.get(k), 500) for k in ("for", "kind", "text")} for x in (d.get("next_steps") or [])[:40] if isinstance(x, dict)],
               "tools": {s(k, 20): s(v, 200) for k, v in list((d.get("tools") or {}).items())[:10]} if isinstance(d.get("tools"), dict) else {}, "at": now()}
        db.execute("UPDATE nodes SET doctor=? WHERE id=?", (doc, n["id"]))
        n["doctor"] = doc


def claim_extra(n: dict) -> dict:
    """放进轮询回答里的：待办动作、设置、要不要问得快一点。老版本的节点不认识这些字段，会忽略。"""
    out: dict = {}
    if not n.get("paired"):
        return out
    acts = rows("SELECT id, type, args FROM node_actions WHERE node_id=? AND status='queued' ORDER BY created_at LIMIT 5", (n["id"],))
    if acts:
        db.execute(f"UPDATE node_actions SET status='sent', sent_at=? WHERE id IN ({','.join('?' * len(acts))})", [now()] + [a["id"] for a in acts])
        out["actions"] = [{"id": a["id"], "type": a["type"], "args": a["args"] or {}} for a in acts]
    out["settings"] = settings_of(n)
    out["release"] = release()["version"]
    if (n.get("watch_until") or "") >= now():
        out["poll"] = 2
    if not (n.get("doctor") or {}).get("checks"):
        out["need_doctor"] = True
    return out


@app.post("/v1/node/retire")
async def node_retire(request: Request):
    """助手被卸载时自己来说一声：平台上的节点（连同它的设备）一并删掉，不留一个永远离线的记录。"""
    from .access import audit_event
    from .execution import node_auth
    n = await node_auth(request)
    if not n.get("paired") or not n["tenant_id"]:
        fail(400, "只有通过「接入我的电脑」接入的节点可以这样退出")
    from . import devsession
    devsession.close_for("这台电脑上的助手被卸载了", node_id=n["id"])
    db.execute("DELETE FROM nodes WHERE id=?", (n["id"],))
    db.execute("DELETE FROM node_actions WHERE node_id=?", (n["id"],))
    audit_event(n["tenant_id"], n["name"], "助手已卸载", "节点已自动删除", via="node", method="POST", route="/v1/node/retire", ip=_ip(request))
    return ok()


@app.get("/v1/node/release")
async def node_release(request: Request):
    """节点程序的最新版本和校验值（不含任何密钥，不需要登录；程序本身从 /v1/node/script 下载）。"""
    return ok({**release(), "page": page_url(api_base(request))})


def tool_manifest(os_text: str) -> dict:
    """Java / adb / Maestro 从哪里下载。Java 优先走清华镜像；adb 只从 Google 官方地址下（它的许可不允许转存）；
    Maestro 默认从 GitHub 下，配置了 DEEPTUTOR_APPAUTO_TOOLS_MIRROR 就先试自己转存的那一份。"""
    low = (os_text or "").lower()
    win, mac = low.startswith("windows"), low.startswith("darwin")
    plat, gplat = ("windows", "windows") if win else ("mac", "darwin") if mac else ("linux", "linux")
    arch = "aarch64" if ("arm64" in low or "aarch64" in low) else "x64"
    ext = "zip" if win else "tar.gz"
    return {
        "java": {"name": "java", "title": "Java 17", "format": ext, "size_mb": 45, "probe": ["java.exe" if win else "java"], "sources": [
            {"index": f"https://mirrors.tuna.tsinghua.edu.cn/Adoptium/17/jre/{arch}/{plat}/", "match": rf"OpenJDK17U-jre_{arch}_{plat}_hotspot_[0-9._]+\.{re.escape(ext)}"},
            {"url": f"https://api.adoptium.net/v3/binary/latest/17/ga/{plat}/{arch}/jre/hotspot/normal/eclipse"}]},
        "adb": {"name": "adb", "title": "adb（Android 调试工具）", "format": "zip", "size_mb": 8, "probe": ["adb.exe" if win else "adb"], "sources": [
            {"url": f"https://dl.google.com/android/repository/platform-tools-latest-{gplat}.zip"}]},
        "maestro": {"name": "maestro", "title": "Maestro", "format": "zip", "size_mb": 350, "probe": ["maestro.bat" if win else "maestro"], "sources": (
            [{"url": f"{TOOLS_MIRROR}/maestro.zip"}] if TOOLS_MIRROR else []) + [{"url": "https://github.com/mobile-dev-inc/maestro/releases/latest/download/maestro.zip"}]},
    }


# --------------------------------------------------------------------------- 页面：这台电脑的状态、下发动作
def action_out(a: dict, brief: bool = False) -> dict:
    out = {k: a[k] for k in ("id", "type", "status", "result", "created_at", "sent_at", "finished_at")}
    rep = (a["result"] or {}).get("probe") if a["type"] == "probe" else None
    if brief and isinstance(rep, dict):        # 向导每两秒轮询一次：探测结果里的大块原文（界面结构样本、指令说明）不带，完整的从 /probes 取
        rep = {k: v for k, v in rep.items() if k != "samples"}
        if isinstance(rep.get("mcp"), dict):
            rep["mcp"] = {**{k: v for k, v in rep["mcp"].items() if k not in ("help", "instructions", "stderr", "stdout_noise", "failure_sample", "list_devices")},
                          "tools": [{"name": t.get("name")} for t in rep["mcp"].get("tools") or [] if isinstance(t, dict)]}
        if isinstance(rep.get("foreground"), dict):
            rep["foreground"] = {k: v for k, v in rep["foreground"].items() if k != "samples"}
        out["result"] = {**a["result"], "probe": rep}
    return out


def _paired_node(ctx: Ctx, nid: str) -> dict:
    n = row("SELECT * FROM nodes WHERE id=? AND tenant_id=?", (nid, ctx.tenant_id))
    if not n:
        fail(404, "节点不存在")
    return n


@app.get("/v1/nodes/{nid}/assist")
async def node_assist(nid: str, request: Request, ctx: Ctx = Depends(auth)):
    """接入向导轮询用：节点是否在线、自检、设备、最近的动作。顺带告诉助手「有人在看」，让它轮询得快一点。"""
    from . import devices as devmod
    from .execution import node_out
    n = _paired_node(ctx, nid)
    db.execute("UPDATE nodes SET watch_until=? WHERE id=?", (now_plus(20), nid))
    busy = devmod.busy_devices(ctx.tenant_id)
    devs = rows("SELECT d.*, n.name AS node_name FROM devices d JOIN nodes n ON n.id=d.node_id WHERE d.node_id=? ORDER BY d.created_at", (nid,))
    acts = rows("SELECT * FROM node_actions WHERE node_id=? ORDER BY created_at DESC LIMIT 6", (nid,))
    from . import devsession, range_mobile
    app_info = range_mobile.info()
    if app_info["available"]:
        app_info["download"] = f"{api_base(request)}/v1/range/mobile/app.apk"
    return ok({"node": node_out(n), "doctor": n["doctor"] or {}, "devices": [devmod.device_out(d, busy, devsession.open_by_device(ctx.tenant_id)) for d in devs], "actions": [action_out(a, brief=True) for a in acts],
               "release": release()["version"], "range_app": app_info})


@app.post("/v1/nodes/{nid}/actions")
async def create_action(nid: str, request: Request, ctx: Ctx = Depends(auth)):
    """让助手做一件事。只有固定的几种；同一种动作还没做完时不重复排。"""
    n = _paired_node(ctx, nid)
    if not n["paired"]:
        fail(400, "只有通过「接入我的电脑」接入的节点支持这个操作")
    body = await request.json()
    kind = s(body.get("type"), 20)
    if kind not in ACTIONS:
        fail(400, "不支持的动作")
    db.execute("UPDATE node_actions SET status='failed', result=?, finished_at=? WHERE node_id=? AND status IN ('queued','sent','running') AND created_at<?",
               ({"error": "助手没有回应（可能已离线或被关闭）"}, now(), nid, now_plus(-SLOW_ACTIONS.get(kind, 180))))
    doing = row("SELECT * FROM node_actions WHERE node_id=? AND type=? AND status IN ('queued','sent','running') ORDER BY created_at DESC LIMIT 1", (nid, kind))
    if doing:
        return ok(action_out(doing))
    args: dict = {}
    if kind == "prepare":
        manifest = tool_manifest((n["info"] or {}).get("os", ""))
        want = [t for t in (body.get("tools") or []) if t in manifest]
        if not want:       # 没指定就装自检里缺的
            failed = {c["id"] for c in ((n["doctor"] or {}).get("checks") or []) if c.get("status") == "fail"}
            want = [t for t in ("java", "adb", "maestro") if t in failed]
        if not want:
            fail(400, "自检里 Java、adb、Maestro 都是可用的，不需要安装")
        args = {"tools": [manifest[t] for t in ("java", "adb", "maestro") if t in want]}
    if kind == "probe":
        # 设备探测（对话式自动化的技术验证）：装上靶场应用，量一遍读界面 / 点击 / 执行流程的速度，试中文输入。只动靶场应用。
        from . import range_mobile
        if _ver((n["info"] or {}).get("version", "")) < (1, 4, 0):
            fail(400, "这台电脑上的助手版本太旧，不认识这个操作。请先点「更新助手」")
        if row("SELECT id FROM device_sessions WHERE node_id=? AND status IN ('starting','ready')", (nid,)):
            fail(409, "这台电脑上有设备会话正开着，先结束会话再探测")
        apk = range_mobile.apk_for_node()
        if not apk:
            fail(400, "这个部署里没有带靶场应用，不能做探测")
        serial = s(body.get("serial"), 80)
        if serial and not row("SELECT id FROM devices WHERE node_id=? AND serial=?", (nid, serial)):
            fail(400, "这台电脑上没有这个设备")
        args = {"apk": apk, "serial": serial}
    aid = uuid.uuid4().hex
    db.execute("INSERT INTO node_actions(id,tenant_id,node_id,type,args,created_by,created_at) VALUES(?,?,?,?,?,?,?)", (aid, ctx.tenant_id, nid, kind, args, ctx.user_id, now()))
    db.execute("UPDATE nodes SET watch_until=? WHERE id=?", (now_plus(20), nid))
    if kind in ("prepare", "update", "logs", "probe"):
        _audit(ctx.tenant_id, ctx.user_name, {"prepare": "让助手安装工具", "update": "让助手更新", "logs": "取回助手日志", "probe": "运行设备探测"}[kind],
               n["name"] + ("：" + "、".join(t["title"] for t in args["tools"]) if kind == "prepare" else "：安装靶场应用并测量操作速度" if kind == "probe" else ""), request, user_id=ctx.user_id)
    return ok(action_out(row("SELECT * FROM node_actions WHERE id=?", (aid,))))


@app.post("/v1/node/actions/{aid}/result")
async def action_result(aid: str, request: Request):
    """助手交回动作的结果（做的过程中可以多次交回进度）。"""
    from .execution import node_auth
    n = await node_auth(request)
    a = row("SELECT * FROM node_actions WHERE id=? AND node_id=?", (aid, n["id"]))
    if not a:
        fail(404, "这个动作不属于本节点")
    body = await request.json()
    status = s(body.get("status"), 20)
    if status not in ("running", "done", "failed"):
        fail(400, "状态不对")
    result = body.get("result") if isinstance(body.get("result"), dict) else {}
    raw = json.dumps(result, ensure_ascii=False)
    if len(raw) > 200_000:
        result = {"error": "结果太大，已丢弃"} if status != "done" else {"text": raw[-150_000:]}
    if a["status"] in ("done", "failed"):
        return ok(action_out(a))
    db.execute("UPDATE node_actions SET status=?, result=?, finished_at=? WHERE id=?", (status, result, now() if status != "running" else "", aid))
    db.execute("UPDATE nodes SET last_seen_at=? WHERE id=?", (now(), n["id"]))      # 做耗时的动作期间助手不领任务，靠交回进度证明自己还在
    if isinstance(result.get("doctor"), dict):
        on_claim(n, {"doctor": result["doctor"]})
    return ok(action_out(row("SELECT * FROM node_actions WHERE id=?", (aid,))))


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


@app.get("/v1/nodes/{nid}/probes")
async def node_probes(nid: str, ctx: Ctx = Depends(auth)):
    """这台电脑最近几次设备探测的完整结果（只读）。"""
    _paired_node(ctx, nid)
    return ok({"items": [action_out(a) for a in rows("SELECT * FROM node_actions WHERE node_id=? AND type='probe' ORDER BY created_at DESC LIMIT 5", (nid,))]})


# --------------------------------------------------------------------------- 示例工程、从网页上传流程
def _tar(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in sorted(files):
            raw = files[name].encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(raw), 0o644, 0      # 固定时间：内容不变时压缩包也不变，不会多出一个版本
            tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


@app.post("/v1/mobile/sample-run")
async def sample_run(request: Request, ctx: Ctx = Depends(auth)):
    """「跑一次示例」：建（或复用）示例工程，在指定设备上排一次执行。被测应用是每台 Android 设备都有的「设置」，TC-002 是故意失败的。"""
    from .devices import check_device
    from .execution import create_run, run_out
    from .projects import ensure_project, store_version
    try:
        body = await request.json()
    except ValueError:
        body = {}
    p, _created = ensure_project(ctx, kind="mobile", base_url="", name=SAMPLE_NAME, description="接入向导自动建的示例：3 条流程，被测应用是系统「设置」，其中 TC-002 故意失败，用来确认截图和日志能传上来。")
    if p["status"] == "archived":
        fail(409, f"示例工程「{SAMPLE_NAME}」已归档，请先在「测试项目」里取消归档")
    store_version(p, _tar(SAMPLE_FILES), message="接入向导的示例", source="manual", user=(ctx.user_id, ctx.user_name))
    device_id = check_device(ctx.tenant_id, body.get("device_id"), "mobile")
    run = create_run(ctx.tenant_id, p["id"], device_id=device_id, trigger="manual", user=(ctx.user_id, ctx.user_name))
    return ok({**run_out(run), "project_id": p["id"]})


def _would_drop(p: dict, files: dict[str, str]) -> dict:
    """这次上传如果直接存成新版本，项目最新版里的哪些用例和流程脚本会消失。"""
    from .store import store
    last = row("SELECT * FROM project_versions WHERE project_id=? ORDER BY seq DESC LIMIT 1", (p["id"],))
    if not last or not store.exists(last["blob_key"]):
        return {"cases": [], "flows": []}
    old: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(store.get(last["blob_key"])), mode="r:gz") as tar:
            for m in tar:
                name = m.name[2:] if m.name.startswith("./") else m.name
                if m.isfile() and (name == "specs/cases.json" or (name.startswith("mobile/") and name.endswith((".yaml", ".yml")))):
                    old[name] = tar.extractfile(m).read() if name == "specs/cases.json" else b""
    except (tarfile.TarError, OSError):
        return {"cases": [], "flows": []}

    def ids(raw) -> list:
        try:
            doc = json.loads(raw)
            return [str(c.get("id")) for c in (doc.get("cases") if isinstance(doc, dict) else doc) or [] if isinstance(c, dict) and c.get("id")]
        except (ValueError, AttributeError, TypeError):
            return []
    new_ids = set(ids(files.get("specs/cases.json") or "{}"))
    return {"cases": [i for i in ids(old.get("specs/cases.json") or b"{}") if i not in new_ids],
            "flows": sorted(n for n in old if n != "specs/cases.json" and n not in files)}


@app.post("/v1/mobile/projects")
async def upload_mobile_project(request: Request, ctx: Ctx = Depends(auth_any)):
    """从网页新建移动端工程或给它加一个版本：把流程脚本（文本文件）直接传上来，平台打成工程。
    body: {name, files: [{path, content}], message}。路径里直接是 flows/… 时放到工程的 mobile/ 下面。"""
    from .projects import ensure_project, project_out, store_version, version_out
    body = await request.json()
    name = s(body.get("name"), 120)
    if not name:
        fail(400, "请填写工程名称")
    files: dict[str, str] = {}
    total = 0
    for f in (body.get("files") or [])[:500]:
        if not isinstance(f, dict):
            continue
        path = s(f.get("path"), 300).replace("\\", "/").lstrip("/")
        content = f.get("content")
        if not path or not isinstance(content, str) or ".." in path.split("/") or path.lower().endswith((".apk", ".ipa", ".aab", ".mp4", ".exe")):
            continue
        if any(seg.startswith(".") or seg in ("node_modules", "results", "__pycache__") for seg in path.split("/")):
            continue
        total += len(content)
        if total > 5 * 1024 * 1024:
            fail(413, "文件加起来超过 5 MB。这里只传流程脚本和配置，安装包不要传上来。")
        files[path] = content
    if not any(p.endswith((".yaml", ".yml")) for p in files):
        fail(400, "没有找到流程脚本（.yaml / .yml 文件）")
    tops = {p.split("/")[0] for p in files if "/" in p}
    if len(tops) == 1 and not any("/" not in p for p in files) and next(iter(tops)) not in ("mobile", "flows", "specs"):
        files = {p.split("/", 1)[1]: c for p, c in files.items()}        # 选的是整个文件夹：去掉最外面那一层
    if not any(p.startswith("mobile/") for p in files):
        files = {"mobile/" + p: c for p, c in files.items()}
    p, created = ensure_project(ctx, kind="mobile", base_url="", name=name)
    if p["status"] == "archived":
        fail(409, "这个工程已归档，不能保存新版本")
    # 2.24：同名工程已经有内容时，不让一次上传悄悄把它整体换掉。线上出过：智测专家在新对话里没有先恢复工程，
    # 写了 8 条登录流程就按同名入库，把工程里原有的 39 条用例说明和 10 条流程全换没了（旧版本还在，但用户不知道）。
    # 以最新版为基础改的（base_version 对得上）、或者明确说要整体替换的（replace）才放行。
    if not created and p["latest_seq"] and not body.get("replace") and str(body.get("base_version") or "") != str(p["latest_seq"]):
        lost = _would_drop(p, files)
        if lost["cases"] or lost["flows"]:
            parts = ([f"{len(lost['cases'])} 条用例（{'、'.join(lost['cases'][:8])}{' 等' if len(lost['cases']) > 8 else ''}）"] if lost["cases"] else []) + \
                    ([f"{len(lost['flows'])} 个流程脚本（{'、'.join(x.rsplit('/', 1)[-1] for x in lost['flows'][:5])}{' 等' if len(lost['flows']) > 5 else ''}）"] if lost["flows"] else [])
            msg = (f"测试项目「{p['name']}」已经有内容（第 {p['latest_seq']} 版），这次上传会去掉其中的 {'和 '.join(parts)}，没有保存。"
                f"要在它的基础上增改：先恢复这个项目（mobile.py pull --name \"{p['name']}\"），改完再保存；"
                f"确实要整体替换：保存时加 --replace（网页上传时在提示里确认替换）。旧版本始终保留，可以在项目的「版本」里找回。")
            return JSONResponse(status_code=409, content={"success": False, "code": "would_drop", "lost": lost, "latest_seq": p["latest_seq"], "error": msg, "message": msg})
    # 2.28：技能脚本存的带着对话编号（「这个对话存过什么」靠它）；stage 非空是阶段保存
    session_id, stage = s(body.get("session_id"), 80), s(body.get("stage"), 30)
    v, unchanged = store_version(p, _tar(files), message=s(body.get("message"), 300) or "从网页上传", source="agent" if session_id and ctx.via_token else "upload",
                                 session_id=session_id, stats={"stage": stage} if stage else None, user=(ctx.user_id, ctx.user_name))
    return ok({"project": project_out(row("SELECT * FROM projects WHERE id=?", (p["id"],))), "version": version_out(v), "created": created, "unchanged": unchanged, "files": len(files)})
