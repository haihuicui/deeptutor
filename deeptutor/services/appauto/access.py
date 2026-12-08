"""Operation audit (port of zhice-api ``access.py``).

Every space has a single owner (the DeepTutor user), so project members are not
ported. Recording is done by ``core``'s route wrapper (a router cannot carry ASGI
middleware) through :func:`record`; node calls are recorded by ``execution.py``.
"""
from __future__ import annotations

import os
import random
import time

from fastapi import Depends, Request

from .core import Ctx, app, auth, db, fail, log, need_role, now, ok, page_args, row, rows, s

try:
    AUDIT_KEEP_DAYS = int(os.environ.get("DEEPTUTOR_APPAUTO_AUDIT_KEEP_DAYS", "365"))
except ValueError:
    AUDIT_KEEP_DAYS = 365

_NOUNS = [  # 路由前缀 → 对象名。长的在前。
    ("/v1/projects/{pid}/versions", "脚本版本"), ("/v1/projects/{pid}/environments", "环境"), ("/v1/projects/{pid}/secrets", "凭据"),
    ("/v1/projects/{pid}/plans", "计划"), ("/v1/projects/{pid}/runs/report", "执行结果"), ("/v1/projects/{pid}/runs", "执行"),
    ("/v1/projects/{pid}/code/repos", "代码仓库"), ("/v1/projects/{pid}/code/links", "用例与代码的关联"),
    ("/v1/projects/{pid}/requirements", "需求"), ("/v1/projects/{pid}/members", "工程成员"), ("/v1/projects/{pid}/quarantine", "用例隔离"),
    ("/v1/projects/{pid}/flaky-policy", "隔离策略"), ("/v1/projects/{pid}/reviews", "用例评审"), ("/v1/projects/{pid}/cases", "用例"), ("/v1/projects/{pid}/api", "接口测试数据"),
    ("/v1/projects/{pid}/traceability", "需求追溯"), ("/v1/audit", "操作审计"), ("/v1/review/adoption", "采纳率"), ("/v1/bench", "定期基准"), ("/v1/cases/review", "用例评审"), ("/v1/cases/file", "用例草稿"), ("/v1/range", "靶场"), ("/v1/projects/import-openapi", "接口测试工程"), ("/v1/projects", "工程"),
    ("/v1/environments", "环境"), ("/v1/secrets", "凭据"), ("/v1/plans", "计划"), ("/v1/exec/runs", "执行"), ("/v1/findings", "问题"),
    ("/v1/integrations", "集成"), ("/v1/nodes", "执行节点"), ("/v1/tokens", "访问令牌"), ("/v1/eval-sets", "评测集"), ("/v1/eval-items", "评测题目"),
    ("/v1/eval-tasks", "测评任务"), ("/v1/eval-packs", "内置题库"), ("/v1/targets", "被测对象"), ("/v1/cases", "测试用例"), ("/v1/runs", "执行记录"),
    ("/v1/usage/admin/policy", "用量限额"), ("/v1/usage/admin/tenants", "空间的用量设置"), ("/v1/usage", "用量"), ("/v1/settings", "系统设置"), ("/v1/sync", "测试资产"), ("/v1/sandbox", "沙箱连接"), ("/v1/jobs", "后台任务"),
    ("/v1/devices", "设备"), ("/v1/device-sessions", "设备会话"), ("/v1/mobile", "移动端工程"), ("/v1/me", "我的信息"),
]
_SUFFIX = {"cancel": "取消", "test": "测试", "run": "执行", "triage": "归因", "submit": "提交缺陷", "install": "安装", "report": "上报", "sync": "同步", "ack": "确认复核",
           "import": "导入", "batch-delete": "批量删除", "enqueue": "加入复核队列", "from-cases": "从用例库导入", "evidence": "上传证据", "link": "建立", "upload": "上传",
           "file": "归入测试项目", "archive": "归档", "unarchive": "取消归档", "restore": "从回收站恢复"}
_VERB = {"POST": "新建", "PUT": "修改", "PATCH": "修改", "DELETE": "删除"}


def action_name(method: str, route: str) -> str:
    noun = next((n for prefix, n in _NOUNS if route.startswith(prefix)), "")
    last = route.rstrip("/").rsplit("/", 1)[-1]
    verb = _SUFFIX.get(last) if method == "POST" and last in _SUFFIX else _VERB.get(method, method)
    if route == "/v1/projects/{pid}/runs" and method == "POST":
        return "触发执行"
    if route == "/v1/projects/{pid}" and method == "DELETE":
        return "删除工程"
    if route == "/v1/projects/{pid}/credentials" and method == "POST":
        return "对话里同步测试账号"
    return f"{verb}{noun}" if noun else f"{method} {route}"


