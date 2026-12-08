"""AI repair of *execution* failures (P0-B).

Generation already repairs its own candidates (``generate.repair_case``). This
module brings the same capability to failed items of a run:

* **gating** — only failures caused by *how the case calls the API* are
  repairable (data / case / request construction). Server errors, environment,
  auth, and "the system accepted an invalid request" are never "repaired": the
  case is right, the system (or the environment) is not;
* **iron rule** — the AI may change parameters, bodies, extraction and setup /
  teardown, never an assertion (``business_expectations`` must be identical);
* **verification** — every proposal is re-run in the same environment; only a
  passing proposal is offered as "verified";
* **clusters** — items of the same failure cluster share the first successful
  fix as a hint, so one root cause is understood once;
* **nothing is saved here** — the user reviews the diff and saves it as a new
  case version (``PATCH /cases/{id}`` keeps history + audit);
* **budget** — runs as an ``api_gen_jobs`` row (``source_kind = "repair"``) so
  its tokens count toward the daily budget.
"""

from __future__ import annotations

import asyncio
import copy
import difflib
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from deeptutor.services.apiauto import envelope as envelope_mod
from deeptutor.services.apiauto import rules
from deeptutor.services.apiauto.ai import AiUnavailable, BudgetExceeded, TokenMeter, llm_json
from deeptutor.services.apiauto.dsl import DslError, business_expectations, dump_case, keep_assert_meta, parse_case, step_api_keys
from deeptutor.services.apiauto.engine import CaseRunner, load_environment
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)

MAX_ITEMS = 8
REPAIR_KIND = "repair"

# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


