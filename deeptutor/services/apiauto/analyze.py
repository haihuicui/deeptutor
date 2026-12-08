"""Failure analysis (design §5.5) and natural-language case editing (§5.7)."""

from __future__ import annotations

import difflib
import json
import logging
from typing import Any

from deeptutor.services.apiauto import rules
from deeptutor.services.apiauto.ai import AiUnavailable, BudgetExceeded, TokenMeter, llm_json, mask_for_llm
from deeptutor.services.apiauto.dsl import DslError, business_expectations, dump_case, parse_case, step_api_keys, validate_case
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Compare with the last passing execution
# ---------------------------------------------------------------------------


def _shape(value: Any, depth: int = 0) -> Any:
    if depth > 5:
        return "…"
    if isinstance(value, dict):
        return {k: _shape(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def _shape_diff(a: Any, b: Any, path: str = "$", out: list[str] | None = None) -> list[str]:
    out = [] if out is None else out
    if len(out) >= 15:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a:
            if k not in b:
                out.append(f"字段消失 {path}.{k}")
        for k in b:
            if k not in a:
                out.append(f"新增字段 {path}.{k}")
        for k in a:
            if k in b:
                _shape_diff(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if a and b:
            _shape_diff(a[0], b[0], f"{path}[]", out)
    elif a != b:
        out.append(f"类型变化 {path}: {a} → {b}")
    return out


def compare_last_pass(store: Any, item: dict[str, Any]) -> dict[str, Any]:
    """Diff the failing item against the newest passing item of the same case."""
    case_id = int(item["script_id"])
    passes = [i for i in store.api_case_items(case_id, limit=30) if i["status"] == "passed" and i["id"] != item["id"]]
    if not passes:
        return {"available": False}
    last = passes[0]
    now_steps = {(s["phase"], s["index"]): s for s in store.api_list_step_results(item["id"])}
    old_steps = {(s["phase"], s["index"]): s for s in store.api_list_step_results(last["id"])}
    changes: list[dict[str, Any]] = []
    for key, s in now_steps.items():
        o = old_steps.get(key)
        if o is None:
            continue
        diff: list[str] = []
        ns, os_ = (s.get("response") or {}).get("status"), (o.get("response") or {}).get("status")
        if ns != os_:
            diff.append(f"状态码 {os_} → {ns}")
        diff += _shape_diff(_shape((o.get("response") or {}).get("body")), _shape((s.get("response") or {}).get("body")))
        nt, ot = (s.get("timings") or {}).get("total_ms"), (o.get("timings") or {}).get("total_ms")
        if isinstance(nt, (int, float)) and isinstance(ot, (int, float)) and ot > 0 and nt > ot * 3 and nt - ot > 300:
            diff.append(f"耗时暴涨 {ot:.0f}ms → {nt:.0f}ms")
        if s.get("url") != o.get("url"):
            diff.append("请求 URL 不同")
        if diff:
            changes.append({"step": s.get("name"), "phase": key[0], "index": key[1], "diff": diff[:10]})
    return {"available": True, "last_pass_item_id": last["id"], "last_pass_run_id": last["run_id"],
            "last_pass_version": last.get("version"), "current_version": item.get("script_version"), "changes": changes}


# ---------------------------------------------------------------------------
# AI attribution of clusters
# ---------------------------------------------------------------------------

_SYSTEM_ANALYZE = (
    "你是接口测试失败分析专家。根据失败分组、执行证据、与上次通过的差异和接口变更事件，给出最可能的根因。"
    "不确定时明确说明。只输出 JSON 对象。"
)


async def analyze_run(store: Any, run_id: str, *, max_clusters: int = 5) -> dict[str, Any]:
    from deeptutor.services.apiauto.runexec import cluster_failures

    if not store.api_list_clusters(run_id):
        cluster_failures(store, run_id)
    clusters = store.api_list_clusters(run_id)
    settings = load_api_settings()
    meter = TokenMeter(store, min(60_000, int(settings["ai_job_budget_tokens"])), int(settings["ai_daily_budget_tokens"]))
    run = store.get_exec_run(run_id) or {}
    items = {i["id"]: i for i in run.get("items") or []}
    recent_changes = []
    for job in store.api_list_import_jobs(limit=5):
        ch = job.get("changes") or {}
        if ch.get("changed") or ch.get("removed"):
            recent_changes.append({"at": job["created_at"], "changed": [f"{c['method']} {c['path']} ({c.get('level')})" for c in ch.get("changed") or []][:10],
                                   "removed": [f"{c['method']} {c['path']}" for c in ch.get("removed") or []][:10]})
    out = []
    for cluster in clusters[:max_clusters]:
        sample_id = (cluster.get("item_ids") or [None])[0]
        item = items.get(sample_id) if sample_id else None
        evidence: dict[str, Any] = {}
        compare: dict[str, Any] = {}
        if item:
            steps = store.api_list_step_results(item["id"])
            bad = next((s for s in steps if s["status"] in ("failed", "error")), None)
            if bad:
                evidence = mask_for_llm({
                    "request": {"method": bad["method"], "url": bad["url"], "body": (bad.get("request") or {}).get("body")},
                    "response": {"status": (bad.get("response") or {}).get("status"),
                                 "body": (bad.get("response") or {}).get("body") or (bad.get("response") or {}).get("text")},
                    "failed_assertions": [a for a in bad.get("assertions") or [] if not a.get("passed")][:4],
                    "error": bad.get("error"), "contract": bad.get("contract") if isinstance(bad.get("contract"), list) else [],
                }, limit=1500)
            compare = compare_last_pass(store, item)
        prompt = (
            f"失败分组：{json.dumps({k: cluster.get(k) for k in ('title', 'category', 'detail', 'suspected_cause')}, ensure_ascii=False)}\n"
            f"影响用例数：{len(cluster.get('item_ids') or [])}\n"
            f"样本证据（已脱敏）：{json.dumps(evidence, ensure_ascii=False)[:5000]}\n"
            f"与上次通过的差异：{json.dumps(compare, ensure_ascii=False)[:2000]}\n"
            f"近期接口变更事件：{json.dumps(recent_changes, ensure_ascii=False)[:2000]}\n\n"
            '输出：{"summary": "一句话根因（中文）", "suspected_cause": "defect|env|data|case|contract|auth", '
            '"confidence": 0-1, "suggestions": ["下一步建议"]}'
        )
        try:
            data = await llm_json(prompt, system=_SYSTEM_ANALYZE, meter=meter, kind="apiauto_analyze", max_tokens=1200)
        except (AiUnavailable, BudgetExceeded) as exc:
            out.append({"cluster_id": cluster["id"], "error": str(exc)})
            break
        summary = str((data or {}).get("summary") or "")[:500]
        cause = str((data or {}).get("suspected_cause") or "")[:40]
        suggestions = [str(s)[:200] for s in (data or {}).get("suggestions") or []][:4]
        text = summary + (("\n建议：" + "；".join(suggestions)) if suggestions else "")
        store.api_update_cluster(cluster["id"], ai_summary=text, suspected_cause=cause or cluster.get("suspected_cause") or "")
        out.append({"cluster_id": cluster["id"], "summary": summary, "suspected_cause": cause,
                    "confidence": (data or {}).get("confidence"), "suggestions": suggestions, "compare": compare})
    return {"run_id": run_id, "analyzed": out, "tokens": meter.used}


# ---------------------------------------------------------------------------
# Natural-language editing (§5.7)
# ---------------------------------------------------------------------------

_SYSTEM_EDIT = (
    "你是接口自动化用例编辑助手。按用户的要求修改用例 DSL，只能使用给出的接口和字段，保持其余部分不变。只输出 JSON 对象。"
)


async def ai_edit_case(store: Any, case_row: dict[str, Any], instruction: str) -> dict[str, Any]:
    """Returns the proposal (never saved here): new YAML, unified diff and
    whether business expectations change (→ needs explicit confirmation)."""
    from deeptutor.services.apiauto.generate import _DSL_BRIEF, sanitize_ai_case

    try:
        current = parse_case(case_row["content"])
    except DslError as exc:
        raise ValueError(f"current case is invalid: {exc}") from exc
    all_defs = store.api_list_defs()
    defs_by_key = {(d["method"], d["path"]): d for d in all_defs}
    used = [defs_by_key[k] for k in step_api_keys(current) if k in defs_by_key]
    same_service = [d for d in all_defs if used and d["service_id"] == used[0]["service_id"]][:40]
    defs_text = rules.summarize_defs(used + [d for d in same_service if d not in used], limit_chars=9000)
    settings = load_api_settings()
    meter = TokenMeter(store, min(40_000, int(settings["ai_job_budget_tokens"])), int(settings["ai_daily_budget_tokens"]))
    prompt = (
        f"修改要求：{instruction}\n\n当前用例（JSON）：\n{json.dumps(current, ensure_ascii=False)[:8000]}\n\n"
        f"可用接口：\n{defs_text}\n\n{_DSL_BRIEF}\n\n"
        '输出：{"case": 修改后的完整用例, "note": "改动说明"}'
    )
    data = await llm_json(prompt, system=_SYSTEM_EDIT, meter=meter, kind="apiauto_generate", max_tokens=4000)
    raw = (data or {}).get("case") if isinstance(data, dict) else None
    service = current.get("service") or ""
    proposal, warnings = sanitize_ai_case(raw, defs_by_key, service=service)
    if proposal is None:
        raise ValueError("AI 输出无效：" + "; ".join(warnings)[:300])
    proposal["tags"] = [t for t in proposal.get("tags") or [] if t != "ai"] or current.get("tags") or []
    for key in ("priority", "requirement_ref", "test_points", "auth"):
        if key in current and key not in proposal:
            proposal[key] = current[key]
    if "confidence" in proposal and "confidence" not in current:
        proposal.pop("confidence", None)
    validate_case(proposal)
    new_yaml = dump_case(proposal)
    diff = "".join(difflib.unified_diff(case_row["content"].splitlines(True), new_yaml.splitlines(True), "current", "proposal"))
    return {
        "content": new_yaml,
        "diff": diff,
        "note": str((data or {}).get("note") or "")[:500],
        "warnings": warnings,
        "expectations_changed": business_expectations(proposal) != business_expectations(current),
        "tokens": meter.used,
    }


__all__ = ["ai_edit_case", "analyze_run", "compare_last_pass"]