QUIET_ROUTES = {"/v1/sync", "/v1/eval-tasks/{tid}/review/sync",
                "/v1/projects/{pid}/code/repos/{rid}/tool", "/v1/projects/{pid}/code/repos/{rid}/upload",
                "/v1/device-sessions/{sid}/ops"}      # 智能体的只读查询、上传的每一个分片

# 2.15：读操作里要留痕的——把数据带出平台的下载和导出。其它读操作不记（太多，会淹没真正的操作）。
AUDITED_GETS = {
    "/v1/projects/{pid}/versions/{seq}/archive": "下载脚本版本",
    "/v1/projects/{pid}/code/repos/{rid}/archive": "下载代码仓库",
    "/v1/exec/runs/{rid}/junit": "导出执行结果",
    "/v1/audit/export": "导出审计记录",
    "/v1/range/answer-key": "查看靶场答案",
}
TOKEN_READ_EVERY = 3600          # 访问令牌的普通读取：同一个令牌、同一个接口一小时记一条，够看出「这个令牌在读什么」
_token_reads: dict[tuple, float] = {}


def audit_event(tenant_id: str, user_name: str, action: str, target: str = "", *, via: str = "system", user_id: str = "", method: str = "", route: str = "",
                path: str = "", status: int = 200, detail: str = "", ip: str = "", ms: int = 0) -> None:
    """不经过中间件的留痕：执行节点领取任务、定时任务等没有登录用户的动作。写失败不抛出。"""
    try:
        db.execute("INSERT INTO audit_log(tenant_id,user_id,user_name,via,method,route,path,action,target,status,detail,ip,ms,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (tenant_id, user_id, user_name[:120], via, method, route, path[:300], action[:120], target[:200], status, detail[:300], ip[:60], ms, now()))
    except Exception as exc:   # noqa: BLE001
        log.warning("audit: 记录失败 %s", exc)


def _target(ctx, params: dict) -> str:
    """操作对象：路径里的参数。带工程 id 时换成工程名（id 仍然在请求路径里），看记录的人认名字不认 id。"""
    parts = []
    for k, v in params.items():
        v = str(v)
        if k == "pid" and len(v) == 32:
            p = row("SELECT name FROM projects WHERE id=? AND tenant_id=?", (v, ctx.tenant_id))
            v = p["name"] if p else v
        parts.append(v)
    return " · ".join(parts)


def record(request, route: str, status: int, ms: int) -> None:
    """One audit row for a finished request (same rules as zhice's AuditMiddleware)."""
    if request.method in ("HEAD", "OPTIONS") or not route.startswith("/v1/") or route.startswith("/v1/node/"):
        return
    state = request.state
    ctx = getattr(state, "ctx", None)
    if ctx is None:                       # 没通过身份校验的请求不记（没有可归属的空间）
        return
    if route in QUIET_ROUTES and status < 400:
        return
    custom = getattr(state, "audit", None) or {}
    action = custom.get("action") or ""
    if request.method == "GET":
        if action and status < 400:
            pass
        elif route in AUDITED_GETS:
            if status >= 400 and status != 403:
                return
            action = AUDITED_GETS[route]
        elif status == 403:
            action = "读取" + (next((n for prefix, n in _NOUNS if route.startswith(prefix)), "") or route)
        elif ctx.via_token and status < 400:
            key, t = ((ctx.token or {}).get("id"), route), time.time()
            if t - _token_reads.get(key, 0) < TOKEN_READ_EVERY:
                return
            if len(_token_reads) > 5000:
                _token_reads.clear()
            _token_reads[key] = t
            action = "读取" + (next((n for prefix, n in _NOUNS if route.startswith(prefix)), "") or route)
        else:
            return
    params = request.path_params or {}
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    if random.random() < 0.002 and AUDIT_KEEP_DAYS > 0:
        db.execute("DELETE FROM audit_log WHERE created_at < ?", (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - AUDIT_KEEP_DAYS * 86400)),))
    via = "token" if ctx.via_token else "login"
    db.execute("INSERT INTO audit_log(tenant_id,user_id,user_name,via,method,route,path,action,target,status,detail,ip,ms,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (ctx.tenant_id, ctx.user_id, ctx.user_name, via, request.method, route, request.url.path[:300],
                action or action_name(request.method, route), (custom.get("target") or _target(ctx, params))[:200], status,
                (getattr(state, "error", "") or "")[:300] if status >= 400 else "", ip[:60], ms, now()))


