"""Execution of API cases inside the shared webauto :class:`ExecutionEngine`
(design §6): items with ``case_type == 'api_case'`` are dispatched here.

* one :class:`ApiRunContext` per run (environment loaded once, secrets decrypted once);
* API items of a run execute concurrently (bounded by ``api_parallel``) — the
  per-environment QPS bucket protects the target system;
* retries: only for the verdict ``failed`` / ``error(env)``; a pass after a
  failure marks the item *flaky*;
* after the run: failure clustering (rule based, §5.5), flaky statistics over
  the last ``flaky_window`` executions and optional auto-quarantine.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deeptutor.services.apiauto.engine import ApiEnvironment, CaseRunner, load_environment
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)


@dataclass
class ApiRunContext:
    env: ApiEnvironment
    actor: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    sem: asyncio.Semaphore | None = None
    env_id: int | None = None
    by_app: dict[int, ApiEnvironment] = field(default_factory=dict)

    def env_for(self, store: Any, webauto_root: Path, case: dict[str, Any]) -> ApiEnvironment:
        """Run environment when it belongs to the case's application (or the case has none); otherwise —
        env-less runs, or mixed suites whose environment is another app's (e.g. the web scripts') — the
        case application's default environment."""
        if case.get("app_id") is None:
            return self.env
        if self.env_id and (self.env.app_id is None or int(self.env.app_id) == int(case["app_id"])):
            return self.env
        app_id = int(case["app_id"])
        if app_id not in self.by_app:
            self.by_app[app_id] = load_environment(store, webauto_root, None, app_id=app_id)
        return self.by_app[app_id]


def make_context(store: Any, webauto_root: Path, run: dict[str, Any]) -> ApiRunContext:
    settings = load_api_settings()
    env = load_environment(store, webauto_root, run.get("env_id"))
    return ApiRunContext(env=env, actor=str(run.get("triggered_by") or ""), settings=settings,
                         sem=asyncio.Semaphore(int(settings.get("api_parallel") or 8)),
                         env_id=int(run["env_id"]) if run.get("env_id") else None)


def _summary_text(result: dict[str, Any]) -> str:
    lines = []
    for s in result.get("steps") or []:
        code = (s.get("response") or {}).get("status")
        ms = (s.get("timings") or {}).get("total_ms")
        lines.append(
            f"[{s.get('phase')}] {s.get('status'):7} {s.get('method') or ''} {s.get('url') or ''}"
            f"{f' → {code}' if code else ''}{f' {ms:.0f}ms' if isinstance(ms, (int, float)) else ''}"
            f"{(' | ' + s['error'][:200]) if s.get('error') else ''}"
        )
    if result.get("error"):
        lines.append(f"ERROR: {result['error'][:500]}")
    return "\n".join(lines)[-8000:]


async def run_api_item(engine: Any, store: Any, webauto_root: Path, run_id: str, item: dict[str, Any],
                       ctx: ApiRunContext, retries: int, cancel: asyncio.Event) -> str:
    """→ passed / flaky / failed / error / cancelled (mirrors ``ExecutionEngine._run_item``)."""
    case = store.api_get_case(int(item["script_id"]))
    if case is None:
        store.update_exec_item(item["id"], status="error", error="case deleted", finished_at=time.time())
        return "error"
    datasets = store.api_list_datasets(case["id"])
    dataset_rows = datasets[0]["rows"] if datasets and datasets[0].get("rows") else None
    sem = ctx.sem or asyncio.Semaphore(8)
    async with sem:
        engine._active += 1
        started = time.time()
        store.update_exec_item(item["id"], status="running", started_at=started)
        history: list[str] = []
        result: dict[str, Any] = {}
        try:
            for attempt in range(1, retries + 2):
                if cancel.is_set():
                    break
                try:
                    async with CaseRunner(store, webauto_root, ctx.env_for(store, webauto_root, case), run_id=run_id, case_id=case["id"], cancel=cancel,
                                          record_baselines=True, actor=ctx.actor) as runner:
                        result = await runner.run_case(case, dataset_rows=dataset_rows)
                except Exception as exc:  # noqa: BLE001 — engine bug must not kill the run
                    logger.exception("[apiauto %s] case %s crashed", run_id, case["id"])
                    result = {"status": "error", "error_kind": "platform", "error": f"{type(exc).__name__}: {exc}"[:1000],
                              "steps": []}
                history.append(result["status"])
                store.update_exec_item(item["id"], attempts=attempt)
                if result["status"] in ("passed", "cancelled"):
                    break
                # deterministic failures are not retried: case / blocked / platform errors
                if result["status"] == "error" and result.get("error_kind") in ("case", "blocked", "platform"):
                    break
        finally:
            engine._active -= 1
    duration = round(time.time() - started, 2)
    if cancel.is_set() and (not history or history[-1] != "passed"):
        verdict = "cancelled"
    elif history and history[-1] == "passed":
        verdict = "flaky" if len(history) > 1 else "passed"
    elif history and history[-1] == "error":
        verdict = "error"
    else:
        verdict = "failed"
    steps = result.get("steps") or []
    try:
        store.api_save_step_results(run_id, item["id"], steps)
    except Exception:  # noqa: BLE001
        logger.exception("[apiauto %s] saving step results failed", run_id)
    report = {
        "type": "api",
        "stats": result.get("stats") or {},
        "error_kind": result.get("error_kind") or "",
        "iterations": result.get("iterations") or 0,
        "duration_ms": result.get("duration_ms"),
        "attempts": history,
        "variables": result.get("variables") or {},
        "contract_warnings": sum(len(s.get("contract") or []) for s in steps),
    }
    store.update_exec_item(
        item["id"],
        status={"flaky": "passed"}.get(verdict, verdict),
        flaky=verdict == "flaky",
        duration_s=duration,
        error=(result.get("error") or "")[:2000],
        log_tail=_summary_text(result),
        report=report,
        finished_at=time.time(),
    )
    if verdict != "cancelled":
        try:
            store.api_update_case(case["id"], {"last_status": {"flaky": "passed"}.get(verdict, verdict), "last_run_at": time.time()})
        except Exception:  # noqa: BLE001
            logger.exception("[apiauto] last_status update failed")
    return verdict


