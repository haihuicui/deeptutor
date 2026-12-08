"""执行中心：环境与凭据、计划、执行（由执行节点领取）、结果项与证据、问题、历史对比。

核心思路：生成与执行分离。智能体负责探索、生成脚本、分析失败；回归执行由执行节点完成，不调用模型。
- 节点用节点令牌（zn_…）轮询领取任务：下载工程某一版 → 跑统一入口命令 → 上传统一格式的结果和证据。
- 同一套结果接口也接收「在别处跑完的结果」：智能体在沙箱里的执行、CI 里的执行，直接上报，不再经过 Excel。
- 每次执行结束后与上一次可比的执行对比，得到新增失败 / 已修复；失败自动生成「待确认」问题，由人或智能体确认。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets as pysecrets
import time
import uuid
from typing import Any, Optional

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import failures, integrations, resultfmt, stability
from .core import DATA_DIR, PREFIX, PUBLIC_URL, Ctx, app, auth, auth_any, db, decrypt, encrypt, fail, hash_token, log, now, now_plus, ok, page_args, refuse, row, rows, s
from .projects import KINDS, get_project, get_version, project_out
from .store import store

NODE_PREFIX = "zn_"
RUN_LEASE = 120                      # 节点多久不续租就认为它掉线（秒）
MAX_RUN_ATTEMPTS = 2
MAX_EVIDENCE = 30 * 1024 * 1024      # 单个证据文件上限
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
RESERVED_ENV = {"PATH", "HOME", "LD_PRELOAD", "LD_LIBRARY_PATH", "NODE_OPTIONS", "PYTHONPATH", "DT_NODE_TOKEN", "DT_API_URL"}
FINDING_STATUS = ("pending", "confirmed", "ignored", "fixed")
CATEGORIES = ("product_defect", "script_issue", "environment", "test_data", "flaky", "unknown")
TERMINAL = ("passed", "failed", "error", "canceled")


def web_url(path: str) -> str:
    """页面地址（给通知里的链接用）。PUBLIC_URL 形如 http://域名/api/appauto。"""
    base = PUBLIC_URL[: -len(PREFIX)] if PUBLIC_URL.endswith(PREFIX) else PUBLIC_URL
    path = path.replace("/platform/exec-runs/", "/app-automation/runs/").replace("/platform/findings", "/app-automation/findings")
    return f"{base}{path}" if base else ""


# =========================================================================== 环境与凭据
def env_out(e: dict) -> dict:
    return {k: e[k] for k in ("id", "project_id", "name", "base_url", "variables", "is_default", "created_at", "updated_at")}


def _env_vars(raw: Any) -> dict:
    if not isinstance(raw, dict):
        fail(400, "变量必须是「名称: 值」的对象")
    out = {}
    for k, v in list(raw.items())[:100]:
        if not ENV_NAME_RE.match(str(k)) or str(k).upper() in RESERVED_ENV:
            fail(400, f"变量名不合法或是保留名称：{k}")
        out[str(k)] = s(v, 4000)
    return out


@app.get("/v1/projects/{pid}/environments")
async def list_envs(pid: str, ctx: Ctx = Depends(auth_any)):
    get_project(ctx, pid)
    return ok([env_out(e) for e in rows("SELECT * FROM environments WHERE project_id=? ORDER BY is_default DESC, created_at", (pid,))])