def _first_failed(steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((s for s in steps if s.get("status") in ("failed", "error") and s.get("phase") != "teardown"), None)


def gate(steps: list[dict[str, Any]], case: dict[str, Any] | None) -> dict[str, Any]:
    """``{"repairable": bool, "kind": ..., "reason": ..., "advice": ...}`` for a failed item.

    ``kind`` — request (the call is wrong) | data (extraction / setup / missing
    data) | value (a data assertion fails while the call succeeded; repair only
    the way data is obtained, review carefully) | defect | env | auth | contract.
    """
    from deeptutor.services.apiauto.generate import _polarity

    if case is None:
        return {"repairable": False, "kind": "case", "reason": "用例不是可解析的 DSL", "advice": "请手工修改用例"}
    bad = _first_failed(steps)
    if bad is None:
        return {"repairable": False, "kind": "none", "reason": "没有失败的步骤", "advice": ""}
    kind = bad.get("error_kind") or ""
    status = (bad.get("response") or {}).get("status")
    err = str(bad.get("error") or "")
    polarity = _polarity(case)
    if kind in ("env", "blocked", "platform") or status in (502, 503, 504):
        return {"repairable": False, "kind": "env", "reason": f"环境/平台问题：{err[:120] or status}",
                "advice": "检查环境可用性后重跑，用例本身无需修改"}
    if kind == "auth" or status in (401, 403) and polarity == "positive":
        return {"repairable": False, "kind": "auth", "reason": f"鉴权失败（HTTP {status}）",
                "advice": "检查环境的鉴权配置（账号、令牌是否过期）后重跑"}
    if isinstance(status, int) and status >= 500:
        return {"repairable": False, "kind": "defect", "reason": f"服务端异常 HTTP {status}",
                "advice": "服务端错误不应通过修改用例消除，建议提缺陷"}
    if kind == "case":
        return {"repairable": True, "kind": "data", "reason": err[:200] or "用例执行错误（变量/提取/请求构造）", "advice": ""}
    if bad.get("phase") == "setup":
        return {"repairable": True, "kind": "data", "reason": f"前置步骤失败（HTTP {status}）", "advice": ""}
    failed = [a for a in bad.get("assertions") or [] if not a.get("passed")]
    if failed and all(a.get("pending") for a in failed):
        return {"repairable": False, "kind": "unconfirmed", "reason": "与未确认（待确认）的期望不符",
                "advice": "该期望值来源无法核实、尚未经人工确认：请在用例详情中确认或删除，修改调用方式无助于解决"}
    if failed and all(a.get("type") == "schema" for a in failed):
        return {"repairable": False, "kind": "contract", "reason": "响应结构与契约不符",
                "advice": "接口契约可能已变化：确认是缺陷还是文档需更新；断言变更需人工确认"}
    biz = next((a for a in failed if a.get("envelope")), None)
    st = next((a for a in failed if a.get("type") == "status"), None)
    if polarity == "negative":
        accepted = (biz is not None and str(biz.get("op") or "") in ("not_equals", "not_in")) or \
            (st is not None and isinstance(status, int) and status < 400)
        if accepted:
            return {"repairable": False, "kind": "defect", "reason": "非法请求被系统接受",
                    "advice": "反向用例期望被拒绝却成功了，属于疑似缺陷，不应修改用例迁就"}
    if biz is not None or (st is not None and isinstance(status, int) and 400 <= status < 500):
        what = f"业务码 {biz.get('actual')}" if biz is not None else f"HTTP {status}"
        msg = str((biz or st or {}).get("message") or "")[:160]
        return {"repairable": True, "kind": "request", "reason": f"请求被拒绝（{what}）：{msg}", "advice": ""}
    if failed:
        return {"repairable": True, "kind": "value", "reason": f"数据断言不符：{str(failed[0].get('message') or '')[:160]}",
                "advice": "只允许修正取数方式（参数、提取路径、前置数据），请仔细核对修复是否改变了测试意图"}
    return {"repairable": False, "kind": "unknown", "reason": err[:160] or "无法判断失败原因", "advice": "请人工分析"}


# ---------------------------------------------------------------------------
# One item
# ---------------------------------------------------------------------------

_SYSTEM = (
    "你是接口自动化用例修复助手。只允许修改“怎么调用”：URL 参数、请求体构造（json / form / 字段名 / 类型）、变量提取路径、"
    "前置/清理步骤；绝对不允许修改、删除或新增任何断言（状态码类别、错误码、业务字段期望值）。"
    "修复必须基于证据（响应中的错误信息、接口文档、上次通过时的请求）。只输出 JSON 对象。"
)


def _passing_request(store: Any, item: dict[str, Any], step_name: str) -> dict[str, Any] | None:
    """Request of the same step in the last passing execution (if any) — the best repair hint."""
    for it in store.api_case_items(int(item["script_id"]), limit=30):
        if it["status"] != "passed" or it["id"] == item["id"]:
            continue
        for s in store.api_list_step_results(it["id"]):
            if s.get("name") == step_name:
                return {"method": s.get("method"), "url": s.get("url"), "request": s.get("request")}
        return None
    return None


def _keep_step_auth(fixed: dict[str, Any], original: dict[str, Any]) -> None:
    """Which identity a step uses (e.g. ``auth: none``) is part of what it tests — restore it when the AI dropped it."""
    for phase in ("setup", "steps", "teardown"):
        old_steps = original.get(phase) or []
        by_name = {s.get("name"): s for s in old_steps}
        for i, step in enumerate(fixed.get(phase) or []):
            old = by_name.get(step.get("name")) or (old_steps[i] if i < len(old_steps) else None)
            if old and "auth" in old and "auth" not in step:
                step["auth"] = old["auth"]


async def propose(store: Any, root: Path, item: dict[str, Any], *, env_id: int, meter: TokenMeter,
                  hint: str = "", rounds: int = 2, transport: Any = None, actor: str = "") -> dict[str, Any]:
    """Repair proposal for one failed run item (never saved)."""
    from deeptutor.services.apiauto.analyze import compare_last_pass
    from deeptutor.services.apiauto.generate import _DSL_BRIEF, evidence_for_llm, sanitize_ai_case

    case_row = store.api_get_case(int(item["script_id"]))
    base = {"item_id": item["id"], "case_id": int(item["script_id"]), "case_name": item.get("script_title") or "",
            "status": "skipped"}
    if case_row is None:
        return {**base, "reason": "用例已删除"}
    base["case_name"] = case_row.get("title") or base["case_name"]
    if case_row["kind"] != "dsl":
        return {**base, "gate": {"repairable": False, "kind": "case", "reason": "仅支持 DSL 用例"}}
    try:
        case = parse_case(case_row["content"])
    except DslError:
        case = None
    steps = store.api_list_step_results(item["id"])
    g = gate(steps, case)
    base["gate"] = g
    if not g["repairable"] or case is None:
        return {**base, "status": "refused", "reason": g["reason"]}
    if int(item.get("script_version") or 0) and int(case_row.get("version") or 0) != int(item.get("script_version") or 0):
        base["stale"] = True  # the case was edited after this run; repair the current version

    all_defs = store.api_list_defs()
    defs_by_key = {(d["method"], d["path"]): d for d in all_defs}
    used = [defs_by_key[k] for k in step_api_keys(case) if k in defs_by_key]
    defs_text = rules.summarize_defs(used, limit_chars=6000)
    env = load_environment(store, root, env_id)
    service = case.get("service") or ""
    env_lines = sorted({envelope_mod.describe(e) for name, e in env.envelopes.items()
                        if name == service or any(env.service_names.get(d["service_id"]) == name for d in used)})
    bad = _first_failed(steps) or {}
    context = {
        "失败判断": g["reason"],
        "与上次通过的差异": compare_last_pass(store, item),
        "上次通过时该步骤的请求": _passing_request(store, item, str(bad.get("name") or "")),
    }
    original = case
    current, result = copy.deepcopy(case), {"status": item["status"], "steps": steps}
    notes: list[str] = []
    verification: dict[str, Any] = {}
    status = "failed"
    async with CaseRunner(store, root, env, run_id=f"repair{uuid.uuid4().hex[:6]}", actor=actor, transport=transport) as runner:
        for attempt in range(1, max(1, rounds) + 1):
            prompt = (
                f"下面的接口用例在执行中失败：{g['reason']}\n\n"
                f"用例（JSON）：\n{json.dumps(current, ensure_ascii=False)[:6000]}\n\n"
                f"执行证据（已脱敏）：\n{json.dumps(evidence_for_llm(result, env.secrets()), ensure_ascii=False)[:6000]}\n\n"
                f"补充线索：\n{json.dumps(context, ensure_ascii=False, default=str)[:3000]}\n\n"
                + (f"{chr(10).join(env_lines)}\n\n" if env_lines else "")
                + (f"同一失败分组中已验证有效的修复（可参考）：{hint}\n\n" if hint else "")
                + f"相关接口：\n{defs_text[:5000]}\n\n{_DSL_BRIEF}\n\n"
                "请只修改调用方式，保持 steps 中所有 assert 原样不动；如果证据表明是系统缺陷而不是用例问题，"
                '返回 {"case": null, "note": "原因"}。\n输出：{"case": 修复后的完整用例, "note": "修改说明（中文，一两句）"}'
            )
            data = await llm_json(prompt, system=_SYSTEM, meter=meter, kind="apiauto_repair", max_tokens=3000)
            raw = (data or {}).get("case") if isinstance(data, dict) else None
            note = str((data or {}).get("note") or "")[:300]
            if raw is None:
                notes.append(note or "AI 判断无法通过修改用例解决")
                status = "declined"
                break
            fixed, warns = sanitize_ai_case(raw, defs_by_key, service=service)
            if fixed is None:
                notes.append("AI 输出无效：" + "; ".join(warns)[:200])
                continue
            for key in ("name", "intent", "priority", "tags", "test_points", "confidence", "requirement_ref", "auth", "service"):
                if key in original:
                    fixed[key] = original[key]
                else:
                    fixed.pop(key, None)
            _keep_step_auth(fixed, original)
            if business_expectations(fixed) != business_expectations(original):
                notes.append(f"第 {attempt} 轮被拒绝：修改了断言（铁律）")
                continue
            keep_assert_meta(fixed, original)
            notes.append(note)
            res = await runner.run_case({"content": dump_case(fixed), "kind": "dsl"})
            current, result = fixed, res
            bad2 = _first_failed(res.get("steps") or [])
            verification = {"status": res.get("status"), "attempt": attempt,
                            "failed_step": (bad2 or {}).get("name"), "error": str((bad2 or {}).get("error") or "")[:300]}
            if res.get("status") == "passed":
                status = "verified"
                break
    out = {**base, "status": status, "note": "；".join(n for n in notes if n)[:600], "verification": verification,
           "tokens": meter.used}
    if current is not original and status in ("verified", "failed"):
        new_yaml = dump_case(current)
        out["content"] = new_yaml
        out["base_version"] = case_row.get("version")
        # normalised on both sides so only real changes show (saving writes the normalised form)
        out["diff"] = "".join(difflib.unified_diff(dump_case(original).splitlines(True), new_yaml.splitlines(True),
                                                   f"v{case_row.get('version')}", "repair"))
    return out


# ---------------------------------------------------------------------------
# Job over a run (cluster-aware)
# ---------------------------------------------------------------------------

_TASKS: dict[str, asyncio.Task] = {}


def _ordered_items(store: Any, run_id: str, item_ids: list[int] | None, cluster_id: int | None) -> list[tuple[str, dict[str, Any]]]:
    """(cluster signature, item) of failed API items, cluster by cluster."""
    from deeptutor.services.apiauto.runexec import cluster_failures

    run = store.get_exec_run(run_id) or {}
    items = {i["id"]: i for i in run.get("items") or []
             if i.get("case_type") == "api_case" and i.get("status") in ("failed", "error")}
    if not store.api_list_clusters(run_id):
        cluster_failures(store, run_id)
    out: list[tuple[str, dict[str, Any]]] = []
    seen: set[int] = set()
    for cl in store.api_list_clusters(run_id):
        if cluster_id is not None and cl["id"] != cluster_id:
            continue
        for iid in cl.get("item_ids") or []:
            if iid in items and iid not in seen and (not item_ids or iid in item_ids):
                out.append((cl["signature"], items[iid]))
                seen.add(iid)
    if cluster_id is None:
        for iid, it in items.items():
            if iid not in seen and (not item_ids or iid in item_ids):
                out.append(("", it))
    return out


def start_repair(store: Any, root: Path, run_id: str, *, actor: str, item_ids: list[int] | None = None,
                 cluster_id: int | None = None, env_id: int | None = None, transport: Any = None) -> str:
    run = store.get_exec_run(run_id, with_items=False)
    if run is None:
        raise ValueError("run not found")
    todo = _ordered_items(store, run_id, item_ids, cluster_id)
    if not todo:
        raise ValueError("没有可修复的失败用例")
    job_id = f"r{time.strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:6]}"
    config = {"run_id": run_id, "item_ids": [it["id"] for _s, it in todo][:MAX_ITEMS], "cluster_id": cluster_id,
              "env_id": env_id or run.get("env_id")}
    store.api_create_gen_job(job_id, app_id=None, source_kind=REPAIR_KIND, config=config, created_by=actor)
    stats: dict[str, Any] = {"phase": "repair", "total": min(len(todo), MAX_ITEMS), "done": 0, "verified": 0,
                             "refused": 0, "failed": 0, "skipped_over_limit": max(0, len(todo) - MAX_ITEMS), "proposals": []}
    log: list[dict[str, Any]] = []

    def emit(msg: str, level: str = "info") -> None:
        log.append({"t": time.time(), "level": level, "msg": msg})
        store.api_update_gen_job(job_id, stats=stats, log=log[-200:])

    async def runner() -> None:
        settings = load_api_settings()
        meter = TokenMeter(store, min(80_000, int(settings["ai_job_budget_tokens"])), int(settings["ai_daily_budget_tokens"]))
        store.api_update_gen_job(job_id, status="running")
        hints: dict[str, str] = {}
        try:
            item_env = config["env_id"]
            for sig, item in todo[:MAX_ITEMS]:
                env_for_item = item.get("env_id") or item_env
                if not env_for_item:
                    raise ValueError("无法确定执行环境")
                emit(f"修复「{item.get('script_title') or item['script_id']}」…")
                try:
                    p = await propose(store, root, item, env_id=int(env_for_item), meter=meter, hint=hints.get(sig, ""),
                                      transport=transport, actor=actor)
                except (BudgetExceeded, AiUnavailable) as exc:
                    emit(f"AI 不可用或预算不足，停止：{exc}", "warn")
                    break
                p["cluster"] = sig
                stats["proposals"].append(p)
                stats["done"] += 1
                if p["status"] == "verified":
                    stats["verified"] += 1
                    if sig and sig not in hints:
                        hints[sig] = (p.get("note") or "") + "\n" + str(p.get("diff") or "")[:1500]
                    emit(f"  ✓ 已修复并复验通过：{p.get('note') or ''}")
                elif p["status"] == "refused":
                    stats["refused"] += 1
                    emit(f"  — 不修复：{(p.get('gate') or {}).get('reason')}（{(p.get('gate') or {}).get('advice') or ''}）")
                else:
                    stats["failed"] += 1
                    emit(f"  ✗ 未能修复（{p['status']}）：{p.get('note') or (p.get('verification') or {}).get('error') or ''}", "warn")
                store.api_update_gen_job(job_id, tokens_used=meter.used)
            store.api_update_gen_job(job_id, status="done", stats=stats, log=log, tokens_used=meter.used, finished_at=time.time())
            store.api_audit(actor or "system", "run.ai_repair", f"run:{run_id}",
                            {"job_id": job_id, "verified": stats["verified"], "total": stats["total"], "tokens": meter.used})
        except Exception as exc:  # noqa: BLE001
            logger.exception("repair job %s failed", job_id)
            log.append({"t": time.time(), "level": "error", "msg": str(exc)})
            store.api_update_gen_job(job_id, status="error", error=str(exc)[:500], stats=stats, log=log,
                                     tokens_used=meter.used, finished_at=time.time())

    from deeptutor.services.apiauto.generate import _JOB_LOCK

    async def locked() -> None:
        async with _JOB_LOCK:
            await runner()

    _TASKS[job_id] = asyncio.create_task(locked(), name=f"apiauto-repair-{job_id}")
    for jid in [j for j, t in _TASKS.items() if t.done()][:-20]:
        _TASKS.pop(jid, None)
    return job_id


async def wait_repair(job_id: str, timeout: float = 600) -> None:
    task = _TASKS.get(job_id)
    if task is not None:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout)


__all__ = ["gate", "propose", "start_repair", "wait_repair"]