# ---------------------------------------------------------------------------
# Failure clustering (rule based)
# ---------------------------------------------------------------------------

_CATEGORY_LABEL = {
    "env": "环境/网络",
    "auth": "鉴权",
    "data": "测试数据/前置",
    "blocked": "安全策略拦截",
    "case": "用例问题",
    "contract": "契约/Schema",
    "assertion": "业务断言",
    "server": "服务端错误",
    "platform": "平台异常",
    "unconfirmed": "待确认期望",
}


def _norm_path(url: str) -> str:
    path = re.sub(r"^[a-z]+://[^/]+", "", url or "").split("?")[0]
    path = re.sub(r"/\d+(?=/|$)", "/{id}", path)
    path = re.sub(r"/[0-9a-f]{8,}(?=/|$)", "/{id}", path)
    # generated identifiers (uuid / long random suffix) inside a segment
    path = re.sub(r"/[^/]*(?:[0-9a-f]{8}-[0-9a-f]{4}|[0-9a-f]{12,})[^/]*(?=/|$)", "/{id}", path)
    return path or "/"


def _api_path(store: Any, step: dict[str, Any], cache: dict[int, str | None]) -> str:
    """Interface template of a step (bound asset path) — falls back to a normalised URL path."""
    def_id = step.get("api_def_id")
    if def_id:
        if def_id not in cache:
            try:
                d = store.api_get_def(int(def_id))
            except Exception:  # noqa: BLE001
                d = None
            cache[def_id] = d["path"] if d else None
        if cache[def_id]:
            return str(cache[def_id])
    return _norm_path(step.get("url") or "")


def classify_step(step: dict[str, Any]) -> tuple[str, str]:
    """(category, signature detail) of a failed step."""
    kind = step.get("error_kind") or ""
    code = (step.get("response") or {}).get("status")
    err = step.get("error") or ""
    if kind in ("env", "blocked", "auth", "platform"):
        detail = re.sub(r"\d+", "#", err)[:80]
        return kind, detail
    if kind == "case":
        if "unresolved variable" in err or "extraction failed" in err:
            return "data", re.sub(r"\(.*?\)", "", err)[:80]
        return "case", err[:80]
    if code in (502, 503, 504):
        return "env", f"HTTP {code}"
    if isinstance(code, int) and code >= 500:
        return "server", f"HTTP {code}"
    if code in (401, 403):
        return "auth", f"HTTP {code}"
    if step.get("phase") == "setup":
        return "data", f"setup HTTP {code}"
    failed = [a for a in step.get("assertions") or [] if not a.get("passed")]
    if failed and all(a.get("pending") for a in failed):
        a = failed[0]
        return "unconfirmed", f"{a.get('type')} {a.get('target') or ''} 与未确认的期望不符".replace("  ", " ")
    if failed and all(a.get("type") == "schema" for a in failed):
        return "contract", "schema"
    biz = next((a for a in failed if a.get("envelope")), None)
    if biz is not None:
        if str(biz.get("op") or "") in ("not_equals", "not_in"):
            return "assertion", f"业务层接受了应被拒绝的请求（业务码 {biz.get('actual')}）"
        return "assertion", f"业务失败：业务码 {biz.get('actual')}（期望 {str(biz.get('expected'))[:30]}）"
    if failed:
        a = failed[0]
        typ, target = str(a.get("type") or ""), str(a.get("target") or "")
        if typ == "status":
            return "assertion", f"状态码期望 {str(a.get('expected'))[:30]}，实际 {code}"
        # expected values are often generated (uuid names) — keep them out of the signature
        return "assertion", f"{typ} {target if target and target != typ else ''} 不符（HTTP {code}）".replace("  ", " ")
    return "assertion", err[:60]


