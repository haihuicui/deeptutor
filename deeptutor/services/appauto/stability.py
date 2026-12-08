"""不稳定用例：跨多次执行的统计、隔离清单和自动隔离策略。

- 统计口径：取工程最近 window 次有结果的执行，只看用例真正执行过的那些次（跳过的不算）。
  flaky = 当次重试后才通过的次数；flips = 相邻两次之间「通过 ↔ 失败」的翻转次数。
- 判定为不稳定：执行过至少 min_runs 次，并且（重试才通过的比例 ≥ flaky_rate%，或者翻转 ≥ min_flips 次）。
  翻转默认要 3 次：「通过 → 失败 → 通过」是 2 次，那多半是出了问题又修好了，不算不稳定；再失败一次才算。
- 隔离：被隔离的用例照常执行、照常记录结果和问题，但不计入质量门禁（通过率、失败数、不稳定数、新增失败）。
- 自动隔离（策略里打开后）：每次执行结束时把判定为不稳定的用例加入隔离；
  自动隔离的用例连续 release_after 次干净通过后自动解除。人工隔离的只能人工解除。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, Request

from .core import Ctx, app, auth, auth_any, db, fail, need_role, now, ok, row, rows, s
from .projects import get_project

DEFAULT_POLICY = {"auto": False, "window": 20, "min_runs": 3, "flaky_rate": 20, "min_flips": 3, "release_after": 5}
_LIMITS = {"window": (2, 60), "min_runs": (2, 60), "flaky_rate": (1, 100), "min_flips": (1, 60), "release_after": (1, 60)}


def policy_of(project: dict) -> dict:
    saved = project.get("flaky_policy") or {}
    return {**DEFAULT_POLICY, **{k: saved[k] for k in DEFAULT_POLICY if k in saved}}


def clean_policy(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out = {"auto": raw.get("auto") is True}
    for k, (lo, hi) in _LIMITS.items():
        if raw.get(k) in (None, ""):
            out[k] = DEFAULT_POLICY[k]
            continue
        try:
            v = int(raw[k])
        except (TypeError, ValueError):
            fail(400, "隔离策略里的数值要填整数")
        if not lo <= v <= hi:
            fail(400, f"隔离策略：{k} 的取值范围是 {lo}–{hi}")
        out[k] = v
    return out


def judge_case(statuses: list, policy: dict) -> dict:
    """statuses：一条用例在最近若干次执行里的状态，从旧到新，没执行的那次是空串。"""
    ran = [x for x in statuses if x in ("passed", "failed", "flaky")]
    hard = [("failed" if x == "failed" else "passed") for x in ran]
    flips = sum(1 for a, b in zip(hard, hard[1:]) if a != b)
    fails, flaky = ran.count("failed"), ran.count("flaky")
    clean_tail = 0                                   # 最近连续干净通过的次数
    for x in reversed(ran):
        if x != "passed":
            break
        clean_tail += 1
    unstable = len(ran) >= policy["min_runs"] and (100.0 * flaky / len(ran) >= policy["flaky_rate"] or flips >= policy["min_flips"])
    return {"runs": len(ran), "passed": ran.count("passed"), "failed": fails, "flaky": flaky, "flips": flips,
            "fail_rate": round(100.0 * fails / len(ran), 1) if ran else 0.0, "flaky_rate": round(100.0 * flaky / len(ran), 1) if ran else 0.0,
            "clean_tail": clean_tail, "unstable": unstable, "last": next((x for x in reversed(statuses) if x), "")}


def case_matrix(project_id: str, limit: int, plan_id: str = "") -> tuple[list, list]:
    """最近 limit 次有结果的执行（从旧到新），以及每条用例在这些执行里的状态和统计。"""
    runs = rows("SELECT id,seq,status,totals,changes,trigger,plan_id,env_name,version_seq,duration_ms,created_at,finished_at FROM exec_runs "
                "WHERE project_id=? AND status IN ('passed','failed')" + (" AND plan_id=?" if plan_id else "") + " ORDER BY seq DESC LIMIT ?",
                (project_id, plan_id, limit) if plan_id else (project_id, limit))
    runs.reverse()
    ids = [r["id"] for r in runs]
    cases: dict[str, dict] = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for x in rows(f"SELECT run_id,case_key,title,status,duration_ms FROM exec_results WHERE run_id IN ({marks}) ORDER BY id", ids):
            c = cases.setdefault(x["case_key"], {"case_key": x["case_key"], "title": x["title"], "by_run": {}, "durations": []})
            c["title"] = x["title"]
            c["by_run"][x["run_id"]] = x["status"]
            if x["status"] != "skipped":
                c["durations"].append(x["duration_ms"])
    out = []
    for c in cases.values():
        out.append({"case_key": c["case_key"], "title": c["title"], "statuses": [c["by_run"].get(i, "") for i in ids],
                    "avg_ms": int(sum(c["durations"]) / len(c["durations"])) if c["durations"] else 0})
    return runs, out


def quarantined(project_id: str) -> dict:
    return {q["case_key"]: q for q in rows("SELECT * FROM quarantine WHERE project_id=?", (project_id,))}


def apply_policy(project: dict) -> dict:
    """执行结束后调用：按策略自动隔离 / 自动解除。返回 {added: [...], released: [...]}。"""
    policy = policy_of(project)
    if not policy["auto"]:
        return {"added": [], "released": []}
    _, cases = case_matrix(project["id"], policy["window"])
    held = quarantined(project["id"])
    added, released = [], []
    for c in cases:
        st = judge_case(c["statuses"], policy)
        q = held.get(c["case_key"])
        if q is None and st["unstable"] and st["clean_tail"] < policy["release_after"]:
            reason = f"最近 {st['runs']} 次执行里：重试才通过 {st['flaky']} 次，通过和失败之间翻转 {st['flips']} 次"
            db.execute("INSERT INTO quarantine(project_id,case_key,reason,auto,stats,created_by,created_by_name,created_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                       (project["id"], c["case_key"], reason, 1, {k: st[k] for k in ("runs", "failed", "flaky", "flips")}, "", "自动隔离", now()))
            added.append(c["case_key"])
        elif q is not None and q["auto"] and st["clean_tail"] >= policy["release_after"]:
            db.execute("DELETE FROM quarantine WHERE project_id=? AND case_key=?", (project["id"], c["case_key"]))
            released.append(c["case_key"])
    return {"added": added, "released": released}


@app.get("/v1/projects/{pid}/flaky")
async def flaky_overview(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """不稳定用例总览：按策略窗口统计每条用例，列出不稳定的和已隔离的。"""
    p = get_project(ctx, pid)
    policy = policy_of(p)
    try:
        window = min(60, max(2, int(request.query_params.get("window") or policy["window"])))
    except ValueError:
        window = policy["window"]
    runs, cases = case_matrix(pid, window)
    held = quarantined(pid)
    items, seen = [], set()
    for c in cases:
        st = judge_case(c["statuses"], policy)
        q = held.get(c["case_key"])
        seen.add(c["case_key"])
        if st["unstable"] or q:
            items.append({**c, **st, "quarantine": _q_out(q) if q else None})
    for key, q in held.items():                       # 隔离了但最近没有执行过的用例也要列出来，否则没法解除
        if key not in seen:
            items.append({"case_key": key, "title": "", "statuses": [], "avg_ms": 0, **judge_case([], policy), "quarantine": _q_out(q)})
    items.sort(key=lambda c: (c["quarantine"] is None, -c["flaky"] - c["flips"], c["case_key"]))
    return ok({"policy": policy, "window": window, "runs": [{"id": r["id"], "seq": r["seq"], "status": r["status"], "version_seq": r["version_seq"]} for r in runs],
               "items": items[:1000], "summary": {"cases": len(cases), "unstable": sum(1 for c in items if c["unstable"]), "quarantined": len(held),
                                                  "auto": sum(1 for q in held.values() if q["auto"])}})


def _q_out(q: dict) -> dict:
    return {"reason": q["reason"], "auto": bool(q["auto"]), "by": q["created_by_name"], "at": q["created_at"], "stats": q["stats"] or {}}


@app.post("/v1/projects/{pid}/quarantine")
async def add_quarantine(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    get_project(ctx, pid)
    need_role(ctx, "member", pid)
    body = await request.json()
    keys = body.get("case_keys") if isinstance(body.get("case_keys"), list) else [body.get("case_key")]
    keys = [s(k, 200) for k in keys if s(k, 200)][:200]
    if not keys:
        fail(400, "请指定要隔离的用例")
    for key in keys:
        db.execute("INSERT INTO quarantine(project_id,case_key,reason,auto,stats,created_by,created_by_name,created_at) VALUES(?,?,?,?,?,?,?,?) "
                   "ON CONFLICT (project_id,case_key) DO UPDATE SET reason=EXCLUDED.reason, auto=0, created_by=EXCLUDED.created_by, created_by_name=EXCLUDED.created_by_name",
                   (pid, key, s(body.get("reason"), 300), 0, {}, ctx.user_id, ctx.user_name, now()))
    return ok({"quarantined": keys})


@app.delete("/v1/projects/{pid}/quarantine")
async def remove_quarantine(pid: str, request: Request, ctx: Ctx = Depends(auth_any)):
    """解除隔离。用例编号放在查询参数 case_key 里（编号里可能有斜杠，不适合放路径）。"""
    get_project(ctx, pid)
    need_role(ctx, "member", pid)
    key = s(request.query_params.get("case_key"), 200)
    if not key:
        fail(400, "请指定要解除隔离的用例")
    db.execute("DELETE FROM quarantine WHERE project_id=? AND case_key=?", (pid, key))
    return ok()


@app.put("/v1/projects/{pid}/flaky-policy")
async def put_policy(pid: str, request: Request, ctx: Ctx = Depends(auth)):
    get_project(ctx, pid)
    need_role(ctx, "lead", pid)
    policy = clean_policy(await request.json())
    db.execute("UPDATE projects SET flaky_policy=?, updated_at=? WHERE id=?", (policy, now(), pid))
    return ok({"policy": policy})