@app.get("/v1/me")
async def me(request: Request, ctx: Ctx = Depends(auth)):
    """当前用户在自己空间里的角色（每个 DeepTutor 用户都是自己空间的管理员）。"""
    return ok({"user_id": ctx.user_id, "user_name": ctx.user_name, "role": ctx.role, "is_system_admin": ctx.is_admin, "bench": False})


def _audit_where(ctx: Ctx, q) -> tuple[str, list]:
    where, params = ["tenant_id=?"], [ctx.tenant_id]
    if q.get("user"):
        where.append("user_name ILIKE ?")
        params.append(f"%{s(q.get('user'), 60)}%")
    if q.get("q"):
        where.append("(action ILIKE ? OR path ILIKE ? OR target ILIKE ?)")
        params += [f"%{s(q.get('q'), 80)}%"] * 3
    if q.get("failed") in ("1", "true"):
        where.append("status>=400")
    if q.get("since"):
        where.append("created_at>=?")
        params.append(s(q.get("since"), 30))
    if q.get("until"):                       # 只给日期时包含当天
        until = s(q.get("until"), 30)
        where.append("created_at<=?")
        params.append(until + "T23:59:59Z" if len(until) == 10 else until)
    if q.get("via") in ("login", "token", "node", "system"):
        where.append("via=?")
        params.append(q.get("via"))
    kind = q.get("kind")
    if kind == "read":                       # 下载、导出和读取
        where.append("(method='GET' OR action LIKE '导出%')")
    elif kind == "write":
        where.append("method<>'GET' AND action NOT LIKE '导出%'")
    return " AND ".join(where), params


_AUDIT_COLS = "id,user_name,via,method,route,path,action,target,status,detail,ip,ms,created_at"


@app.get("/v1/audit")
async def list_audit(request: Request, ctx: Ctx = Depends(auth)):
    """操作审计。只有空间管理员能看。筛选：user、q、failed=1、since、until、via（login/token/node/system）、kind（write/read）。"""
    need_role(ctx, "admin")
    page, size = page_args(request)
    w, params = _audit_where(ctx, request.query_params)
    total = db.execute(f"SELECT COUNT(*) FROM audit_log WHERE {w}", params).fetchone()[0]
    items = rows(f"SELECT {_AUDIT_COLS} FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?", params + [size, (page - 1) * size])
    return ok({"items": items, "total": total, "page": page, "page_size": size, "keep_days": AUDIT_KEEP_DAYS})


AUDIT_EXPORT_MAX = 100000


@app.get("/v1/audit/export")
async def export_audit(request: Request, ctx: Ctx = Depends(auth)):
    """按当前筛选条件导出 CSV（UTF-8 带 BOM，Excel 可直接打开），最多 10 万行。导出本身也会记一条。"""
    import csv
    import io
    from fastapi.responses import Response
    need_role(ctx, "admin")
    w, params = _audit_where(ctx, request.query_params)
    items = rows(f"SELECT {_AUDIT_COLS} FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ?", params + [AUDIT_EXPORT_MAX])
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["时间(UTC)", "操作人", "方式", "操作", "对象", "方法", "路径", "状态码", "失败原因", "IP", "耗时(ms)"])
    via = {"login": "登录", "token": "访问令牌", "node": "执行节点", "system": "系统"}
    for a in items:
        cells = [a["created_at"], a["user_name"], via.get(a["via"], a["via"]), a["action"], a["target"], a["method"], a["path"], a["status"], a["detail"], a["ip"], a["ms"]]
        out.writerow([("'" + c) if isinstance(c, str) and c and c[0] in "=+-@" else c for c in cells])      # 防止表格软件把内容当公式执行
    request.state.audit = {"target": f"{len(items)} 行"}
    return Response(("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="audit-{time.strftime("%Y%m%d-%H%M%S", time.gmtime())}.csv"', "X-Audit-Rows": str(len(items))})


@app.post("/v1/audit/client-event")
async def audit_client_event(request: Request, ctx: Ctx = Depends(auth)):
    """界面在浏览器里生成的导出文件（Excel）没有经过服务端，由界面上报一条。body: {kind: "export", name: 文件名, rows: 行数}
    这是尽力而为的留痕：数据已经在用户的浏览器里，上报可以被绕过。"""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict) or body.get("kind") != "export":
        fail(400, "只支持 kind=export")
    try:
        n = max(0, int(body.get("rows") or 0))
    except (TypeError, ValueError):
        n = 0
    request.state.audit = {"action": "导出", "target": f"{s(body.get('name'), 150)}（{n} 行）"}
    return ok()