def cluster_failures(store: Any, run_id: str) -> list[dict[str, Any]]:
    run = store.get_exec_run(run_id) or {}
    groups: dict[str, dict[str, Any]] = {}
    defs_cache: dict[int, str | None] = {}
    for item in run.get("items") or []:
        if item.get("case_type") != "api_case" or item.get("status") not in ("failed", "error"):
            continue
        steps = store.api_list_step_results(item["id"])
        bad = next((s for s in steps if s["status"] in ("failed", "error") and s["phase"] != "teardown"), None)
        if bad is None:
            category, detail, api = ("case", (item.get("error") or "")[:80], "")
        else:
            category, detail = classify_step(bad)
            api = f"{bad.get('method')} {_api_path(store, bad, defs_cache)}"
        # environment-wide problems collapse across interfaces
        key_api = "" if category in ("env", "blocked", "platform") else api
        signature = hashlib.sha1(f"{category}|{key_api}|{detail}".encode()).hexdigest()[:16]
        g = groups.setdefault(signature, {
            "signature": signature, "category": category, "item_ids": [],
            "detail": {"api": key_api, "reason": detail, "category_label": _CATEGORY_LABEL.get(category, category),
                       "samples": []},
        })
        g["item_ids"].append(item["id"])
        if len(g["detail"]["samples"]) < 3:
            g["detail"]["samples"].append({"item_id": item["id"], "case_id": item.get("script_id"), "title": item.get("script_title"),
                                           "error": (item.get("error") or "")[:300],
                                           "status": (bad or {}).get("response", {}).get("status") if bad else None})
    clusters = []
    for g in sorted(groups.values(), key=lambda x: -len(x["item_ids"])):
        label = _CATEGORY_LABEL.get(g["category"], g["category"])
        api = g["detail"]["api"]
        g["title"] = f"[{label}] {api + ' — ' if api else ''}{g['detail']['reason']}（{len(g['item_ids'])} 个用例）"
        g["suspected_cause"] = {
            "env": "被测环境不可达或网关异常，建议先检查环境健康后重跑",
            "auth": "凭据失效/权限不足或鉴权配置有误",
            "data": "前置数据不存在或变量未提取成功",
            "blocked": "出网白名单 / 生产保护拦截了请求",
            "case": "用例本身有误（DSL / 变量 / 引用）",
            "contract": "响应结构与接口文档不一致（文档过期或实现偏离）",
            "server": "服务端 5xx，疑似缺陷",
            "assertion": "业务结果与预期不符，疑似缺陷或预期需评审",
            "platform": "平台执行异常",
            "unconfirmed": "期望值来自 AI 观测/推断且尚未经人工确认：请在用例详情中确认（则按缺陷处理）或删除该期望",
        }.get(g["category"], "")
        clusters.append(g)
    store.api_replace_clusters(run_id, clusters)
    return clusters


def flaky_stats(store: Any, case_id: int, window: int) -> dict[str, Any]:
    items = store.api_case_items(case_id, limit=window)
    if not items:
        return {"runs": 0, "pass_rate": None, "flaky": 0, "flips": 0}
    statuses = [("passed" if i["status"] == "passed" else "failed") for i in items]
    flips = sum(1 for a, b in zip(statuses, statuses[1:]) if a != b)
    passed = statuses.count("passed")
    return {"runs": len(items), "pass_rate": round(passed / len(items), 3), "flaky": sum(1 for i in items if i["flaky"]),
            "flips": flips}


def finalize_api_run(store: Any, run_id: str) -> dict[str, Any]:
    """Clustering + flaky detection (+ auto-quarantine)."""
    settings = load_api_settings()
    run = store.get_exec_run(run_id) or {}
    api_items = [i for i in run.get("items") or [] if i.get("case_type") == "api_case"]
    if not api_items:
        return {}
    clusters = cluster_failures(store, run_id)
    quarantined = []
    window = int(settings.get("flaky_window") or 10)
    for item in api_items:
        stats = flaky_stats(store, int(item["script_id"]), window)
        unstable = stats["runs"] >= 3 and (stats["flaky"] >= 2 or stats["flips"] >= 3)
        if unstable and settings.get("auto_quarantine"):
            case = store.api_get_case(int(item["script_id"]))
            if case and case["status"] == "published":
                store.api_update_case(case["id"], {"status": "quarantined"})
                store.api_audit("system", "case.quarantine", f"case:{case['id']}", {"run_id": run_id, **stats})
                quarantined.append(case["id"])
    return {"clusters": len(clusters), "quarantined": quarantined}


__all__ = ["ApiRunContext", "classify_step", "cluster_failures", "finalize_api_run", "flaky_stats", "make_context", "run_api_item"]
