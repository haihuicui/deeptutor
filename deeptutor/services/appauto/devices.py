"""移动端设备：执行节点连着的手机和模拟器。

节点每次轮询都带上它的设备清单（adb devices），平台据此维护 devices 表。
设备只在节点所在的空间里可见、可用；平台节点（服务所有空间的那种）不跑移动端任务——不做共享设备。
一台设备同一时间只跑一个任务：节点领取移动端任务时，平台只把「在线、启用、当前没有任务在跑」的设备分给它。
"""
from __future__ import annotations

import os
import uuid
from typing import Optional

from fastapi import Depends, Request
from fastapi.responses import FileResponse

from .core import Ctx, app, auth, auth_any, db, fail, now, now_plus, ok, row, rows, s

DEVICE_STATES = ("online", "unauthorized", "offline")
SNAPSHOT_KEYS = ("id", "serial", "name", "platform", "brand", "model", "os_version", "emulator")
NODE_SCRIPT = next((p for p in (os.path.join(os.path.dirname(__file__), "assets", "node", "deeptutor_node.py"),) if os.path.isfile(p)), "")


def sync_devices(n: dict, items: list) -> None:
    """按节点这次上报的清单更新设备表。没出现在清单里的记为离线。"""
    seen = []
    for d in items[:20]:
        if not isinstance(d, dict) or not s(d.get("serial"), 80):
            continue
        serial = s(d.get("serial"), 80)
        state = d.get("state") if d.get("state") in DEVICE_STATES else "offline"
        vals = {k: s(d.get(k), 60) for k in ("brand", "model", "os_version", "sdk", "screen")}
        db.execute(
            "INSERT INTO devices(id,tenant_id,node_id,serial,platform,brand,model,os_version,sdk,screen,emulator,state,last_seen_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(node_id, serial) DO UPDATE SET state=EXCLUDED.state, last_seen_at=EXCLUDED.last_seen_at, emulator=EXCLUDED.emulator, tenant_id=EXCLUDED.tenant_id, "
            + ", ".join(f"{k}=CASE WHEN EXCLUDED.{k}<>'' THEN EXCLUDED.{k} ELSE devices.{k} END" for k in vals),      # 未授权 / 离线时节点读不到型号，保留上次的
            (uuid.uuid4().hex, n["tenant_id"], n["id"], serial, "ios" if d.get("platform") == "ios" else "android", vals["brand"], vals["model"], vals["os_version"], vals["sdk"], vals["screen"],
             1 if d.get("emulator") else 0, state, now(), now()))
        seen.append(serial)
    marks = ",".join("?" * len(seen))
    db.execute("UPDATE devices SET state='offline' WHERE node_id=? AND state<>'offline'" + (f" AND serial NOT IN ({marks})" if seen else ""), [n["id"]] + seen)


def busy_devices(tenant_id: str) -> dict:
    """设备 id → 正在它上面跑的那次执行。"""
    return {r["device"].get("id"): r for r in rows("SELECT id,seq,project_id,device FROM exec_runs WHERE status='running' AND kind='mobile' AND tenant_id=?", (tenant_id,))
            if isinstance(r["device"], dict) and r["device"].get("id")}


def free_devices(n: dict) -> list:
    """这个节点上现在能接任务的设备。平台节点没有。"""
    if not n["tenant_id"]:
        return []
    from . import devsession
    busy = {**busy_devices(n["tenant_id"]), **devsession.open_by_device(n["tenant_id"])}      # 有人正在设备会话里操作的设备不接任务
    return [d for d in rows("SELECT * FROM devices WHERE node_id=? AND state='online' AND enabled=1 AND last_seen_at>=? ORDER BY emulator, created_at", (n["id"], now_plus(-90)))
            if d["id"] not in busy]


def snapshot(d: dict) -> dict:
    return {**{k: d[k] for k in SNAPSHOT_KEYS}, "emulator": bool(d["emulator"])}


def label(d: dict) -> str:
    return d["name"] or " ".join(x for x in (d["brand"], d["model"]) if x) or d["serial"]


def check_device(tenant_id: str, device_id: str, kind: str) -> str:
    """计划或执行里指定设备时的校验。返回规范化后的 id（空 = 不指定）。"""
    device_id = s(device_id, 64)
    if not device_id:
        return ""
    if kind != "mobile":
        fail(400, "只有移动端工程的执行可以指定设备")
    if not row("SELECT id FROM devices WHERE id=? AND tenant_id=?", (device_id, tenant_id)):
        fail(400, "设备不存在（可能已从节点上移除）")
    return device_id


