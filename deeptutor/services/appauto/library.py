"""工程库的「库」那一层：列表上的汇总信息、类型徽标、创建来源、动态、归档、回收站、彻底删除。

工程本身的增删改和版本在 projects.py；这里只做跨表的汇总和生命周期。
- 回收站：删除 = 记下 deleted_at，所有业务接口把它当作不存在；DEEPTUTOR_APPAUTO_TRASH_DAYS 天（默认 30）后由调度器彻底清除。
- 彻底清除：代码仓库和图谱、数据库里的全部记录（含工程和环境级凭据）、脚本版本文件、每次执行的证据文件。
- 是哪个智测专家做的：版本和执行只记了对话 ID；查看的人登录着的时候，用他的登录态到主服务查那个对话最后一次用的智测专家，查到就记下来。
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, Request

from .core import Ctx, app, auth, auth_any, db, fail, log, need_role, now, ok, page_args, project_role, row, rows, s
from .projects import get_project, project_out
from .store import store

try:
    TRASH_DAYS = max(0, int(os.environ.get("DEEPTUTOR_APPAUTO_TRASH_DAYS", "30")))
except ValueError:
    TRASH_DAYS = 30
OPEN_FINDING = ("pending", "confirmed")
TREND_RUNS = 8


def _marks(n: int) -> str:
    return ",".join("?" * n)


def purge_at(deleted_at: str) -> str:
    try:
        t = datetime.strptime(deleted_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    return (t + timedelta(days=TRASH_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")


def no_active_runs(pid: str, verb: str):
    n = db.execute("SELECT COUNT(*) FROM exec_runs WHERE project_id=? AND status IN ('queued','running')", (pid,)).fetchone()[0]
    if n:
        fail(409, f"这个工程有 {n} 次执行正在排队或进行中，等它们结束或取消后再{verb}")


# --------------------------------------------------------------------------- 列表上的汇总
def enrich(ctx: Ctx, projects: list) -> list:
    """给一批工程补上列表要显示的汇总：负责人、用例数、最近一次执行和通过率走势、未关闭问题、代码仓库、最近动态、我的角色。"""
    if not projects:
        return []
    pids = [p["id"] for p in projects]
    m = _marks(len(pids))
    leads: dict = {}
    mine: dict = {}
    for r in rows(f"SELECT project_id, user_id, user_name, role FROM project_members WHERE project_id IN ({m}) ORDER BY created_at", pids):
        if r["role"] == "lead":
            leads.setdefault(r["project_id"], []).append(r["user_name"] or r["user_id"])
        if r["user_id"] == ctx.user_id:
            mine[r["project_id"]] = r["role"]
    cases: dict = {}
    findings = {r["project_id"]: r["n"] for r in rows(
        f"SELECT project_id, COUNT(*) AS n FROM findings WHERE project_id IN ({m}) AND status IN (?,?) GROUP BY project_id", [*pids, *OPEN_FINDING])}
    repos: dict = {}
    counts = {r["project_id"]: r for r in rows(f"SELECT project_id, COUNT(*) AS n, MAX(created_at) AS last_at FROM exec_runs WHERE project_id IN ({m}) GROUP BY project_id", pids)}
    runs: dict = {}
    for r in rows("SELECT * FROM (SELECT id, project_id, seq, status, totals, trigger, created_by_name, agent_id, agent_name, created_at, finished_at, "
                  f"ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY seq DESC) AS rn FROM exec_runs WHERE project_id IN ({m})) x WHERE rn<=? ORDER BY project_id, seq DESC",
                  [*pids, TREND_RUNS + 4]):
        runs.setdefault(r["project_id"], []).append(r)
    latest = {v["project_id"]: v for v in rows(
        "SELECT v.project_id, v.seq, v.source, v.session_id, v.stats, v.created_by_name, v.agent_id, v.agent_name, v.created_at FROM project_versions v "
        f"JOIN projects p ON p.id=v.project_id AND p.latest_seq=v.seq WHERE v.project_id IN ({m})", pids)}
    out = []
    for p in projects:
        pid = p["id"]
        o = project_out(p)
        o["facets"] = [*o["facets"], *(["code"] if repos.get(pid) else [])]
        o["leads"] = leads.get(pid, [])
        o["my_role"] = "admin" if ctx.role == "admin" else (mine.get(pid) or ctx.role)
        v = latest.get(pid)
        n_cases = cases.get(pid, 0)
        done = [r for r in runs.get(pid, []) if r["status"] in ("passed", "failed")]
        if not n_cases:                                   # 没有用例索引的工程（接口测试等）：取最近一次执行或版本里记的条数
            n_cases = int(((done[0]["totals"] or {}).get("total") if done else 0) or ((v["stats"] or {}).get("cases") if v else 0) or 0)
        o["case_count"] = n_cases
        o["run_count"] = (counts.get(pid) or {}).get("n", 0)
        o["open_findings"] = findings.get(pid, 0)
        o["code_repos"] = repos.get(pid, 0)
        last = (runs.get(pid) or [None])[0]
        o["last_run"] = _run_brief(last) if last else None
        o["pass_rate"] = (done[0]["totals"] or {}).get("pass_rate") if done else None
        o["trend"] = [{"id": r["id"], "seq": r["seq"], "status": r["status"], "pass_rate": (r["totals"] or {}).get("pass_rate")} for r in reversed(done[:TREND_RUNS])]
        acts = [(p["created_at"], "created", (p.get("origin") or {}).get("user_name") or "", (p.get("origin") or {}).get("agent_name") or "")]
        if v:
            acts.append((v["created_at"], "version", v["created_by_name"], v["agent_name"]))
        if last:
            acts.append((last["created_at"], "run", last["created_by_name"], last["agent_name"]))
        if p["updated_at"] > max(a[0] for a in acts):     # 改名、改标签等
            acts.append((p["updated_at"], "edit", "", ""))
        at, kind, by, agent = max(acts, key=lambda a: (a[0], _RANK[a[1]]))          # 时间只到秒：同一秒里按「建工程 → 保存 → 执行」的先后算
        o["activity"] = {"at": at, "type": kind, "by": by, "agent_name": agent, "seq": (v["seq"] if kind == "version" else last["seq"] if kind == "run" else 0)}
        if p["deleted_at"]:
            o["purge_at"] = purge_at(p["deleted_at"])
        out.append(o)
    return out


def _run_brief(r: dict) -> dict:
    t = r["totals"] or {}
    return {"id": r["id"], "seq": r["seq"], "status": r["status"], "trigger": r["trigger"], "created_at": r["created_at"], "finished_at": r["finished_at"],
            "by": r["created_by_name"], "agent_name": r["agent_name"], "total": t.get("total"), "passed": t.get("passed"), "failed": t.get("failed"), "pass_rate": t.get("pass_rate")}


_RANK = {"created": 0, "edit": 1, "audit": 1, "version": 2, "run": 3}

SORTS = {
    "activity": lambda o: o["activity"]["at"],
    "name": lambda o: o["name"].lower(),
    "created": lambda o: o["created_at"],
    "pass_rate": lambda o: -1.0 if o["pass_rate"] is None else float(o["pass_rate"]),
    "findings": lambda o: o["open_findings"],
    "cases": lambda o: o["case_count"],
    "deleted": lambda o: o["deleted_at"],
}


async def list_view(ctx: Ctx, request: Request) -> dict:
    q = request.query_params
    page, size = page_args(request)
    binned = q.get("bin") in ("1", "true")
    everything = rows("SELECT * FROM projects WHERE tenant_id=? ORDER BY updated_at DESC LIMIT 2000", (ctx.tenant_id,))
    alive = [p for p in everything if not p["deleted_at"]]
    counts = {"active": sum(1 for p in alive if p["status"] != "archived"), "archived": sum(1 for p in alive if p["status"] == "archived"),
              "bin": len(everything) - len(alive)}
    tags = sorted({t for p in alive for t in (p["tags"] or [])})
    pool = [p for p in everything if bool(p["deleted_at"]) == binned]
    kind, text, status = s(q.get("kind"), 20), s(q.get("q"), 100).lower(), s(q.get("status"), 20) or "active"
    if kind:
        pool = [p for p in pool if p["kind"] == kind]
    if text:
        pool = [p for p in pool if text in p["name"].lower() or text in p["key"].lower() or text in (p["description"] or "").lower()
                or any(text in t.lower() for t in (p["tags"] or []))]
    if not binned and status != "all":
        pool = [p for p in pool if (p["status"] == "archived") == (status == "archived")]
    tag, via = s(q.get("tag"), 20), s(q.get("via"), 20)
    if tag:
        pool = [p for p in pool if tag in (p["tags"] or [])]
    if via:
        pool = [p for p in pool if (p["origin"] or {}).get("via") == via]
    if not binned:
        await resolve_agents(ctx)
        pool = [row("SELECT * FROM projects WHERE id=?", (p["id"],)) or p for p in pool] if _resolved_recently(ctx) else pool
    items = enrich(ctx, pool)
    facet = s(q.get("facet"), 20)
    if facet:
        items = [o for o in items if (facet in o["facets"]) or (facet == "empty" and not o["facets"])]
    if q.get("mine") in ("1", "true"):
        items = [o for o in items if ctx.user_name in o["leads"] or o["my_role"] == "lead"]
    sort = s(q.get("sort"), 20) or ("deleted" if binned else "activity")
    key = SORTS.get(sort, SORTS["activity"])
    desc = (s(q.get("order"), 4) or ("asc" if sort == "name" else "desc")) != "asc"
    items.sort(key=lambda o: o["id"])
    items.sort(key=key, reverse=desc)
    total = len(items)
    return {"items": items[(page - 1) * size: page * size], "total": total, "page": page, "page_size": size, "counts": counts, "tags": tags, "trash_days": TRASH_DAYS}



async def resolve_agents(ctx: Ctx, pid: str = "", limit: int = 12) -> int:
    return 0


def _resolved_recently(ctx: Ctx) -> bool:
    return False


def _reschedule(pid: str):
    """取消归档 / 从回收站恢复后，定时计划从现在起重新算下一次触发时间：不补跑停用期间错过的那些。"""
    from .scheduler import next_time
    for p in rows("SELECT id, schedule FROM plans WHERE project_id=? AND enabled=1 AND schedule<>''", (pid,)):
        try:
            nxt = next_time(p["schedule"])
        except ValueError:
            nxt = ""
        db.execute("UPDATE plans SET next_run_at=? WHERE id=?", (nxt, p["id"]))


@app.post("/v1/projects/{pid}/archive")
async def archive_project(pid: str, ctx: Ctx = Depends(auth)):
    """归档：工程变成只读——不能保存新版本、不能执行、定时计划不再触发；内容都还在，可以随时取消归档。"""
    p = get_project(ctx, pid)
    need_role(ctx, "lead", pid)
    if p["status"] == "archived":
        return ok(project_out(p))
    no_active_runs(pid, "归档")
    db.execute("UPDATE projects SET status='archived', archived_at=?, updated_at=? WHERE id=?", (now(), now(), pid))
    return ok(project_out(get_project(ctx, pid)))


@app.post("/v1/projects/{pid}/unarchive")
async def unarchive_project(pid: str, ctx: Ctx = Depends(auth)):
    p = get_project(ctx, pid)
    need_role(ctx, "lead", pid)
    if p["status"] == "archived":
        db.execute("UPDATE projects SET status='active', archived_at='', updated_at=? WHERE id=?", (now(), pid))
        _reschedule(pid)
    return ok(project_out(get_project(ctx, pid)))


# --------------------------------------------------------------------------- 删除、回收站
def inventory(p: dict) -> dict:
    """这个工程名下有什么：删除前给人看，彻底删除后作为「清掉了什么」的回执。"""
    pid = p["id"]

    def n(sql: str, *args) -> int:
        return db.execute(sql, args or (pid,)).fetchone()[0]

    envs = [e["id"] for e in rows("SELECT id FROM environments WHERE project_id=?", (pid,))]
    secrets = n("SELECT COUNT(*) FROM secrets WHERE project_id=?") + \
        (n(f"SELECT COUNT(*) FROM secrets WHERE project_id='' AND env_id IN ({_marks(len(envs))})", *envs) if envs else 0)
    return {
        "versions": n("SELECT COUNT(*) FROM project_versions WHERE project_id=?"),
        "cases": 0,
        "requirements": 0,
        "runs": n("SELECT COUNT(*) FROM exec_runs WHERE project_id=?"),
        "results": n("SELECT COUNT(*) FROM exec_results WHERE project_id=?"),
        "findings": n("SELECT COUNT(*) FROM findings WHERE project_id=?"),
        "findings_external": n("SELECT COUNT(*) FROM findings WHERE project_id=? AND external <> '{}'"),
        "plans": n("SELECT COUNT(*) FROM plans WHERE project_id=?"),
        "plans_scheduled": n("SELECT COUNT(*) FROM plans WHERE project_id=? AND enabled=1 AND schedule<>''"),
        "environments": len(envs),
        "secrets": secrets,
        "members": n("SELECT COUNT(*) FROM project_members WHERE project_id=?"),
        "code_repos": 0,
        "code_links": 0,
        "active_runs": n("SELECT COUNT(*) FROM exec_runs WHERE project_id=? AND status IN ('queued','running')"),
    }


@app.get("/v1/projects/{pid}/delete-preview")
async def delete_preview(pid: str, ctx: Ctx = Depends(auth)):
    """删除前的清单：会一起删掉什么、什么会留下、现在能不能删。回收站里的工程也能看（彻底删除前）。"""
    p = row("SELECT * FROM projects WHERE id=? AND tenant_id=?", (pid, ctx.tenant_id))
    if not p:
        fail(404, "工程不存在")
    inv = inventory(p)
    sessions = db.execute("SELECT COUNT(DISTINCT session_id) FROM project_versions WHERE project_id=? AND session_id<>''", (pid,)).fetchone()[0]
    can = project_role(ctx, pid) in ("lead", "admin")
    return ok({"id": pid, "name": p["name"], "in_bin": bool(p["deleted_at"]), "counts": inv,
               "kept": {"sessions": sessions, "external_tickets": inv["findings_external"]},
               "blocked": "" if not inv["active_runs"] else f"有 {inv['active_runs']} 次执行正在排队或进行中",
               "allowed": can, "trash_days": TRASH_DAYS, "purge_at": purge_at(p["deleted_at"] or now())})


@app.post("/v1/projects/{pid}/restore")
async def restore_project(pid: str, ctx: Ctx = Depends(auth)):
    p = get_project(ctx, pid, binned=True)
    need_role(ctx, "lead", pid)
    clash = row("SELECT name FROM projects WHERE tenant_id=? AND kind=? AND key=? AND deleted_at=''", (ctx.tenant_id, p["kind"], p["key"]))
    if clash:
        fail(409, f"删除之后又建了同类型、同地址的工程「{clash['name']}」，两个不能同时存在；先把那个工程删除或移进回收站，再恢复这个")
    db.execute("UPDATE projects SET deleted_at='', deleted_by_name='', updated_at=? WHERE id=?", (now(), pid))
    if p["status"] != "archived":
        _reschedule(pid)
    return ok(project_out(get_project(ctx, pid)))


async def purge(p: dict) -> dict:
    """彻底删除一个工程：代码仓库和图谱 → 数据库记录（含凭据）→ 脚本版本文件 → 每次执行的证据文件。返回清掉了什么。"""
    pid, tenant = p["id"], p["tenant_id"]
    inv = inventory(p)
    run_ids = [r["id"] for r in rows("SELECT id FROM exec_runs WHERE project_id=?", (pid,))]
    envs = [e["id"] for e in rows("SELECT id FROM environments WHERE project_id=?", (pid,))]
    with db.tx():
        db.execute("DELETE FROM secrets WHERE project_id=?", (pid,))
        if envs:
            db.execute(f"DELETE FROM secrets WHERE env_id IN ({_marks(len(envs))})", envs)
        # SQLite schema has no foreign keys: remove the dependent rows explicitly
        for table in ("project_versions", "environments", "plans", "exec_results", "exec_runs", "findings", "quarantine", "project_members"):
            db.execute(f"DELETE FROM {table} WHERE project_id=?", (pid,))
        db.execute("UPDATE device_sessions SET project_id='' WHERE project_id=?", (pid,))
        db.execute("DELETE FROM projects WHERE id=?", (pid,))
    files = store.delete_prefix(f"projects/{tenant}/{pid}")
    evidence = 0
    for rid in run_ids:
        evidence += store.delete_prefix(f"runs/{tenant}/{rid}")
    log.info("工程 %s（%s）已彻底删除：%d 个版本文件、%d 个证据文件、%d 次执行", p["name"], pid, files, evidence, len(run_ids))
    return {**{k: inv[k] for k in ("versions", "cases", "requirements", "runs", "findings", "plans", "environments", "secrets", "members", "code_repos")},
            "version_files": files, "evidence_files": evidence}


async def purge_expired() -> int:
    """回收站里超过保留期的工程，彻底删除。调度器每小时调一次。"""
    if TRASH_DAYS <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=TRASH_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = 0
    for p in rows("SELECT * FROM projects WHERE deleted_at<>'' AND deleted_at<? LIMIT 20", (cutoff,)):
        try:
            await purge(p)
            n += 1
        except Exception:      # noqa: BLE001  一个删不掉不影响其他的，下一轮再试
            log.exception("回收站到期清理失败：工程 %s", p["id"])
    return n