@app.post("/v1/projects/{pid}/environments")
async def create_env(pid: str, request: Request, ctx: Ctx = Depends(auth)):
    get_project(ctx, pid)
    body = await request.json()
    name = s(body.get("name"), 40)
    if not name:
        fail(400, "请填写环境名称")
    if row("SELECT id FROM environments WHERE project_id=? AND name=?", (pid, name)):
        fail(400, "同名环境已存在")
    eid = uuid.uuid4().hex
    first = not row("SELECT id FROM environments WHERE project_id=?", (pid,))
    default = 1 if (body.get("is_default") or first) else 0
    with db.tx():
        if default:
            db.execute("UPDATE environments SET is_default=0 WHERE project_id=?", (pid,))
        db.execute("INSERT INTO environments(id,tenant_id,project_id,name,base_url,variables,is_default,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                   (eid, ctx.tenant_id, pid, name, s(body.get("base_url"), 500), _env_vars(body.get("variables") or {}), default, now(), now()))
    return ok(env_out(row("SELECT * FROM environments WHERE id=?", (eid,))))


def _get_env(ctx: Ctx, eid: str) -> dict:
    e = row("SELECT * FROM environments WHERE id=? AND tenant_id=? AND project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')", (eid, ctx.tenant_id))
    if not e:
        fail(404, "环境不存在")
    return e


@app.put("/v1/environments/{eid}")
async def update_env(eid: str, request: Request, ctx: Ctx = Depends(auth)):
    e = _get_env(ctx, eid)
    body = await request.json()
    name = s(body.get("name"), 40) or e["name"]
    if name != e["name"] and row("SELECT id FROM environments WHERE project_id=? AND name=?", (e["project_id"], name)):
        fail(400, "同名环境已存在")
    with db.tx():
        if body.get("is_default"):
            db.execute("UPDATE environments SET is_default=0 WHERE project_id=?", (e["project_id"],))
        db.execute("UPDATE environments SET name=?, base_url=?, variables=?, is_default=?, updated_at=? WHERE id=?",
                   (name, s(body["base_url"], 500) if "base_url" in body else e["base_url"],
                    _env_vars(body["variables"]) if "variables" in body else e["variables"],
                    1 if body.get("is_default") else e["is_default"], now(), eid))
    return ok(env_out(_get_env(ctx, eid)))


@app.delete("/v1/environments/{eid}")
async def delete_env(eid: str, ctx: Ctx = Depends(auth)):
    _get_env(ctx, eid)
    db.execute("DELETE FROM environments WHERE id=?", (eid,))
    db.execute("DELETE FROM secrets WHERE env_id=?", (eid,))
    return ok()


def secret_out(x: dict) -> dict:
    return {k: x[k] for k in ("id", "project_id", "env_id", "name", "hint", "created_at", "updated_at")}


@app.get("/v1/secrets")
async def list_secrets(request: Request, ctx: Ctx = Depends(auth)):
    pid = s(request.query_params.get("project_id"), 64)
    items = rows("SELECT * FROM secrets WHERE tenant_id=? AND (project_id=? OR project_id='') ORDER BY project_id, env_id, name", (ctx.tenant_id, pid))
    return ok([secret_out(x) for x in items])


@app.put("/v1/secrets")
async def put_secret(request: Request, ctx: Ctx = Depends(auth)):
    """新增或覆盖一条凭据。明文只在这一次请求里出现，之后任何接口都不会返回。"""
    body = await request.json()
    name, value = s(body.get("name"), 64), str(body.get("value") or "")
    pid, eid = s(body.get("project_id"), 64), s(body.get("env_id"), 64)
    if not ENV_NAME_RE.match(name) or name.upper() in RESERVED_ENV:
        fail(400, "名称只能用字母、数字、下划线，且不能是系统保留名称")
    if not value or len(value) > 8000:
        fail(400, "请填写值（最长 8000 个字符）")
    if pid:
        get_project(ctx, pid)
    if eid and _get_env(ctx, eid)["project_id"] != pid:
        fail(400, "环境不属于这个工程")
    hint = "…" + value[-2:] if len(value) >= 8 else ""
    sid = uuid.uuid4().hex
    db.execute("INSERT INTO secrets(id,tenant_id,project_id,env_id,name,value_enc,hint,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT (tenant_id, project_id, env_id, name) DO UPDATE SET value_enc=EXCLUDED.value_enc, hint=EXCLUDED.hint, updated_at=EXCLUDED.updated_at, "
               "created_by=EXCLUDED.created_by",          # 2.30：人改过以后就算人设置的，对话里同步账号不再覆盖它
               (sid, ctx.tenant_id, pid, eid, name, encrypt(value), hint, ctx.user_id, now(), now()))
    return ok(secret_out(row("SELECT * FROM secrets WHERE tenant_id=? AND project_id=? AND env_id=? AND name=?", (ctx.tenant_id, pid, eid, name))))


# 2.30：对话里的专家把这个项目用的测试账号交给平台。只写不读：令牌能调，但任何接口都读不回明文。
# 来由：账号以前只存在沙箱里，项目拿到平台上跑（手动、定时、流水线）时脚本读不到账号，登录相关的用例全部失败。
AGENT_MARK = "agent:"


@app.post("/v1/projects/{pid}/credentials")
async def sync_credentials(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """body: {"values": {"TEST_USERNAME": "…", "TEST_PASSWORD": "…"}, "session_id": "…"}。存成项目级凭据（对这个项目的所有环境生效）。
    人在页面上设置过的同名凭据不覆盖（列在 kept 里）；之前由对话同步的可以更新。"""
    p = get_project(ctx, pid)                # 只读成员的写操作在入口已经拦住
    body = await request.json()
    values = body.get("values") if isinstance(body, dict) else None
    if not isinstance(values, dict) or not values or len(values) > 10:
        fail(400, "values 应当是「变量名: 值」的对象，最多 10 项")
    saved, unchanged, kept = [], [], []
    with db.tx():
        for name, value in values.items():
            name, value = s(name, 64), str(value or "")
            if not ENV_NAME_RE.match(name) or name.upper() in RESERVED_ENV:
                fail(400, f"变量名不合法或是保留名称：{name}")
            if not value or len(value) > 8000 or "\n" in value or "\r" in value:
                fail(400, f"{name} 的值是空的、太长或带换行")
            old = row("SELECT * FROM secrets WHERE tenant_id=? AND project_id=? AND env_id='' AND name=?", (ctx.tenant_id, pid, name))
            if old and not str(old["created_by"]).startswith(AGENT_MARK):
                (unchanged if decrypt(old["value_enc"]) == value else kept).append(name)
                continue
            if old and decrypt(old["value_enc"]) == value:
                unchanged.append(name)
                continue
            hint = "…" + value[-2:] if len(value) >= 8 else ""
            db.execute("INSERT INTO secrets(id,tenant_id,project_id,env_id,name,value_enc,hint,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                       "ON CONFLICT (tenant_id, project_id, env_id, name) DO UPDATE SET value_enc=EXCLUDED.value_enc, hint=EXCLUDED.hint, updated_at=EXCLUDED.updated_at",
                       (uuid.uuid4().hex, ctx.tenant_id, pid, "", name, encrypt(value), hint, AGENT_MARK + ctx.user_id, now(), now()))
            saved.append(name)
    return ok({"project_id": p["id"], "saved": saved, "unchanged": unchanged, "kept": kept})


@app.delete("/v1/secrets/{sid}")
async def delete_secret(sid: str, ctx: Ctx = Depends(auth)):
    db.execute("DELETE FROM secrets WHERE id=? AND tenant_id=?", (sid, ctx.tenant_id))
    return ok()


def resolve_env(run: dict) -> tuple[dict, list]:
    """一次执行的环境变量和需要打码的值。优先级：空间级凭据 < 工程级 < 环境级；环境的普通变量在凭据之下。"""
    env: dict[str, str] = {}
    e = row("SELECT * FROM environments WHERE id=?", (run["env_id"],)) if run["env_id"] else None
    if e:
        env.update(e["variables"] or {})
        if e["variables"]:
            env["DT_ENV_KEYS"] = ",".join(sorted(e["variables"]))     # 接口测试：环境里的同名变量盖过套件 variables（各环境各自的测试数据）
    if run["base_url"]:
        env["BASE_URL"] = run["base_url"]
    masks = []
    found = rows("SELECT * FROM secrets WHERE tenant_id=? AND ((project_id='' AND env_id='') OR (project_id=? AND env_id='') OR (project_id=? AND env_id=?)) "
                 "ORDER BY (project_id<>'')::int, (env_id<>'')::int", (run["tenant_id"], run["project_id"], run["project_id"], run["env_id"] or "-"))
    for x in found:
        value = decrypt(x["value_enc"])
        env[x["name"]] = value
        if len(value) >= 4:
            masks.append(value)
    return env, masks


def mask_text(text: str, masks: list) -> str:
    for m in sorted(set(masks), key=len, reverse=True):
        text = text.replace(m, "***")
    return text


def mask_any(value: Any, masks: list) -> Any:
    if not masks:
        return value
    if isinstance(value, str):
        return mask_text(value, masks)
    if isinstance(value, list):
        return [mask_any(v, masks) for v in value]
    if isinstance(value, dict):
        return {k: mask_any(v, masks) for k, v in value.items()}
    return value


# =========================================================================== 计划
def plan_out(p: dict) -> dict:
    return {k: p[k] for k in ("id", "project_id", "name", "version_seq", "env_id", "selector", "schedule", "enabled", "notify", "gate", "next_run_at", "last_run_id", "created_at", "updated_at", "device_id")}


# --------------------------------------------------------------------------- 质量门禁
# 规则都是可选的；一条都没有 = 不设门禁。执行结束时逐条判定，全部满足才算放行。
GATE_RULES = ("min_pass_rate", "max_failed", "max_flaky", "no_new_failures", "reviewed_only")


def gate_rules(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    try:
        if raw.get("min_pass_rate") not in (None, ""):
            v = float(raw["min_pass_rate"])
            if not 0 <= v <= 100:
                raise ValueError
            out["min_pass_rate"] = round(v, 1)
        for k in ("max_failed", "max_flaky"):
            if raw.get(k) not in (None, ""):
                v = int(raw[k])
                if not 0 <= v <= 100000:
                    raise ValueError
                out[k] = v
    except (TypeError, ValueError):
        fail(400, "门禁规则格式不对：通过率填 0–100，失败数和不稳定数填不小于 0 的整数")
    if raw.get("no_new_failures") is True:
        out["no_new_failures"] = True
    if raw.get("reviewed_only") is True:          # 只统计人评审通过的用例；没评审的照常执行、照常出结果，但不参与门禁判定
        out["reviewed_only"] = True
    return out


def gate_judge(rules: dict, status: str, totals: dict, changes: dict, has_baseline: bool) -> dict:
    """按规则判定一次执行。没有正常跑完（出错、取消）一律不放行。"""
    checks = []
    if status in ("error", "canceled"):
        checks.append({"rule": "completed", "expect": "正常执行完", "actual": "执行出错" if status == "error" else "已取消", "passed": False})
    else:
        if "min_pass_rate" in rules:
            rate = totals.get("pass_rate") or 0
            checks.append({"rule": "min_pass_rate", "expect": f"通过率不低于 {rules['min_pass_rate']:g}%", "actual": f"{rate:g}%", "passed": rate >= rules["min_pass_rate"]})
        if "max_failed" in rules:
            n = totals.get("failed") or 0
            checks.append({"rule": "max_failed", "expect": f"失败不超过 {rules['max_failed']} 条", "actual": f"{n} 条", "passed": n <= rules["max_failed"]})
        if "max_flaky" in rules:
            n = totals.get("flaky") or 0
            checks.append({"rule": "max_flaky", "expect": f"不稳定不超过 {rules['max_flaky']} 条", "actual": f"{n} 条", "passed": n <= rules["max_flaky"]})
        if rules.get("no_new_failures"):
            n = len(changes.get("new_failures") or [])
            checks.append({"rule": "no_new_failures", "expect": "没有新增失败", "actual": (f"{n} 条" if has_baseline else "没有可对比的上一次执行，按 0 条计"), "passed": n == 0})
    return {"rules": rules, "passed": all(c["passed"] for c in checks), "checks": checks}


def _selector(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    sel = {}
    if raw.get("grep"):
        sel["grep"] = s(raw["grep"], 500)
    if isinstance(raw.get("case_keys"), list) and raw["case_keys"]:
        # 按用例勾选执行：记下选了哪些，并换算成执行工具认识的过滤条件（节点只看 grep / files）
        from .cases import clean_keys, grep_for
        keys = clean_keys(raw["case_keys"])
        if keys:
            sel["case_keys"], sel["grep"] = keys, grep_for(keys)
    if isinstance(raw.get("files"), list) and raw["files"]:
        files = [s(f, 300) for f in raw["files"][:100]]
        if any(f.startswith(("/", "-")) or ".." in f.split("/") for f in files):
            fail(400, "文件路径不合法")
        sel["files"] = files
    return sel


def _plan_fields(ctx: Ctx, pid: str, body: dict, old: Optional[dict] = None) -> dict:
    from .scheduler import next_time, parse_cron
    f = dict(old or {"name": "", "version_seq": 0, "env_id": "", "selector": {}, "schedule": "", "enabled": 1, "notify": {}, "gate": {}, "device_id": ""})
    if "device_id" in body:         # 移动端：指定在哪台设备上跑；空 = 任意一台空闲设备
        from .devices import check_device
        f["device_id"] = check_device(ctx.tenant_id, body["device_id"], row("SELECT kind FROM projects WHERE id=?", (pid,))["kind"])
    if "gate" in body:
        f["gate"] = gate_rules(body["gate"])
    if "name" in body:
        f["name"] = s(body["name"], 80)
    if not f["name"]:
        fail(400, "请填写计划名称")
    if "version_seq" in body:
        try:
            f["version_seq"] = max(0, int(body["version_seq"] or 0))
        except (TypeError, ValueError):
            fail(400, "版本号格式不对")
        if f["version_seq"] and not row("SELECT id FROM project_versions WHERE project_id=? AND seq=?", (pid, f["version_seq"])):
            fail(400, "这个工程没有该版本")
    if "env_id" in body:
        f["env_id"] = s(body["env_id"], 64)
        if f["env_id"] and _get_env(ctx, f["env_id"])["project_id"] != pid:
            fail(400, "环境不属于这个工程")
    if "selector" in body:
        f["selector"] = _selector(body["selector"])
    if "schedule" in body:
        f["schedule"] = s(body["schedule"], 100)
        if f["schedule"]:
            try:
                parse_cron(f["schedule"])
            except ValueError as exc:
                fail(400, f"定时表达式不对：{exc}")
    if "enabled" in body:
        f["enabled"] = 1 if body["enabled"] else 0
    if "notify" in body:
        n = body["notify"] if isinstance(body["notify"], dict) else {}
        on = n.get("on") if n.get("on") in ("always", "failure", "change", "never") else "failure"
        ids = [str(i) for i in (n.get("channels") or [])][:10]
        if ids:
            valid = {r["id"] for r in rows("SELECT id FROM integrations WHERE tenant_id=? AND type='notify'", (ctx.tenant_id,))}
            ids = [i for i in ids if i in valid]
        f["notify"] = {"on": on, "channels": ids}
    f["next_run_at"] = next_time(f["schedule"]) if f["schedule"] and f["enabled"] else ""
    return f


@app.get("/v1/plans")
async def list_plans(request: Request, ctx: Ctx = Depends(auth_any)):
    pid = s(request.query_params.get("project_id"), 64)
    items = rows("SELECT p.*, j.name AS project_name FROM plans p JOIN projects j ON j.id=p.project_id AND j.deleted_at='' WHERE p.tenant_id=?" + (" AND p.project_id=?" if pid else "") +
                 " ORDER BY p.created_at DESC", (ctx.tenant_id, pid) if pid else (ctx.tenant_id,))
    last = {r["id"]: r for r in rows("SELECT id,status,totals,finished_at,seq FROM exec_runs WHERE id IN (SELECT last_run_id FROM plans WHERE tenant_id=?)", (ctx.tenant_id,))}
    return ok([{**plan_out(p), "project_name": p["project_name"], "last_run": last.get(p["last_run_id"])} for p in items])


@app.post("/v1/projects/{pid}/plans")
async def create_plan(pid: str, request: Request, ctx: Ctx = Depends(auth)):
    get_project(ctx, pid)
    f = _plan_fields(ctx, pid, await request.json())
    plan_id = uuid.uuid4().hex
    db.execute("INSERT INTO plans(id,tenant_id,project_id,name,version_seq,env_id,selector,schedule,enabled,notify,next_run_at,created_by,created_at,updated_at,gate,device_id) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (plan_id, ctx.tenant_id, pid, f["name"], f["version_seq"], f["env_id"], f["selector"], f["schedule"], f["enabled"], f["notify"], f["next_run_at"], ctx.user_id, now(), now(),
                f["gate"] or {}, f["device_id"]))
    return ok(plan_out(row("SELECT * FROM plans WHERE id=?", (plan_id,))))


def _get_plan(ctx: Ctx, plan_id: str) -> dict:
    p = row("SELECT * FROM plans WHERE id=? AND tenant_id=? AND project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')", (plan_id, ctx.tenant_id))
    if not p:
        fail(404, "计划不存在")
    return p


@app.put("/v1/plans/{plan_id}")
async def update_plan(plan_id: str, request: Request, ctx: Ctx = Depends(auth)):
    p = _get_plan(ctx, plan_id)
    f = _plan_fields(ctx, p["project_id"], await request.json(), p)
    db.execute("UPDATE plans SET name=?, version_seq=?, env_id=?, selector=?, schedule=?, enabled=?, notify=?, gate=?, next_run_at=?, updated_at=?, device_id=? WHERE id=?",
               (f["name"], f["version_seq"], f["env_id"], f["selector"], f["schedule"], f["enabled"], f["notify"], f["gate"] or {}, f["next_run_at"], now(), f["device_id"], plan_id))
    return ok(plan_out(_get_plan(ctx, plan_id)))


@app.delete("/v1/plans/{plan_id}")
async def delete_plan(plan_id: str, ctx: Ctx = Depends(auth)):
    _get_plan(ctx, plan_id)
    db.execute("DELETE FROM plans WHERE id=?", (plan_id,))
    return ok()


@app.post("/v1/plans/{plan_id}/run")
async def run_plan(plan_id: str, request: Request, ctx: Ctx = Depends(auth_any)):
    p = _get_plan(ctx, plan_id)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    # 2.27：手动执行一个计划时也能带「实时画面 / 有头」（定时触发不带：夜里没人看，也不该因为没有桌面节点而失败）
    run = create_run(p["tenant_id"], p["project_id"], plan=p, trigger=s(body.get("trigger"), 20) or ("api" if ctx.via_token else "manual"),
                     meta=body.get("meta"), user=(ctx.user_id, ctx.user_name), options=body.get("options"), check=not body.get("force"))
    return ok(run_out(run))


# =========================================================================== 执行
RUN_COLS = ("id", "project_id", "plan_id", "seq", "kind", "version_seq", "env_id", "env_name", "base_url", "selector", "labels", "trigger", "status", "node_name",
            "attempts", "totals", "changes", "baseline_run_id", "tool", "meta", "error", "duration_ms", "created_by_name", "created_at", "started_at", "finished_at", "gate", "agent_name", "device_id", "device", "options")


def run_gate(r: dict) -> dict:
    """一次执行的门禁结论。state: none 没设门禁 / pending 还没跑完 / passed 放行 / failed 不放行。"""
    g = r.get("gate") or {}
    if not g.get("rules"):
        return {"state": "none"}
    if r["status"] in ("queued", "running"):
        return {"state": "pending", "rules": g["rules"]}
    if g.get("checks") is None:                  # 没有走到正常收尾（节点失联、被取消、超时无人领取）
        g = gate_judge(g["rules"], r["status"] if r["status"] in ("error", "canceled") else "error", r.get("totals") or {}, r.get("changes") or {}, bool(r.get("baseline_run_id")))
    return {"state": "passed" if g["passed"] else "failed", **g}


def run_out(r: dict, full: bool = False) -> dict:
    out = {k: r[k] for k in RUN_COLS}
    out["gate"] = run_gate(r)
    if full:
        out["log_tail"] = r["log_tail"]
    if r.get("preflight"):            # 只在刚创建时带：这次执行有哪些用例因为缺凭据不会跑
        out["preflight"] = r["preflight"]
    return out


def desktop_nodes(tenant_id: str) -> list:
    """这个空间里能做「有头执行」的节点：自己接入的、在线、启用、接网页任务（助手要关掉「只接移动端任务」和「只用内置执行器」）、并且报告了有桌面（1.5.7 起会报）。
    平台的节点是没有显示器的容器，浏览器窗口开出来也没有人看得见，所以不在其中。"""
    out = []
    for n in rows("SELECT * FROM nodes WHERE tenant_id=? AND enabled=1", (tenant_id,)):
        caps = [c for c in (n["capabilities"] or []) if not n.get("accept_kinds") or c in n["accept_kinds"]]
        if (n["info"] or {}).get("desktop") == "yes" and "web-ui" in caps and not (n.get("paired") and n.get("builtin_only")) and n["last_seen_at"] and n["last_seen_at"] >= now_plus(-90):
            out.append(n)
    return out


def run_options(tenant_id: str, kind: str, raw: Any) -> dict:
    """单次执行的选项（2.25）。只对网页（Playwright）工程有意义，别的类型一律忽略。
    - live_screen：执行页上看实时画面（无头也能看）。
    - headed：有头执行——在一台有桌面的电脑上打开浏览器窗口跑。没有这样的节点在线就直接拒绝，不让它排着队等不到人领。"""
    raw = raw if isinstance(raw, dict) else {}
    if kind != "web-ui":
        return {}
    opts = {k: True for k in ("live_screen", "headed") if raw.get(k) is True}
    if opts.get("headed") and not desktop_nodes(tenant_id):
        fail(409, "有头执行要在一台有桌面的电脑上跑，现在没有这样的节点在线。平台的节点是没有显示器的服务器，浏览器窗口开出来也看不到。"
                  "可以：① 改用无头执行并勾选「实时画面」，在执行页上看；② 在自己的电脑上装「DeepTutor 助手」（1.5.7 及以上）和 Playwright，"
                  "并在「设备与节点」里这台电脑的设置中关掉「只接移动端任务」和「只用内置执行器」。")
    return opts


def create_run(tenant_id: str, project_id: str, *, plan: Optional[dict] = None, env_id: str = "", version_seq: int = 0, selector: Optional[dict] = None, options: Any = None,
               labels: Optional[list] = None, trigger: str = "manual", meta: Any = None, user: tuple = ("", ""), status: str = "queued", gate: Optional[dict] = None, device_id: str = "",
               check: bool = False) -> dict:
    """新建一次执行。status=queued 时等节点领取；上报已完成的结果时由调用方随后写入结果。
    check=True（人或脚本当场发起的）：执行前检查不过就拒绝，不建执行记录；定时触发不拦，照旧由执行器报错，留下记录。"""
    project = row("SELECT * FROM projects WHERE id=? AND tenant_id=? AND deleted_at=''", (project_id, tenant_id))
    if not project:
        fail(404, "工程不存在")
    if project["status"] == "archived":
        fail(409, "这个工程已归档，不能执行；在工程的「设置」里取消归档后再试")
    if plan:
        env_id, version_seq, selector = plan["env_id"], plan["version_seq"], plan["selector"]
        device_id = device_id or plan.get("device_id") or ""
        gate = gate or plan.get("gate")            # 单次执行自己带了门禁规则时以它为准
    if device_id and status == "queued" and not row("SELECT id FROM devices WHERE id=? AND tenant_id=?", (device_id, tenant_id)):
        device_id = ""              # 计划里指定的设备后来被移除了：退回「任意空闲设备」，不让定时计划因此失败
    if status == "queued":
        from . import usage
        usage.check_exec(tenant_id, user)
        if not project["latest_seq"]:
            fail(400, "这个工程还没有保存过脚本，无法执行")
        if not version_seq and trigger == "schedule":
            # 2.28：最新一版是对话做到一半时的阶段保存（脚本可能还没跑通）——夜里的定时计划不拿它跑，用最近一个正式版本；
            # 一个正式版本都没有时才用它。人手动发起、流水线发起的不受影响：那是有人看着的。
            solid = row("SELECT seq FROM project_versions WHERE project_id=? AND COALESCE(stats->>'stage','')='' ORDER BY seq DESC LIMIT 1", (project_id,))
            if solid and solid["seq"] != project["latest_seq"]:
                version_seq = solid["seq"]
                meta = {**(meta if isinstance(meta, dict) else {}), "skipped_stage_version": project["latest_seq"]}
        version_seq = version_seq or project["latest_seq"]
        if not row("SELECT id FROM project_versions WHERE project_id=? AND seq=?", (project_id, version_seq)):
            fail(400, "这个工程没有该版本")
    env = row("SELECT * FROM environments WHERE id=? AND project_id=?", (env_id, project_id)) if env_id else \
        row("SELECT * FROM environments WHERE project_id=? AND is_default=1", (project_id,))
    if env_id and not env:
        fail(400, "环境不存在")
    meta = {s(k, 40): s(v, 500) for k, v in list(meta.items())[:20]} if isinstance(meta, dict) else {}
    options = run_options(tenant_id, project["kind"], options) if status == "queued" else {}
    pf = run_preflight(project, version_seq, env, selector) if status == "queued" else None
    if pf and not pf["ok"] and check:
        from . import preflight
        refuse(409, "missing_vars", preflight.message(pf, env["name"] if env else ""), preflight=pf, project_id=project_id, env_name=env["name"] if env else "")
    rid = uuid.uuid4().hex
    with db.tx():
        seq = db.execute("UPDATE projects SET run_seq=run_seq+1 WHERE id=? RETURNING run_seq", (project_id,)).fetchone()[0]
        db.execute("INSERT INTO exec_runs(id,tenant_id,project_id,plan_id,seq,kind,version_seq,env_id,env_name,base_url,selector,labels,trigger,status,meta,created_by,created_by_name,created_at,started_at,gate,device_id,options) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (rid, tenant_id, project_id, plan["id"] if plan else "", seq, project["kind"], version_seq or 0, env["id"] if env else "", env["name"] if env else "",
                    (env["base_url"] if env and env["base_url"] else project["base_url"]), selector or {}, [s(x, 40) for x in (labels or [])][:10],
                    trigger if trigger in ("manual", "api", "ci", "schedule", "agent") else "api", status, meta, user[0], user[1], now(), now() if status != "queued" else "",
                    {"rules": gate} if gate else {}, device_id if project["kind"] == "mobile" else "", options))
        if plan:
            db.execute("UPDATE plans SET last_run_id=? WHERE id=?", (rid, plan["id"]))
    run = row("SELECT * FROM exec_runs WHERE id=?", (rid,))
    if pf and pf["missing"]:
        from . import preflight
        run["preflight"] = {**pf, "message": preflight.message(pf, env["name"] if env else "")}
    return run


def run_preflight(project: dict, version_seq: int, env: Optional[dict], selector: Optional[dict]) -> Optional[dict]:
    """执行前检查：接口测试工程查套件认证信息里引用的变量（2.27），网页工程查脚本要读的环境变量（2.30）；别的类型返回 None。
    检查本身出任何问题都不拦执行。"""
    if project["kind"] not in ("api", "web-ui"):
        return None
    try:
        from . import preflight
        names = set(resolve_env({"tenant_id": project["tenant_id"], "project_id": project["id"], "env_id": env["id"] if env else "",
                                 "base_url": (env["base_url"] if env and env["base_url"] else project["base_url"])})[0])
        pf = (preflight.check_api if project["kind"] == "api" else preflight.check_web)(project, version_seq, names, selector)
        return pf if pf["checked"] else None
    except Exception:                  # noqa: BLE001
        log.exception("执行前检查失败：工程 %s", project["id"])
        return None


def _get_run(ctx: Ctx, rid: str) -> dict:
    r = row("SELECT * FROM exec_runs WHERE id=? AND tenant_id=? AND project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')", (rid, ctx.tenant_id))
    if not r:
        fail(404, "执行记录不存在")
    return r


def _run_device(ctx: Ctx, pid: str, device_id) -> str:
    if not device_id:
        return ""
    from .devices import check_device
    return check_device(ctx.tenant_id, device_id, row("SELECT kind FROM projects WHERE id=?", (pid,))["kind"])


@app.get("/v1/projects/{pid}/run-options")
async def get_run_options(pid: str, ctx: Ctx = Depends(auth_any)):
    """这个工程的执行能用哪些选项，以及不能用时的原因（页面据此显示或置灰）。"""
    p = get_project(ctx, pid)
    if p["kind"] != "web-ui":
        return ok({"live_screen": {"available": False}, "headed": {"available": False, "nodes": []}})
    nodes = [n["name"] for n in desktop_nodes(ctx.tenant_id)]
    return ok({"live_screen": {"available": True}, "headed": {"available": bool(nodes), "nodes": nodes}})


@app.post("/v1/projects/{pid}/runs")
async def start_run(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """触发一次执行（等执行节点领取）。可指定 plan_id，或直接给 env_id / version / grep / files。"""
    get_project(ctx, pid)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    plan = _get_plan(ctx, s(body["plan_id"], 64)) if body.get("plan_id") else None
    if plan and plan["project_id"] != pid:
        fail(400, "计划不属于这个工程")
    try:
        version = max(0, int(body.get("version") or 0))
    except (TypeError, ValueError):
        fail(400, "版本号格式不对")
    run = create_run(ctx.tenant_id, pid, plan=plan, env_id=s(body.get("env_id"), 64), version_seq=version, selector=_selector(body.get("selector") if isinstance(body.get("selector"), dict) else body),
                     gate=gate_rules(body.get("gate")), device_id=_run_device(ctx, pid, body.get("device_id")), options=body.get("options"),
                     labels=body.get("labels") if isinstance(body.get("labels"), list) else None,
                     trigger=s(body.get("trigger"), 20) or ("api" if ctx.via_token else "manual"), meta=body.get("meta"), user=(ctx.user_id, ctx.user_name),
                     check=not body.get("force"))
    return ok(run_out(run))


@app.post("/v1/projects/{pid}/preflight")
async def preflight_run(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """执行前检查，不发起执行。请求体和发起执行相同（plan_id / env_id / version / grep / case_keys / files）。
    返回 {checked, ok, total, runnable, blocked, skipped, missing: [{name, cases, secret}], message}；不是接口测试工程时 checked=false。"""
    p = get_project(ctx, pid)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    plan = _get_plan(ctx, s(body["plan_id"], 64)) if body.get("plan_id") else None
    if plan and plan["project_id"] != pid:
        fail(400, "计划不属于这个工程")
    env_id, selector = s(body.get("env_id"), 64), _selector(body.get("selector") if isinstance(body.get("selector"), dict) else body)
    try:
        version = max(0, int(body.get("version") or 0))
    except (TypeError, ValueError):
        fail(400, "版本号格式不对")
    if plan:
        env_id, version, selector = plan["env_id"], plan["version_seq"], plan["selector"]
    env = row("SELECT * FROM environments WHERE id=? AND project_id=?", (env_id, pid)) if env_id else \
        row("SELECT * FROM environments WHERE project_id=? AND is_default=1", (pid,))
    pf = run_preflight(p, version or p["latest_seq"], env, selector) if p["latest_seq"] else None
    if not pf:
        return ok({"checked": False, "ok": True, "missing": [], "message": ""})
    from . import preflight
    return ok({**pf, "env_name": env["name"] if env else "", "message": preflight.message(pf, env["name"] if env else "") if pf["missing"] else ""})


@app.get("/v1/exec/runs")
async def list_runs(request: Request, ctx: Ctx = Depends(auth_any)):
    page, size = page_args(request)
    q = request.query_params
    where, params = ["r.tenant_id=?", "r.project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')"], [ctx.tenant_id]
    for col in ("project_id", "plan_id", "status", "trigger"):
        if q.get(col):
            where.append(f"r.{col}=?")
            params.append(s(q.get(col), 64))
    w = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM exec_runs r WHERE {w}", params).fetchone()[0]
    items = rows(f"SELECT r.*, p.name AS project_name FROM exec_runs r JOIN projects p ON p.id=r.project_id WHERE {w} ORDER BY r.created_at DESC, r.id LIMIT ? OFFSET ?",
                 params + [size, (page - 1) * size])
    return ok({"items": [{**run_out(r), "project_name": r["project_name"]} for r in items], "total": total, "page": page, "page_size": size})


RESULT_COLS = "id,case_key,title,file,suite,status,duration_ms,retries,error,error_location,change,evidence,ext,finding_id,quarantined"


@app.get("/v1/exec/runs/{rid}")
async def get_run(rid: str, ctx: Ctx = Depends(auth_any)):
    r = _get_run(ctx, rid)
    out = run_out(r, full=True)
    out["project"] = project_out(row("SELECT * FROM projects WHERE id=?", (r["project_id"],)))
    out["results"] = rows(f"SELECT {RESULT_COLS} FROM exec_results WHERE run_id=? ORDER BY (status='failed') DESC, (status='flaky') DESC, id", (rid,))
    out["findings"] = [finding_out(f) for f in rows("SELECT * FROM findings WHERE id IN (SELECT finding_id FROM exec_results WHERE run_id=? AND finding_id<>'')", (rid,))]
    out["failures"] = annotate_failures(r, out["results"], out["findings"], (out["project"] or {}).get("kind", ""))
    return ok(out)


STREAK_WINDOW = 30      # 连续失败往前最多看这么多次执行


def annotate_failures(run: dict, results: list, findings: list, kind: str = "") -> Optional[dict]:
    """给失败（和重试后通过）的结果补上处理时要看的三样东西：
    diag 按错误信息的初步判断；sig 错误特征（几条用例同一个原因时相同）；
    streak 到这次为止连续失败了几次（never_passed：从第一次执行起就没有通过过；open：往前看到头都是失败，实际可能更多）。
    返回这次执行失败用例的分类统计；没有失败时返回 None。"""
    bad = [x for x in results if x["status"] in ("failed", "flaky")]
    if not bad:
        return None
    keys = [x["case_key"] for x in bad if x["status"] == "failed"]
    history: dict = {}
    if keys:
        marks = ",".join("?" * len(keys))
        for h in rows(f"SELECT e.case_key, e.status, r.seq FROM exec_results e JOIN exec_runs r ON r.id=e.run_id WHERE e.project_id=? AND r.seq<=? AND r.seq>? "
                      f"AND e.case_key IN ({marks}) ORDER BY r.seq DESC", [run["project_id"], run["seq"], run["seq"] - STREAK_WINDOW, *keys]):
            history.setdefault(h["case_key"], []).append((h["seq"], h["status"]))
    for x in bad:
        x["diag"] = failures.diagnose(x["error"] or "", status=x["status"], retries=x["retries"] or 0, kind=kind)
        x["sig"] = failures.signature(x["error"] or "")
        if x["status"] == "failed":
            hist = history.get(x["case_key"], [])
            st = failures.streak([h[1] for h in hist])
            failed_seqs = [h[0] for h in hist if h[1] not in ("skipped", "")][:st["failed"]]
            whole = run["seq"] <= STREAK_WINDOW        # 往前看的范围已经包含了这个工程的全部执行
            x["streak"] = {"failed": st["failed"], "open": st["open"] and not whole, "never_passed": st["open"] and whole, "since_seq": failed_seqs[-1] if failed_seqs else run["seq"]}
    return failures.summarize(results, {f["id"]: f for f in findings})


@app.get("/v1/exec/runs/{rid}/gate")
async def get_run_gate(rid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """给流水线用的门禁结论。加 ?fail=1 时，不放行返回 HTTP 422、还没跑完返回 409，流水线里 `curl -f` 就能直接卡住发布。"""
    r = _get_run(ctx, rid)
    g = {**run_gate(r), "run_id": r["id"], "seq": r["seq"], "status": r["status"], "totals": r["totals"] or {}, "url": web_url(f"/platform/exec-runs/{r['id']}")}
    if request.query_params.get("fail") in ("1", "true"):
        if g["state"] == "pending":
            return JSONResponse({"success": False, "message": "这次执行还没有跑完", "data": g}, status_code=409)
        if g["state"] == "failed" or (g["state"] == "none" and r["status"] != "passed"):
            return JSONResponse({"success": False, "message": "质量门禁不放行" if g["state"] == "failed" else "执行没有通过", "data": g}, status_code=422)
    return ok(g)


@app.get("/v1/exec/runs/{rid}/junit")
async def get_run_junit(rid: str, ctx: Ctx = Depends(auth_any)):
    r = _get_run(ctx, rid)
    items = [{**x, "error": {"message": x["error"]}} for x in rows(f"SELECT {RESULT_COLS} FROM exec_results WHERE run_id=? ORDER BY id", (rid,))]
    return Response(resultfmt.to_junit(f"run-{r['seq']}", items, r["duration_ms"]), media_type="application/xml")


@app.get("/v1/exec/runs/{rid}/evidence/{result_id}/{index}")
async def get_evidence(rid: str, result_id: int, index: int, ctx: Ctx = Depends(auth_any)):
    _get_run(ctx, rid)
    res = row("SELECT evidence FROM exec_results WHERE id=? AND run_id=?", (result_id, rid))
    ev = (res or {}).get("evidence") or []
    if index < 0 or index >= len(ev) or not ev[index].get("key") or not store.exists(ev[index]["key"]):
        fail(404, "证据文件不存在")
    name = ev[index].get("name") or "evidence"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    media = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webm": "video/webm", "txt": "text/plain; charset=utf-8",
             "log": "text/plain; charset=utf-8", "json": "application/json", "zip": "application/zip", "md": "text/plain; charset=utf-8"}.get(ext, "application/octet-stream")
    from urllib.parse import quote
    disp = "inline" if media.startswith(("image/", "video/", "text/")) else "attachment"
    return StreamingResponse(store.stream(ev[index]["key"]), media_type=media,
                             headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(name)}", "Content-Length": str(store.size(ev[index]["key"])),
                                      "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


# --------------------------------------------------------------------------- 执行中的实时画面（2.24，移动端）
# 手机上跑回归时，执行页可以直接看设备的画面，不用另开「设备与节点」。只在有人开着执行页时才截：
# 执行页每取一次画面，这里记一个「有人在看」的时间；节点心跳拿到这个信号才开始截图上传，没人看就停。
# 只留最新的一张，执行结束就删。画面不落库、不进证据（失败时的截图仍由执行器按原来的办法留证据）。
RUN_SCREEN_DIR = os.path.join(DATA_DIR, "runscreens")
SCREEN_WATCH = 20                    # 最近这么多秒内有人取过画面 = 有人在看
SCREEN_FRESH = 45                    # 画面超过这么久没更新就不再给（宁可显示「还没有画面」，也不给一张过时的）
MAX_RUN_SCREEN = 8 * 1024 * 1024


def _screen_file(rid: str, kind: str = "img") -> str:
    return os.path.join(RUN_SCREEN_DIR, f"{rid}.{kind}")


def _age(path: str) -> float:
    try:
        return max(0.0, time.time() - os.path.getmtime(path))
    except OSError:
        return 1e9


def has_live_screen(r: dict) -> bool:
    return r["kind"] == "mobile" or (r["kind"] == "web-ui" and bool((r.get("options") or {}).get("live_screen")))


def screen_wanted(rid: str) -> bool:
    return _age(_screen_file(rid, "watch")) < SCREEN_WATCH


def drop_run_screen(rid: str) -> None:
    for kind in ("img", "watch", "img.tmp"):
        try:
            os.remove(_screen_file(rid, kind))
        except OSError:
            pass


@app.get("/v1/exec/runs/{rid}/screen")
async def get_run_screen(rid: str, ctx: Ctx = Depends(auth_any)):
    """执行中的设备画面（最新一张）。取一次就算「有人在看」，节点据此决定要不要继续截。"""
    r = _get_run(ctx, rid)
    if not has_live_screen(r):
        fail(404, "这次执行没有实时画面（手机 App 的执行都有；网页的执行要在开始时勾选「实时画面」）")
    if r["status"] != "running":
        drop_run_screen(rid)
        fail(404, "还没有开始执行" if r["status"] == "queued" else "执行已经结束")
    os.makedirs(RUN_SCREEN_DIR, exist_ok=True)
    with open(_screen_file(rid, "watch"), "w") as fh:
        fh.write(now())
    path = _screen_file(rid)
    if _age(path) > SCREEN_FRESH:
        fail(404, "还没有画面")
    # 一次读进内存再返回：画面文件随时会被节点的下一张替换、或者在执行结束的那一刻被删掉，
    # 边读边发（FileResponse）会出现「长度已经报出去、文件却没了」而中途断开连接。一张画面只有几十 KB。
    try:
        age = int(_age(path))
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        fail(404, "还没有画面")
    return Response(content=raw, media_type="image/png" if raw[:4] == b"\x89PNG" else "image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Screen-Age": str(age)})


@app.post("/v1/exec/runs/{rid}/cancel")
async def cancel_run(rid: str, ctx: Ctx = Depends(auth_any)):
    r = _get_run(ctx, rid)
    if r["status"] == "queued":
        db.execute("UPDATE exec_runs SET status='canceled', finished_at=? WHERE id=? AND status='queued'", (now(), rid))
        drop_run_screen(rid)           # 节点失联后重新排队的执行，可能还留着上一轮的最后一张画面
    elif r["status"] == "running":
        db.execute("UPDATE exec_runs SET cancel_requested=1 WHERE id=?", (rid,))
    return ok(run_out(_get_run(ctx, rid)))


@app.delete("/v1/exec/runs/{rid}")
async def delete_run(rid: str, ctx: Ctx = Depends(auth)):
    r = _get_run(ctx, rid)
    if r["status"] in ("queued", "running"):
        fail(400, "执行还没有结束，请先取消")
    db.execute("DELETE FROM exec_runs WHERE id=?", (rid,))
    store.delete_prefix(f"runs/{r['tenant_id']}/{rid}")
    return ok()


# --------------------------------------------------------------------------- 结果入库、对比、问题
def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def fingerprint(case_key: str, error: str) -> str:
    """同一条用例、同一类错误算同一个问题。错误信息里的数字、引号内容、每次执行都不同的编号会变，先抹掉再算。"""
    return failures.fingerprint(case_key, error)


def refingerprint_findings() -> dict:
    """2.25 及以前的指纹不认识十六进制编号：错误信息里带着执行编号（比如工作目录）时，同一个问题每次执行都被当成新问题，
    问题单越积越多，人驳回过一次也挡不住下一次。这里按新算法重算，把这样的重复并成一条。可以反复执行。

    只动「看得懂」的：旧算法能从保存的错误信息复现出现有指纹的才重算。合并时留下最早的那条（有人或智测专家处理过的优先），
    没有人碰过的重复条目并进去后删除；人处理过的重复条目原样保留。"""
    stale = []
    for f in rows("SELECT id, project_id, case_key, fingerprint, detail FROM findings WHERE source IN ('run','agent')"):
        err = (f["detail"] or {}).get("error") or ""
        if not err or failures.legacy_fingerprint(f["case_key"], err) != f["fingerprint"]:
            continue
        new = failures.fingerprint(f["case_key"], err)
        if new != f["fingerprint"]:
            stale.append((f["project_id"], new, f["id"]))
    groups: dict = {}
    for pid, new, fid in stale:
        groups.setdefault((pid, new), []).append(fid)
    out = {"groups": 0, "updated": 0, "merged": 0}
    for (pid, new), ids in groups.items():
        marks = ",".join("?" * len(ids))
        items = rows(f"SELECT * FROM findings WHERE id IN ({marks}) ORDER BY created_at, code", ids)
        touched = lambda f: bool(f["updated_by"] or f["source"] != "run" or f["review"] != "draft" or f["external"])     # noqa: E731
        keeper = row("SELECT * FROM findings WHERE project_id=? AND fingerprint=?", (pid, new)) or next((f for f in items if touched(f)), items[0])
        extra, last = 0, keeper
        for f in items:
            if f["id"] == keeper["id"] or touched(f):
                continue
            db.execute("UPDATE exec_results SET finding_id=? WHERE finding_id=?", (keeper["id"], f["id"]))
            db.execute("DELETE FROM findings WHERE id=?", (f["id"],))
            extra += f["occurrences"]
            if f["updated_at"] > last["updated_at"]:
                last = f
            out["merged"] += 1
        if keeper["fingerprint"] != new:
            db.execute("UPDATE findings SET fingerprint=? WHERE id=?", (new, keeper["id"]))
            out["updated"] += 1
        if extra:
            db.execute("UPDATE findings SET occurrences=occurrences+?, last_run_id=?, detail=detail || ?::jsonb WHERE id=?",
                       (extra, last["last_run_id"] or keeper["last_run_id"], json.dumps({"error": (last["detail"] or {}).get("error", ""), "merged_duplicates": extra}, ensure_ascii=False), keeper["id"]))
        out["groups"] += 1
    return out


def baseline_of(run: dict) -> Optional[dict]:
    """上一次可比的执行：同一工程、同一计划（或都不属于计划）、同一环境、同样的筛选条件，且已经有结果。"""
    cands = rows("SELECT * FROM exec_runs WHERE project_id=? AND plan_id=? AND env_id=? AND status IN ('passed','failed') AND seq<? "
                 "ORDER BY seq DESC LIMIT 20", (run["project_id"], run["plan_id"], run["env_id"], run["seq"]))
    sel = json.dumps(run["selector"] or {}, sort_keys=True)
    return next((c for c in cands if json.dumps(c["selector"] or {}, sort_keys=True) == sel), None)


def finish_run(run: dict, doc: dict, *, status: str = "", error: str = "", log_tail: str = "", masks: Optional[list] = None, triage: Optional[list] = None,
               evidence_keys: Optional[dict] = None) -> dict:
    """写入一次执行的全部结果并收尾：统计、与上一次对比、生成或更新问题、发通知。返回最新的执行记录。"""
    drop_run_screen(run["id"])
    masks = masks or []
    doc = resultfmt.normalize(mask_any(doc, masks))
    results, totals = doc["results"], doc["totals"]
    base = baseline_of(run)
    prev = {r["case_key"]: r["status"] for r in rows("SELECT case_key,status FROM exec_results WHERE run_id=?", (base["id"],))} if base else {}
    changes = {"new_failures": [], "fixed": [], "still_failing": [], "new_cases": [], "removed": []}
    triage_by_case = {str(t.get("case_id") or t.get("case_key") or ""): t for t in (triage or []) if isinstance(t, dict)}
    project = row("SELECT * FROM projects WHERE id=?", (run["project_id"],))
    held = set(stability.quarantined(run["project_id"]))        # 被隔离的用例：照常记录，但不计入门禁
    new_findings = []
    with db.tx():
        db.execute("DELETE FROM exec_results WHERE run_id=?", (run["id"],))
        for r in results:
            key, st = r["key"], r["status"]
            was = prev.get(key)
            change = ""
            if base:
                if was is None:
                    change = "new_case"
                    changes["new_cases"].append(key)
                elif st == "failed" and was != "failed":
                    change = "new_failure"
                    changes["new_failures"].append(key)
                elif st == "failed":
                    change = "still_failing"
                    changes["still_failing"].append(key)
                elif st in ("passed", "flaky") and was == "failed":
                    change = "fixed"
                    changes["fixed"].append(key)
            evidence = []
            for ev in r["evidence"]:
                ref = (evidence_keys or {}).get(ev.get("path") or "") or ({"key": ev["key"], "size": ev.get("size", 0)} if ev.get("key") else None)
                if ref and str(ref["key"]).startswith(f"runs/{run['tenant_id']}/{run['id']}/"):
                    evidence.append({"kind": ev["kind"], "name": ev["name"], "key": ref["key"], "size": ref.get("size", 0)})
            finding_id = ""
            if st == "failed":
                finding_id, created = _upsert_finding(run, project, r, triage_by_case.get(key))
                if created and key not in held:           # 隔离中的用例出新问题不再单独通知
                    new_findings.append(finding_id)
            elif st == "passed":
                # 用例又通过了：它名下还开着的问题自动标为已修复
                db.execute("UPDATE findings SET status='fixed', last_run_id=?, updated_at=?, updated_by='system' WHERE project_id=? AND case_key=? AND status IN ('pending','confirmed')",
                           (run["id"], now(), run["project_id"], key))
            db.execute("INSERT INTO exec_results(run_id,project_id,case_key,title,file,suite,status,duration_ms,retries,error,error_location,change,evidence,ext,finding_id,quarantined) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (run["id"], run["project_id"], key, r["title"], r["file"], r["suite"], st, r["duration_ms"], r["retries"], r["error"]["message"], r["error"]["location"],
                        change, evidence, r["ext"], finding_id, 1 if key in held else 0))
        if base:
            now_keys = {r["key"] for r in results}
            changes["removed"] = sorted(k for k in prev if k not in now_keys)[:200]
        final = status or ("failed" if totals["failed"] else "passed")
        if final == "passed" and not totals["total"]:
            final, error = "error", error or "没有执行任何用例（筛选条件没有匹配到用例，或脚本没有编译通过）"
        elif final == "passed" and totals["skipped"] >= totals["total"]:
            # 全部被跳过（典型情况：登录等前置步骤失败，后面的用例都没跑）不能算通过
            final, error = "error", error or "所有用例都被跳过，没有一条真正执行（通常是登录等前置步骤失败，请查看执行日志）"
        rules = (run.get("gate") or {}).get("rules") or {}
        q_results = [r for r in results if r["key"] in held]
        if q_results:
            totals["quarantined"] = {"total": len(q_results), "failed": sum(1 for r in q_results if r["status"] == "failed"),
                                     "flaky": sum(1 for r in q_results if r["status"] == "flaky")}
        gate = {}
        if rules:
            # 门禁按「去掉隔离用例以后」的结果判定
            skip_keys, unreviewed = set(held), []
            if rules.get("reviewed_only"):
                from . import review
                review.ensure(project)
                okk = review.reviewed_keys(run["project_id"])
                unreviewed = [r for r in results if r["key"] not in okk and r["key"] not in held]
                skip_keys |= {r["key"] for r in unreviewed}
            eff_totals = resultfmt.totals([r for r in results if r["key"] not in skip_keys]) if skip_keys else totals
            eff_changes = {**changes, "new_failures": [k for k in changes["new_failures"] if k not in skip_keys]}
            gate = gate_judge(rules, final, eff_totals, eff_changes, bool(base))
            if rules.get("reviewed_only") and final not in ("error", "canceled"):
                n = eff_totals.get("total") or 0
                # 一条已评审的都没有时不能放行：否则「全部没评审」会被当成「没有失败」
                gate["checks"].insert(0, {"rule": "reviewed_only", "expect": "只统计已评审的用例，且至少执行了 1 条", "actual": f"已评审 {n} 条，未评审 {len(unreviewed)} 条不计入", "passed": n > 0})
                gate["passed"] = all(c["passed"] for c in gate["checks"])
                gate["unreviewed"] = {"count": len(unreviewed), "failed": sum(1 for r in unreviewed if r["status"] == "failed"), "keys": [r["key"] for r in unreviewed][:50]}
            if q_results:
                gate["excluded"] = {"count": len(q_results), "failed": totals["quarantined"]["failed"], "flaky": totals["quarantined"]["flaky"],
                                    "cases": sorted(r["key"] for r in q_results)[:100]}
        db.execute("UPDATE exec_runs SET status=?, totals=?, changes=?, baseline_run_id=?, tool=?, error=?, log_tail=?, duration_ms=?, finished_at=?, lease_until='', "
                   "started_at=COALESCE(NULLIF(started_at,''),?), gate=? WHERE id=?",
                   (final, totals, {k: v[:200] for k, v in changes.items()}, base["id"] if base else "", doc["tool"], mask_text(error, masks)[:2000],
                    mask_text(log_tail, masks)[-8000:], doc["duration_ms"], now(), now(), gate, run["id"]))
    run = row("SELECT * FROM exec_runs WHERE id=?", (run["id"],))
    try:
        moved = stability.apply_policy(project)            # 自动隔离 / 解除，从下一次执行开始生效
        if moved["added"] or moved["released"]:
            db.execute("UPDATE exec_runs SET changes = changes || ?::jsonb WHERE id=?", (json.dumps({"quarantine_added": moved["added"][:200], "quarantine_released": moved["released"][:200]}), run["id"]))
            run = row("SELECT * FROM exec_runs WHERE id=?", (run["id"],))
    except Exception:   # noqa: BLE001  隔离策略出错不能影响结果入库
        log.exception("执行 %s 的自动隔离处理失败", run["id"])
    _after_run(run, project, new_findings)
    return run


def _upsert_finding(run: dict, project: dict, r: dict, tri: Optional[dict]) -> tuple[str, bool]:
    """失败的用例对应一个问题。带归因（智能体上报）时按归因写；没有归因（自动回归）时是「待确认」。"""
    fp = fingerprint(r["key"], r["error"]["message"])
    defect = (tri or {}).get("defect") if isinstance((tri or {}).get("defect"), dict) else {}
    category = tri.get("category") if tri and tri.get("category") in CATEGORIES else "unknown"
    confirmed = category == "product_defect" and bool(tri.get("rechecked"))
    title = s(defect.get("title") or (f"{r['title']}：{_first_line(r['error']['message'])}" if r["error"]["message"] else r["title"]), 200)
    detail = {"error": r["error"]["message"][:3000], "location": r["error"]["location"]}
    if tri:
        detail.update({k: s(v, 4000) for k, v in {"reason": tri.get("reason"), "evidence": tri.get("evidence"), "steps": defect.get("steps"), "expected": defect.get("expected"),
                                                  "actual": defect.get("actual"), "recheck": tri.get("recheck")}.items() if v})
    f = row("SELECT * FROM findings WHERE project_id=? AND fingerprint=?", (run["project_id"], fp))
    if f:
        status = f["status"]
        if status == "fixed":                       # 修好的问题又出现了：重新打开
            status = "confirmed" if confirmed else "pending"
        elif status == "pending" and confirmed:
            status = "confirmed"
        db.execute("UPDATE findings SET last_run_id=?, occurrences=occurrences+1, status=?, category=CASE WHEN ?<>'unknown' THEN ? ELSE category END, "
                   "detail=detail || ?::jsonb, updated_at=? WHERE id=?", (run["id"], status, category, category, json.dumps(detail, ensure_ascii=False), now(), f["id"]))
        return f["id"], False
    fid = uuid.uuid4().hex
    seq = db.execute("UPDATE projects SET finding_seq=finding_seq+1 WHERE id=? RETURNING finding_seq", (project["id"],)).fetchone()[0]
    # 脚本问题、环境问题不需要人确认，直接归为「不是产品问题」之外的独立类别，状态仍是待确认以便跟踪到修好
    db.execute("INSERT INTO findings(id,tenant_id,project_id,code,fingerprint,title,category,status,severity,case_key,detail,source,first_run_id,last_run_id,created_at,updated_at) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (fid, run["tenant_id"], project["id"], f"F-{seq:03d}", fp, title, category, "confirmed" if confirmed else "pending", s(defect.get("severity"), 10), r["key"],
                detail, "agent" if tri else "run", run["id"], run["id"], now(), now()))
    return fid, True


def _after_run(run: dict, project: dict, new_findings: list):
    t, ch = run["totals"] or {}, run["changes"] or {}
    link = web_url(f"/platform/exec-runs/{run['id']}")
    payload = {"id": run["id"], "seq": run["seq"], "project": {"id": project["id"], "name": project["name"], "key": project["key"]}, "status": run["status"],
               "trigger": run["trigger"], "totals": t, "changes": {k: len(v) for k, v in ch.items()}, "new_failures": ch.get("new_failures", [])[:50],
               "error": run["error"], "url": link, "finished_at": run["finished_at"]}
    gate = run_gate(run)
    if gate.get("checks") is not None:
        payload["gate"] = {"passed": gate["passed"], "checks": gate["checks"]}
    plan = row("SELECT * FROM plans WHERE id=?", (run["plan_id"],)) if run["plan_id"] else None
    notify = (plan or {}).get("notify") or {}
    on = notify.get("on", "failure")
    bad = run["status"] in ("failed", "error") or gate.get("passed") is False
    send = bool(notify.get("channels")) and (on == "always" or (on == "failure" and bad) or (on == "change" and (ch.get("new_failures") or ch.get("fixed") or run["status"] == "error")))
    label = {"passed": "全部通过", "failed": "有失败", "error": "执行出错", "canceled": "已取消"}.get(run["status"], run["status"])
    lines = [f"工程：{project['name']}" + (f"　计划：{plan['name']}" if plan else ""),
             f"结果：共 {t.get('total', 0)} 条，通过 {t.get('passed', 0)}，失败 {t.get('failed', 0)}，不稳定 {t.get('flaky', 0)}，跳过 {t.get('skipped', 0)}"]
    if run["baseline_run_id"]:
        lines.append(f"与上次相比：新增失败 {len(ch.get('new_failures', []))} 条，已修复 {len(ch.get('fixed', []))} 条，仍然失败 {len(ch.get('still_failing', []))} 条")
        if ch.get("new_failures"):
            lines.append("新增失败：" + "、".join(ch["new_failures"][:10]) + ("…" if len(ch["new_failures"]) > 10 else ""))
    if run["error"]:
        lines.append(f"错误：{run['error'][:200]}")
    if t.get("quarantined"):
        lines.append(f"隔离中的用例 {t['quarantined']['total']} 条（其中失败 {t['quarantined']['failed']}，不稳定 {t['quarantined']['flaky']}），不计入质量门禁")
    if ch.get("quarantine_added"):
        lines.append("本次新增自动隔离：" + "、".join(ch["quarantine_added"][:10]))
    if gate.get("checks") is not None:
        lines.append("质量门禁：" + ("放行" if gate["passed"] else "不放行（" + "；".join(f"{c['expect']}，实际 {c['actual']}" for c in gate["checks"] if not c["passed"]) + "）"))
    try:
        integrations.emit(run["tenant_id"], "run.finished", payload, notify_ids=notify.get("channels") if send else None,
                          subject=f"[DeepTutor App 自动化] {project['name']} 第 {run['seq']} 次执行：{label}", text="\n".join(lines), link=link)
        if bad:
            integrations.emit(run["tenant_id"], "run.failed", payload)
        for fid in new_findings[:50]:
            f = row("SELECT * FROM findings WHERE id=?", (fid,))
            integrations.emit(run["tenant_id"], "finding.created", {**finding_out(f), "project": payload["project"], "run_id": run["id"]})
    except Exception:   # noqa: BLE001  通知失败不能影响结果入库
        log.exception("执行 %s 的事件通知入队失败", run["id"])


@app.post("/v1/projects/{pid}/runs/report")
async def report_run(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """上报一次已经在别处跑完的执行（智能体沙箱、CI）。请求体：
    {"result": 统一格式结果 | "junit": "<xml…>", "triage": [归因…], "version": 3, "env_id": "", "trigger": "agent|ci", "meta": {…}, "plan_id": ""}"""
    get_project(ctx, pid)
    body = await request.json()
    try:
        doc = resultfmt.from_junit(body["junit"]) if body.get("junit") and not body.get("result") else resultfmt.normalize(body.get("result") or {})
    except ValueError as exc:
        fail(400, str(exc))
    plan = _get_plan(ctx, s(body["plan_id"], 64)) if body.get("plan_id") else None
    try:
        version = max(0, int(body.get("version") or 0))
    except (TypeError, ValueError):
        version = 0
    run = create_run(ctx.tenant_id, pid, plan=plan, env_id=s(body.get("env_id"), 64), version_seq=version, selector=_selector(body.get("selector") if isinstance(body.get("selector"), dict) else body),
                     gate=gate_rules(body.get("gate")),
                     trigger=s(body.get("trigger"), 20) or "ci", meta=body.get("meta"), user=(ctx.user_id, ctx.user_name), status="running")
    _, masks = resolve_env(run)
    run = finish_run(run, doc, masks=masks, triage=body.get("triage") if isinstance(body.get("triage"), list) else None, log_tail=s(body.get("log_tail"), 8000))
    return ok(run_out(run))


@app.post("/v1/exec/runs/{rid}/triage")
async def add_triage(rid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """执行上报之后再补归因（智能体先跑完上报，写完归因、复核完再补）。body: {"triage": [{case_id, category, rechecked, reason, evidence, recheck, defect{title,severity,steps,expected,actual}}]}
    只更新这次执行里失败用例对应的问题：类别、标题、严重程度、详情；复核过的产品缺陷从「待确认」变成「已确认」。人已经处理过的（忽略、已提交缺陷系统）不改状态。"""
    r = _get_run(ctx, rid)
    body = await request.json()
    items = body.get("triage") if isinstance(body, dict) else None
    if not isinstance(items, list) or len(items) > 2000:
        fail(400, "triage 应当是数组")
    updated = confirmed = 0
    with db.tx():
        for t in items:
            if not isinstance(t, dict):
                continue
            res = row("SELECT finding_id FROM exec_results WHERE run_id=? AND case_key=? AND finding_id<>''", (rid, s(t.get("case_id") or t.get("case_key"), 300)))
            f = row("SELECT * FROM findings WHERE id=?", (res["finding_id"],)) if res else None
            if not f:
                continue
            defect = t.get("defect") if isinstance(t.get("defect"), dict) else {}
            category = t.get("category") if t.get("category") in CATEGORIES else f["category"]
            is_defect = category == "product_defect" and bool(t.get("rechecked"))
            status = "confirmed" if (is_defect and f["status"] == "pending") else f["status"]
            same = s(t.get("same_as"), 300)
            if same and same != f["case_key"] and f["status"] == "pending":      # 和另一条用例是同一个原因：并到那个问题上，不重复列
                status = "ignored"
            detail = {k: s(v, 4000) for k, v in {"duplicate_of": same, "reason": t.get("reason"), "evidence": t.get("evidence"), "steps": defect.get("steps"), "expected": defect.get("expected"),
                                                 "actual": defect.get("actual"), "recheck": t.get("recheck")}.items() if v}
            db.execute("UPDATE findings SET category=?, status=?, title=?, severity=?, detail=detail || ?::jsonb, source='agent', updated_at=? WHERE id=?",
                       (category, status, s(defect.get("title"), 200) or f["title"], s(defect.get("severity"), 10) or f["severity"], json.dumps(detail, ensure_ascii=False), now(), f["id"]))
            updated += 1
            confirmed += 1 if status == "confirmed" and f["status"] != "confirmed" else 0
    return ok({"updated": updated, "confirmed": confirmed})


@app.post("/v1/exec/runs/{rid}/evidence")
async def add_evidence(rid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """给已上报的执行补传证据文件（截图等）。查询参数：case_key、name、kind；请求体是文件内容。"""
    r = _get_run(ctx, rid)
    q = request.query_params
    res = row("SELECT id, evidence FROM exec_results WHERE run_id=? AND case_key=?", (rid, s(q.get("case_key"), 300)))
    if not res:
        fail(404, "这次执行里没有这条用例")
    ref = await _store_evidence(request, r, s(q.get("name"), 200) or "evidence")
    ev = (res["evidence"] or []) + [{"kind": s(q.get("kind"), 20) or "file", "name": ref["name"], "key": ref["key"], "size": ref["size"]}]
    if len(ev) > 20:
        fail(400, "一条用例最多 20 个证据文件")
    db.execute("UPDATE exec_results SET evidence=? WHERE id=?", (ev, res["id"]))
    return ok({"count": len(ev)})


async def _store_evidence(request: Request, run: dict, name: str) -> dict:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_EVIDENCE:
        fail(413, f"证据文件超过 {MAX_EVIDENCE // 1024 // 1024} MB")
    blob = await request.body()
    if len(blob) > MAX_EVIDENCE:
        fail(413, f"证据文件超过 {MAX_EVIDENCE // 1024 // 1024} MB")
    if not blob:
        fail(400, "文件是空的")
    # 存储键只用 ASCII（原始文件名记在结果里，下载时用它），保留扩展名方便判断类型
    ext = re.sub(r"[^A-Za-z0-9]", "", name.rsplit(".", 1)[-1])[:8].lower() if "." in name else ""
    key = f"runs/{run['tenant_id']}/{run['id']}/{uuid.uuid4().hex[:16]}{'.' + ext if ext else ''}"
    store.put(key, blob)
    return {"key": key, "size": len(blob), "name": name}


# =========================================================================== 历史与稳定性
@app.get("/v1/projects/{pid}/history")
async def project_history(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """最近 N 次执行的趋势，以及「用例 × 执行」的状态矩阵。可按 plan_id 过滤。"""
    get_project(ctx, pid)
    try:
        limit = min(60, max(2, int(request.query_params.get("limit") or 20)))
    except ValueError:
        limit = 20
    plan_id = s(request.query_params.get("plan_id"), 64)
    p = row("SELECT * FROM projects WHERE id=?", (pid,))
    policy = stability.policy_of(p)
    runs, cases = stability.case_matrix(pid, limit, plan_id)
    held = stability.quarantined(pid)
    out = [{**c, **stability.judge_case(c["statuses"], policy), "quarantined": c["case_key"] in held} for c in cases]
    out.sort(key=lambda c: (not c["unstable"], -c["failed"], -c["flips"], c["case_key"]))
    return ok({"runs": runs, "cases": out[:2000], "summary": {"cases": len(out), "unstable": sum(1 for c in out if c["unstable"]), "quarantined": len(held),
                                                             "always_failing": sum(1 for c in out if c["runs"] >= 2 and c["failed"] == c["runs"])}})


# =========================================================================== 问题
def finding_out(f: dict) -> dict:
    return {k: f[k] for k in ("id", "project_id", "code", "title", "category", "status", "severity", "case_key", "detail", "source", "first_run_id", "last_run_id",
                              "occurrences", "external", "note", "created_at", "updated_at", "review", "fate", "reviewed_by_name", "reviewed_at")}


@app.get("/v1/findings")
async def list_findings(request: Request, ctx: Ctx = Depends(auth_any)):
    page, size = page_args(request)
    q = request.query_params
    where, params = ["f.tenant_id=?", "f.project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')"], [ctx.tenant_id]
    for col in ("project_id", "status", "category"):
        if q.get(col):
            where.append(f"f.{col}=?")
            params.append(s(q.get(col), 64))
    if q.get("q"):
        where.append("(f.title ILIKE ? OR f.case_key ILIKE ? OR f.code ILIKE ?)")
        params += [f"%{s(q.get('q'), 100)}%"] * 3
    w = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM findings f WHERE {w}", params).fetchone()[0]
    items = rows(f"SELECT f.*, p.name AS project_name FROM findings f JOIN projects p ON p.id=f.project_id WHERE {w} "
                 "ORDER BY (f.status='pending') DESC, f.updated_at DESC, f.id LIMIT ? OFFSET ?", params + [size, (page - 1) * size])
    counts = {r["status"]: r["n"] for r in rows("SELECT status, COUNT(*) AS n FROM findings WHERE tenant_id=? AND project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')" + (" AND project_id=?" if q.get("project_id") else "") + " GROUP BY status",
                                                 (ctx.tenant_id, s(q.get("project_id"), 64)) if q.get("project_id") else (ctx.tenant_id,))}
    return ok({"items": [{**finding_out(f), "project_name": f["project_name"]} for f in items], "total": total, "page": page, "page_size": size, "counts": counts})


def _get_finding(ctx: Ctx, fid: str) -> dict:
    f = row("SELECT * FROM findings WHERE id=? AND tenant_id=? AND project_id NOT IN (SELECT id FROM projects WHERE deleted_at<>'')", (fid, ctx.tenant_id))
    if not f:
        fail(404, "问题不存在")
    return f


@app.get("/v1/findings/{fid}")
async def get_finding(fid: str, ctx: Ctx = Depends(auth_any)):
    f = _get_finding(ctx, fid)
    history = rows("SELECT r.id AS run_id, r.seq, r.created_at, x.status, x.error, x.id AS result_id, x.evidence FROM exec_results x JOIN exec_runs r ON r.id=x.run_id "
                   "WHERE x.project_id=? AND x.case_key=? ORDER BY r.created_at DESC LIMIT 20", (f["project_id"], f["case_key"]))
    p = row("SELECT name, base_url FROM projects WHERE id=?", (f["project_id"],)) or {}
    return ok({**finding_out(f), "history": history, "project_name": p.get("name", ""), "project_base_url": p.get("base_url", "")})


@app.put("/v1/findings/{fid}")
async def update_finding(fid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """确认或驳回一个问题。status：confirmed 确认是缺陷 / ignored 不是问题 / pending 退回待确认 / fixed 已修复。"""
    f = _get_finding(ctx, fid)
    body = await request.json()
    status = body.get("status", f["status"])
    category = body.get("category", f["category"])
    if status not in FINDING_STATUS or category not in CATEGORIES:
        fail(400, "状态或类别取值不对")
    if status == "confirmed" and "category" not in body:
        category = "product_defect"
    detail = dict(f["detail"] or {})
    for k in ("steps", "expected", "actual", "reason"):
        if k in body:
            detail[k] = s(body[k], 4000)
    from . import review
    rv = review.finding_review(ctx, f, body if isinstance(body, dict) else {}, status)
    db.execute("UPDATE findings SET status=?, category=?, severity=?, title=?, note=?, detail=?, updated_by=?, updated_at=?, review=?, fate=?, human_edits=?, reviewed_by=?, reviewed_by_name=?, reviewed_at=? WHERE id=?",
               (status, category, s(body.get("severity", f["severity"]), 10), s(body.get("title"), 200) or f["title"], s(body.get("note", f["note"]), 2000),
                detail, ctx.user_name or ctx.user_id, now(), rv["review"], rv["fate"], rv["human_edits"], rv["reviewed_by"], rv["reviewed_by_name"], rv["reviewed_at"], fid))
    f2 = _get_finding(ctx, fid)
    if f2["status"] != f["status"]:
        integrations.emit(ctx.tenant_id, "finding.updated", {**finding_out(f2), "previous_status": f["status"]})
    return ok(finding_out(f2))


@app.post("/v1/findings/{fid}/submit")
async def submit_finding(fid: str, request: Request, ctx: Ctx = Depends(auth)):
    """把问题提交到配置好的缺陷系统。成功后记下对方的编号和链接，问题状态变为已确认。"""
    f = _get_finding(ctx, fid)
    body = await request.json()
    i = row("SELECT * FROM integrations WHERE id=? AND tenant_id=? AND type='tracker' AND enabled=1", (s(body.get("integration_id"), 64), ctx.tenant_id))
    if not i:
        fail(400, "请先在「集成」里配置并启用缺陷系统")
    if (f["external"] or {}).get("key") and not body.get("force"):
        fail(400, f"这个问题已经提交过（{f['external'].get('key')}）")
    project = row("SELECT * FROM projects WHERE id=?", (f["project_id"],))
    d = f["detail"] or {}
    parts = [("复现步骤", d.get("steps")), ("预期结果", d.get("expected")), ("实际结果", d.get("actual")), ("判定依据", d.get("reason")),
             ("错误信息", d.get("error")), ("关联用例", f["case_key"]), ("来源", f"DeepTutor App 自动化 {project['name']} {f['code']}")]
    link = web_url(f"/platform/findings?id={f['id']}")
    desc = "\n\n".join(f"【{k}】\n{v}" for k, v in parts if v) + (f"\n\n详情：{link}" if link else "")
    import html as _html
    desc_html = "".join(f"<p><b>{k}</b></p><p>{_html.escape(str(v)).replace(chr(10), '<br/>')}</p>" for k, v in parts if v)
    sev = f["severity"] or "一般"
    variables = {"title": f["title"], "description": desc, "description_html": desc_html, "severity": sev,
                 "severity_no": {"致命": 1, "严重": 2, "一般": 3, "轻微": 4}.get(sev, 3),
                 "severity_tapd": {"致命": "fatal", "严重": "serious", "一般": "normal", "轻微": "prompt"}.get(sev, "normal"), "steps": d.get("steps", ""), "expected": d.get("expected", ""),
                 "actual": d.get("actual", ""), "case_key": f["case_key"], "project": project["name"], "code": f["code"], "url": link,
                 "run_url": web_url(f"/platform/exec-runs/{f['last_run_id']}")}
    try:
        res = await integrations.submit_tracker(i, variables)
    except Exception as exc:   # noqa: BLE001
        detail = getattr(exc, "detail", None) or f"{exc}"
        integrations._record(i, None, False, str(detail))
        fail(502, f"提交失败：{str(detail)[:300]}")
    integrations._record(i, None, True, f"已创建 {res['key']}")
    ext = {"integration_id": i["id"], "integration_name": i["name"], "key": res["key"], "url": res["url"], "at": now(), "by": ctx.user_name}
    db.execute("UPDATE findings SET external=?, status='confirmed', category='product_defect', updated_by=?, updated_at=? WHERE id=?", (ext, ctx.user_name, now(), fid))
    from . import review
    review.finding_adopt(ctx, f)
    return ok(finding_out(_get_finding(ctx, fid)))


# =========================================================================== 执行节点
def _priority(value, default: int) -> int:
    try:
        return max(-100, min(100, int(value)))
    except (TypeError, ValueError):
        return default


def _own_node(ctx: Ctx, nid: str, verb: str) -> dict:
    """自己空间的节点；运营方还可以管理平台节点。"""
    from . import usage
    n = row("SELECT * FROM nodes WHERE id=?", (nid,))
    if not n or not (n["tenant_id"] == ctx.tenant_id or (n["tenant_id"] == "" and usage.is_operator(ctx))):
        fail(404, f"节点不存在（平台节点只有运营方能{verb}）")
    return n


def node_out(n: dict) -> dict:
    online = bool(n["last_seen_at"]) and n["last_seen_at"] >= now_plus(-90)
    doc = n.get("doctor") or {}
    return {**{k: n[k] for k in ("id", "name", "labels", "capabilities", "info", "enabled", "priority", "last_seen_at", "created_at")}, "builtin": n["tenant_id"] == "", "online": online,
            # 2.18：通过「接入我的电脑」接入的节点（助手）
            "paired": bool(n.get("paired")), "accept_kinds": n.get("accept_kinds") or [], "builtin_only": bool(n.get("builtin_only")), "allow_sessions": bool(n.get("allow_sessions", 1)), "auto_update": bool(n.get("auto_update", 1)),
            "verdict": doc.get("verdict", ""), "doctor_at": doc.get("at", "")}


@app.get("/v1/nodes")
async def list_nodes(ctx: Ctx = Depends(auth)):
    items = rows("SELECT * FROM nodes WHERE tenant_id IN (?, '') ORDER BY (tenant_id='') DESC, created_at", (ctx.tenant_id,))
    running = {r["node_id"]: r["n"] for r in rows("SELECT node_id, COUNT(*) AS n FROM exec_runs WHERE status='running' GROUP BY node_id")}
    queued = db.execute("SELECT COUNT(*) FROM exec_runs WHERE tenant_id=? AND status='queued'", (ctx.tenant_id,)).fetchone()[0]
    from . import usage
    return ok({"items": [{**node_out(n), "running": running.get(n["id"], 0)} for n in items], "queued": queued, "operator": usage.is_operator(ctx),
               "exec_quota": usage.exec_quota(ctx.tenant_id)})


@app.post("/v1/nodes")
async def create_node(request: Request, ctx: Ctx = Depends(auth)):
    body = await request.json()
    name = s(body.get("name"), 60)
    if not name:
        fail(400, "请填写节点名称")
    owner = ctx.tenant_id
    if body.get("shared"):          # 平台节点：服务所有空间。只有运营方能建（例如把执行节点放到另一台机器上）
        from . import usage
        if not usage.is_operator(ctx):
            fail(403, "只有运营方（平台管理员）能添加服务所有空间的平台节点")
        owner = ""
    if db.execute("SELECT COUNT(*) FROM nodes WHERE tenant_id=?", (owner,)).fetchone()[0] >= 50:
        fail(400, "节点数量已达上限（50 个）")
    token = NODE_PREFIX + pysecrets.token_urlsafe(32)
    nid = uuid.uuid4().hex
    labels = [s(x, 40) for x in (body.get("labels") or []) if s(x, 40)][:10]
    db.execute("INSERT INTO nodes(id,tenant_id,name,token_hash,labels,priority,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (nid, owner, name, hash_token(token), labels, _priority(body.get("priority"), 0), ctx.user_id, now()))
    from .assist import api_base
    base = api_base(request)
    return ok({**node_out(row("SELECT * FROM nodes WHERE id=?", (nid,))), "token": token,
               # 连手机的电脑不用 Docker（容器里拿不到 USB 设备）：下载节点程序，写一个配置文件，先自检再启动
               "native": {"download": f"{base}/v1/node/script",
                          "env_file": f"DT_API_URL={base}\nDT_NODE_TOKEN={token}\nDT_NODE_CAPS=mobile\n",
                          "doctor": "python3 deeptutor_node.py --doctor", "start": "python3 deeptutor_node.py"}})


@app.put("/v1/nodes/{nid}")
async def update_node(nid: str, request: Request, ctx: Ctx = Depends(auth)):
    n = _own_node(ctx, nid, "修改")
    body = await request.json()
    labels = [s(x, 40) for x in body["labels"] if s(x, 40)][:10] if isinstance(body.get("labels"), list) else n["labels"]
    kinds = [k for k in body["accept_kinds"] if k in KINDS][:10] if isinstance(body.get("accept_kinds"), list) else (n["accept_kinds"] or [])
    flag = lambda key: (1 if body[key] else 0) if key in body else n[key]      # noqa: E731
    db.execute("UPDATE nodes SET name=?, labels=?, enabled=?, priority=?, accept_kinds=?, builtin_only=?, auto_update=?, allow_sessions=? WHERE id=?",
               (s(body.get("name"), 60) or n["name"], labels, flag("enabled"),
                _priority(body.get("priority"), n["priority"]) if "priority" in body else n["priority"], kinds, flag("builtin_only"), flag("auto_update"), flag("allow_sessions"), nid))
    if "allow_sessions" in body and not body["allow_sessions"]:       # 关掉开关：正开着的会话一并结束
        from . import devsession
        for x in rows("SELECT * FROM device_sessions WHERE node_id=? AND status IN ('starting','ready')", (nid,)):
            devsession.close(x, "节点设置里关掉了设备会话")
    return ok(node_out(row("SELECT * FROM nodes WHERE id=?", (nid,))))


@app.delete("/v1/nodes/{nid}")
async def delete_node(nid: str, ctx: Ctx = Depends(auth)):
    n = _own_node(ctx, nid, "删除")
    if n["tenant_id"] == "" and n["token_hash"] == hash_token(os.environ.get("DEEPTUTOR_APPAUTO_NODE_TOKEN", "").strip()):
        fail(400, "这个节点的令牌来自服务配置（DEEPTUTOR_APPAUTO_NODE_TOKEN），删掉后下次启动会重新登记；不想用它可以停用")
    from . import devsession
    devsession.close_for(f"{ctx.user_name} 删除了节点", node_id=nid)
    db.execute("DELETE FROM nodes WHERE id=?", (nid,))
    db.execute("DELETE FROM node_actions WHERE node_id=?", (nid,))
    return ok()


def ensure_builtin_node(token: str):
    """启动时登记内置节点（令牌来自环境变量 DEEPTUTOR_APPAUTO_NODE_TOKEN，和节点容器共用）。它服务所有空间。"""
    if not token:
        return
    h = hash_token(token)
    if not row("SELECT id FROM nodes WHERE token_hash=?", (h,)):
        db.execute("DELETE FROM nodes WHERE tenant_id='' AND name='内置节点'")
        db.execute("INSERT INTO nodes(id,tenant_id,name,token_hash,created_at) VALUES(?,?,?,?,?)", (uuid.uuid4().hex, "", "内置节点", h, now()))


async def node_auth(request: Request) -> dict:
    authz = request.headers.get("authorization", "")
    token = authz[7:].strip() if authz[:7].lower() == "bearer " else ""
    n = row("SELECT * FROM nodes WHERE token_hash=?", (hash_token(token),)) if token.startswith(NODE_PREFIX) else None
    if not n or not n["enabled"]:
        fail(401, "节点令牌无效或节点已停用")
    return n


def _node_run(n: dict, rid: str) -> dict:
    r = row("SELECT * FROM exec_runs WHERE id=? AND node_id=?", (rid, n["id"]))
    if not r:
        fail(404, "这次执行不属于本节点")
    return r


def _should_defer(n: dict, r: dict) -> bool:
    """有优先级更高、在线、空闲、也能跑这个任务的节点时，先让给它；任务等了一会儿还没人领，就不再让。
    用途：执行节点分到另一台机器后，和服务同机的节点只做后备。"""
    from . import usage
    if r["created_at"] <= now_plus(-usage.STANDBY_WAIT) or r["attempts"] or r["kind"] == "mobile":      # 移动端任务跟着设备走，不按节点优先级让
        return False
    better = row(
        "SELECT n2.id FROM nodes n2 WHERE n2.id<>? AND n2.enabled=1 AND n2.priority>? AND n2.last_seen_at>=? AND (n2.tenant_id='' OR n2.tenant_id=?) "
        "AND n2.capabilities @> ?::jsonb AND n2.labels @> ?::jsonb "
        "AND NOT EXISTS (SELECT 1 FROM exec_runs e WHERE e.node_id=n2.id AND e.status='running') LIMIT 1",
        (n["id"], n["priority"], now_plus(-30), r["tenant_id"], json.dumps([r["kind"]]), json.dumps(r["labels"] or [])))
    return bool(better)


@app.post("/v1/node/claim")
async def node_claim(request: Request, n: dict = Depends(node_auth)):
    """节点领取一个任务。没有任务时 run 为 null。每次调用都会刷新节点的在线时间和能力。"""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    caps = [s(c, 20) for c in (body.get("capabilities") or []) if s(c, 20) in KINDS][:10]
    if n.get("accept_kinds"):       # 页面上限定了这台节点只接哪些类型（助手接入的电脑默认只接移动端）
        caps = [c for c in caps if c in n["accept_kinds"]]
    info = {s(k, 30): s(v, 200) for k, v in list((body.get("info") or {}).items())[:12]} if isinstance(body.get("info"), dict) else {}
    db.execute("UPDATE nodes SET last_seen_at=?, capabilities=?, info=? WHERE id=?", (now(), caps, info, n["id"]))
    from . import assist, devices as devmod
    if isinstance(body.get("devices"), list):       # 1.2.0 起的节点每次都带上它连着的设备
        devmod.sync_devices(n, body["devices"])
    assist.on_claim(n, body)                        # 1.3.0 起：自检结果
    extra = assist.claim_extra(n)                   # 待办动作、设置
    from . import devsession
    extra.update(devsession.claim_extra(n))         # 1.5.0 起：要它启动的设备会话
    if body.get("busy") or not caps:
        return ok({"run": None, **extra})
    marks = ",".join("?" * len(caps))
    tenant_cond, params = ("", []) if n["tenant_id"] == "" else (" AND tenant_id=?", [n["tenant_id"]])
    skip_cond, skip = "", []
    if n["tenant_id"] == "":        # 平台节点不领「今天在平台节点上的时长已用完」的空间的任务；它们留在队列里，自己的节点仍然能领
        from . import usage
        skip = [x["tenant_id"] for x in rows("SELECT DISTINCT tenant_id FROM exec_runs WHERE status='queued'") if usage.exec_quota(x["tenant_id"])["over"]]
        if skip:
            skip_cond = f" AND tenant_id NOT IN ({','.join('?' * len(skip))})"
    with db.tx():
        # 移动端任务跟着设备走：只领「这个节点上有空闲设备能跑」的——指定了设备的要正好是这里的空闲设备，没指定的只要这里有一台空闲。
        # 设备只在自己空间里用，所以平台节点（free 为空）不领移动端任务。
        free = devmod.free_devices(n) if "mobile" in caps else []
        dev_cond, dev_args = " AND kind<>'mobile'", []
        if free:
            dev_cond, dev_args = f" AND (kind<>'mobile' OR device_id='' OR device_id IN ({','.join('?' * len(free))}))", [d["id"] for d in free]
        # 标签：执行要求的每个标签节点都得有（labels <@ 节点标签）
        # 有头执行只给报告了「有桌面」的节点：别的节点领了也开不出窗口
        head_cond = "" if info.get("desktop") == "yes" else " AND COALESCE(options->>'headed','')<>'true'"
        r = db.execute(f"SELECT * FROM exec_runs WHERE status='queued' AND kind IN ({marks}){tenant_cond}{skip_cond}{dev_cond}{head_cond} AND labels <@ ?::jsonb ORDER BY created_at, seq LIMIT 1 FOR UPDATE SKIP LOCKED",
                       caps + params + skip + dev_args + [json.dumps(n["labels"] or [])]).fetchone()
        if not r:
            return ok({"run": None, **extra})
        if _should_defer(n, r):
            return ok({"run": None, **extra})
        device = {}
        if r["kind"] == "mobile":
            device = devmod.snapshot(next((d for d in free if d["id"] == r["device_id"]), free[0]))
        db.execute("UPDATE exec_runs SET status='running', node_id=?, node_name=?, attempts=attempts+1, lease_until=?, started_at=?, error='', totals=?, log_tail='', device=? WHERE id=?",
                   (n["id"], n["name"], now_plus(RUN_LEASE), now(), {}, device, r["id"]))
    project = row("SELECT * FROM projects WHERE id=?", (r["project_id"],))
    env, masks = resolve_env(r)
    from .access import audit_event      # 领取 = 把脚本、环境变量和凭据交给了这台机器，要留痕
    audit_event(r["tenant_id"], n["name"], "执行节点领取任务", f"{project['name']} #{r['seq']}（环境变量 {len(env)} 项，其中凭据 {len(masks)} 项）", via="node", method="POST", route="/v1/node/claim",
                path=f"/v1/exec/runs/{r['id']}", ip=(request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else ""))
    return ok({"run": {"id": r["id"], "seq": r["seq"], "kind": r["kind"], "project": {"id": project["id"], "name": project["name"], "key": project["key"]},
                       "version": r["version_seq"], "base_url": r["base_url"], "selector": r["selector"], "env": env, "timeout_sec": 2400, "lease_sec": RUN_LEASE, "options": r.get("options") or {}, **({"device": device} if device else {})}, **extra})


@app.get("/v1/node/runs/{rid}/archive")
async def node_archive(rid: str, n: dict = Depends(node_auth)):
    r = _node_run(n, rid)
    v = row("SELECT * FROM project_versions WHERE project_id=? AND seq=?", (r["project_id"], r["version_seq"]))
    if not v or not store.exists(v["blob_key"]):
        fail(410, "这个版本的文件已不在存储里")
    return StreamingResponse(store.stream(v["blob_key"]), media_type="application/gzip", headers={"Content-Length": str(store.size(v["blob_key"]))})


@app.post("/v1/node/runs/{rid}/heartbeat")
async def node_heartbeat(rid: str, request: Request, n: dict = Depends(node_auth)):
    r = _node_run(n, rid)
    if r["status"] != "running":
        return ok({"cancel": True, "reason": f"执行已是 {r['status']} 状态"})
    try:
        body = await request.json()
    except ValueError:
        body = {}
    # 执行中的进度：节点每次心跳带上日志末尾和「第几条 / 共几条」，执行页据此显示进展。
    # 写在 totals 里并标 partial，交回结果时 finish_run 会整体覆盖。
    sets, args = ["lease_until=?"], [now_plus(RUN_LEASE)]
    progress = body.get("progress") if isinstance(body.get("progress"), dict) else None
    log_tail = body.get("log_tail") if isinstance(body.get("log_tail"), str) else ""
    masks = resolve_env(r)[1] if progress or log_tail else []      # 用例标题和日志里都可能带出凭据
    if progress:
        def num(k):
            try:
                return max(0, min(int(progress.get(k) or 0), 1000000))
            except (TypeError, ValueError):
                return 0
        planned = num("planned")
        live = {"partial": True, "planned": planned, "started": min(num("started"), planned) if planned else num("started"),
                "current": mask_text(s(progress.get("current"), 300), masks) if isinstance(progress.get("current"), str) else ""}
        # 2.24：已经跑完的那几条（节点从日志里认出来的）。只用来在执行中显示，交回结果时整体覆盖
        done = [{"title": mask_text(s(d.get("title"), 200), masks), "status": d.get("status") if d.get("status") in ("passed", "failed", "flaky") else "failed",
                 "sec": max(0, min(d["sec"], 86400)) if isinstance(d.get("sec"), int) else 0}
                for d in (progress.get("done") if isinstance(progress.get("done"), list) else [])[-200:] if isinstance(d, dict) and d.get("title")]
        if done or progress.get("counts"):
            live["done"] = done
            live["passed"], live["failed"] = (num("passed"), num("failed")) if progress.get("counts") else (sum(1 for d in done if d["status"] != "failed"), sum(1 for d in done if d["status"] == "failed"))
        sets.append("totals=?")
        args.append(live)
    if log_tail:
        sets.append("log_tail=?")
        args.append(mask_text(log_tail[-20000:], masks)[-4000:])
    db.execute("UPDATE exec_runs SET " + ", ".join(sets) + " WHERE id=?", (*args, rid))
    db.execute("UPDATE nodes SET last_seen_at=? WHERE id=?", (now(), n["id"]))
    return ok({"cancel": bool(r["cancel_requested"]), "screen": has_live_screen(r) and screen_wanted(rid)})


@app.post("/v1/node/runs/{rid}/screen")
async def node_run_screen(rid: str, request: Request, n: dict = Depends(node_auth)):
    """节点传上来一张设备画面（原始图片）。只留最新的一张。返回还要不要继续传。"""
    r = _node_run(n, rid)
    if r["status"] != "running" or not has_live_screen(r):
        return ok({"screen": False})
    raw = await request.body()
    if not (raw[:4] == b"\x89PNG" or raw[:2] == b"\xff\xd8") or len(raw) > MAX_RUN_SCREEN:
        fail(400, "画面不是 PNG / JPEG，或者太大")
    os.makedirs(RUN_SCREEN_DIR, exist_ok=True)
    tmp = _screen_file(rid, "img.tmp")
    with open(tmp, "wb") as fh:
        fh.write(raw)
    os.replace(tmp, _screen_file(rid))
    return ok({"screen": screen_wanted(rid), "bytes": len(raw)})


@app.post("/v1/node/runs/{rid}/evidence")
async def node_evidence(rid: str, request: Request, n: dict = Depends(node_auth)):
    r = _node_run(n, rid)
    if r["status"] != "running":
        fail(409, "执行已经结束")
    return ok(await _store_evidence(request, r, s(request.query_params.get("name"), 200) or "evidence"))


@app.post("/v1/node/runs/{rid}/complete")
async def node_complete(rid: str, request: Request, n: dict = Depends(node_auth)):
    """节点交回结果。body: {result: 统一格式, evidence: {相对路径: {key,size}}, status: ''|error|canceled, error, log_tail}"""
    r = _node_run(n, rid)
    if r["status"] != "running":
        return ok({"status": r["status"], "ignored": True})
    body = await request.json()
    _, masks = resolve_env(r)
    status = body.get("status") if body.get("status") in ("error", "canceled") else ""
    if r["cancel_requested"]:
        status = "canceled"
    try:
        r = finish_run(r, body.get("result") or {"results": []}, status=status, error=s(body.get("error"), 2000), log_tail=s(body.get("log_tail"), 20000), masks=masks,
                       evidence_keys=body.get("evidence") if isinstance(body.get("evidence"), dict) else None)
    except ValueError as exc:
        db.execute("UPDATE exec_runs SET status='error', error=?, log_tail=?, finished_at=?, lease_until='' WHERE id=?",
                   (f"节点交回的结果格式不对：{exc}"[:500], mask_text(s(body.get("log_tail"), 20000), masks)[-8000:], now(), rid))
        drop_run_screen(rid)
        r = row("SELECT * FROM exec_runs WHERE id=?", (rid,))
    return ok({"status": r["status"]})


def sweep_runs() -> int:
    """节点掉线（租约过期）的执行：还有重试次数就放回队列，否则记为出错。由调度器定期调用。"""
    n = 0
    for r in rows("SELECT * FROM exec_runs WHERE status='running' AND lease_until<>'' AND lease_until<?", (now(),)):
        if r["attempts"] < MAX_RUN_ATTEMPTS and not r["cancel_requested"]:
            n += db.execute("UPDATE exec_runs SET status='queued', node_id='', node_name='', lease_until='', device='{}', error=? WHERE id=? AND status='running'",
                            (f"节点 {r['node_name']} 失去联系，已重新排队", r["id"])).rowcount
            drop_run_screen(r["id"])   # 2.27：上一台节点留下的画面不带到下一轮
        else:
            db.execute("UPDATE exec_runs SET status=?, error=?, finished_at=?, lease_until='' WHERE id=? AND status='running'",
                       ("canceled" if r["cancel_requested"] else "error", "执行节点失去联系，重试后仍未完成", now(), r["id"]))
            drop_run_screen(r["id"])
            run = row("SELECT * FROM exec_runs WHERE id=?", (r["id"],))
            _after_run(run, row("SELECT * FROM projects WHERE id=?", (run["project_id"],)), [])
    # 排队超过 24 小时没有节点领取：记为出错，免得永远挂着
    for r in rows("SELECT * FROM exec_runs WHERE status='queued' AND created_at<?", (now_plus(-86400),)):
        db.execute("UPDATE exec_runs SET status='error', error='24 小时内没有可用的执行节点领取这次执行', finished_at=? WHERE id=? AND status='queued'", (now(), r["id"]))
    sweep_screens()
    return n


def sweep_screens(max_age: float = 3600.0) -> int:
    """画面目录里的漏网文件：正常结束、取消、失联都会当场删；这里兜底删掉一小时没动过、且对应的执行已经不在运行的。"""
    removed = 0
    try:
        names = os.listdir(RUN_SCREEN_DIR)
    except OSError:
        return 0
    stale = {n.split(".", 1)[0] for n in names if _age(os.path.join(RUN_SCREEN_DIR, n)) > max_age}
    if not stale:
        return 0
    marks = ",".join("?" * len(stale))
    running = {x["id"] for x in rows(f"SELECT id FROM exec_runs WHERE status='running' AND id IN ({marks})", tuple(stale))}
    for rid in stale - running:
        before = sum(1 for n in names if n.split(".", 1)[0] == rid)
        drop_run_screen(rid)
        removed += before
    return removed