def device_out(d: dict, busy: Optional[dict] = None, sessions: Optional[dict] = None) -> dict:
    run = (busy or {}).get(d["id"])
    sess = (sessions or {}).get(d["id"])
    online = d["state"] == "online" and d["last_seen_at"] >= now_plus(-90)
    return {**{k: d[k] for k in ("id", "node_id", "serial", "platform", "name", "brand", "model", "os_version", "sdk", "screen", "last_seen_at", "created_at")},
            "label": label(d), "emulator": bool(d["emulator"]), "enabled": bool(d["enabled"]), "node_name": d.get("node_name") or "",
            # 页面上显示的状态：busy 执行中 / online 空闲 / unauthorized 等手机上点允许 / offline
            "state": "offline" if d["last_seen_at"] < now_plus(-90) else "busy" if (run or sess) and online else d["state"],
            "run": {"id": run["id"], "seq": run["seq"], "project_id": run["project_id"]} if run else None,
            "session": {"id": sess["id"], "app_id": sess["app_id"], "by": sess["created_by_name"], "status": sess["status"], "via": (sess.get("info") or {}).get("via") or "page"} if sess else None}


@app.get("/v1/devices")
async def list_devices(ctx: Ctx = Depends(auth_any)):
    """本空间的节点连着的设备。"""
    from . import devsession
    devsession.sweep()
    busy, sessions = busy_devices(ctx.tenant_id), devsession.open_by_device(ctx.tenant_id)
    items = rows("SELECT d.*, n.name AS node_name, n.allow_sessions AS n_allow, n.enabled AS n_enabled, n.last_seen_at AS n_seen, n.info AS n_info FROM devices d JOIN nodes n ON n.id=d.node_id "
                 "WHERE d.tenant_id=? ORDER BY d.state='online' DESC, d.created_at", (ctx.tenant_id,))
    out = []
    for d in items:
        x = device_out(d, busy, sessions)
        info = d["n_info"] or {}
        # 能不能在这台设备上开设备会话（网页上一步步操作 / 对话里让专家操作），不能的话原因是什么
        why = ("所在电脑不在线" if not d["n_enabled"] or d["n_seen"] < now_plus(-90) else "设备不在线" if x["state"] in ("offline", "unauthorized") or not x["enabled"] else
               "所在电脑的设置里没有打开「允许在网页和对话里操作这台电脑上的手机」" if not d["n_allow"] else
               f"所在电脑的助手版本 {info.get('version') or '太旧'}，需要 {'.'.join(map(str, devsession.MIN_NODE))} 以上" if devsession._ver(info.get("version", "")) < devsession.MIN_NODE else
               "所在电脑上没有 Maestro" if not info.get("maestro") else "")
        x["session_ready"], x["session_blocked"] = not why, why
        out.append(x)
    return ok(out)


def _own_device(ctx: Ctx, did: str) -> dict:
    d = row("SELECT d.*, n.name AS node_name FROM devices d JOIN nodes n ON n.id=d.node_id WHERE d.id=? AND d.tenant_id=?", (did, ctx.tenant_id))
    if not d:
        fail(404, "设备不存在")
    return d


@app.put("/v1/devices/{did}")
async def update_device(did: str, request: Request, ctx: Ctx = Depends(auth)):
    """给设备起名字、停用 / 启用。"""
    d = _own_device(ctx, did)
    body = await request.json()
    db.execute("UPDATE devices SET name=?, enabled=? WHERE id=?",
               (s(body["name"], 40) if "name" in body else d["name"], (1 if body["enabled"] else 0) if "enabled" in body else d["enabled"], did))
    from . import devsession
    if "enabled" in body and not body["enabled"]:
        devsession.close_for(f"{ctx.user_name} 停用了这台设备", device_id=did)
    return ok(device_out(_own_device(ctx, did), busy_devices(ctx.tenant_id), devsession.open_by_device(ctx.tenant_id)))


@app.delete("/v1/devices/{did}")
async def delete_device(did: str, ctx: Ctx = Depends(auth)):
    """移除一条设备记录（设备再次连上节点时会重新出现）。正在执行任务的不能移除。"""
    d = _own_device(ctx, did)
    if did in busy_devices(ctx.tenant_id):
        fail(409, "这台设备上有任务正在执行")
    from . import devsession
    devsession.close_for(f"{ctx.user_name} 移除了这台设备", device_id=did)
    db.execute("DELETE FROM devices WHERE id=?", (did,))
    db.execute("UPDATE plans SET device_id='' WHERE device_id=? AND tenant_id=?", (did, ctx.tenant_id))
    return ok({"deleted": d["id"]})


@app.get("/v1/node/script")
async def node_script():
    """执行节点程序（单个 Python 文件，只用标准库）。连手机的电脑上不用 Docker，下载这一个文件直接运行。不含任何密钥，所以不需要登录。"""
    if not NODE_SCRIPT:
        fail(404, "这个部署里没有带节点程序")
    return FileResponse(NODE_SCRIPT, media_type="text/x-python; charset=utf-8", filename="deeptutor_node.py")
