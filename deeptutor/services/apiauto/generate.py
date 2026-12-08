"""Intelligent case generation + validation loop (design §5.2–§5.4).

Pipeline of one generation job::

    resolve scope (defs / test points)
      → rule cases (zero tokens)            rules.generate_rule_cases
      → CRUD chains (dependency graph)      rules.crud_chains
      → LLM business + scenario cases       (optional, budgeted, cached)
      → validation on the chosen environment
           passed       → status "validated"
           case_issue   → repair (LLM, ≤ repair_rounds) — expectations frozen
           defect       → kept as draft + defect draft (never "repaired")
           env          → environment problem (not counted against quality)
           uncertain    → "待确认": a human picks the expectation
      → persisted as draft / validated cases with full provenance

The iron rule (§5.4) is enforced in code: a repaired case is accepted only
when :func:`dsl.business_expectations` is unchanged.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from deeptutor.services.apiauto import rules
from deeptutor.services.apiauto import envelope as envelope_mod
from deeptutor.services.apiauto import expectations as exp_mod
from deeptutor.services.apiauto.ai import AiUnavailable, BudgetExceeded, TokenMeter, llm_json, mask_for_llm
from deeptutor.services.apiauto.dsl import DslError, business_expectations, dump_case, normalize_case, step_api_keys, validate_case
from deeptutor.services.apiauto.engine import CaseRunner, load_environment
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)

CATEGORIES = ("passed", "repaired", "case_issue", "defect", "blocked", "env", "uncertain")
_JOB_LOCK = asyncio.Lock()
_TASKS: dict[str, asyncio.Task] = {}
_CANCEL: dict[str, asyncio.Event] = {}

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_DSL_BRIEF = """用例 DSL（JSON 形式输出，字段与 YAML 等价）：
{"name": "中文标题", "intent": "测试意图", "priority": "P0|P1|P2", "confidence": 0.0-1.0,
 "variables": {}, "setup": [step], "steps": [step], "teardown": [step]}
step = {"name": "步骤名", "api": "METHOD /path（必须逐字使用接口清单中的 METHOD 与 path）",
        "request": {"path_params": {}, "params": {}, "headers": {}, "json": {} 或 "form": {}},
        "extract": {"变量名": "$.jsonpath"} 或 {"变量名": {"header": "响应头名"}},
        "assert": [{"status": 200}, {"jsonpath": "$.x", "equals": 1}, {"jsonpath": "$.list", "length_gt": 0},
                   {"jsonpath": "$.name", "exists": true}, {"schema": "response"}]}
变量引用写成 "{{var}}"；内置函数 {{$uuid}} {{$randInt(1,100)}} {{$prefix}}（测试数据前缀）{{$email}} {{$phone}}。
请求中不要写 url/method（由 api 决定），不要写 Authorization 等鉴权头（由环境鉴权配置注入）。"""

_SYSTEM_GEN = (
    "你是资深接口测试专家。只能使用用户给出的接口清单中真实存在的接口和字段，严禁编造接口、字段或错误码。"
    "期望值必须有依据（文档、示例或通用 HTTP 语义）；依据不足时降低 confidence。只输出 JSON 对象。"
)

_SYSTEM_REPAIR = (
    "你是接口自动化用例修复助手。只允许修改“怎么调用”：URL 参数、请求体构造、变量提取、前置/清理步骤；"
    "绝对不允许修改任何断言（状态码类别、错误码、业务字段期望值）。只输出 JSON 对象。"
)


def _gen_prompt(defs_text: str, *, mode: str, existing: list[str], per_api: int, hint: str, points: list[dict[str, Any]] | None,
                rules_text: str = "") -> str:
    from deeptutor.services.apiauto.expectations import SOURCE_BRIEF

    if mode == "scenario":
        task = (
            "任务：根据接口之间的数据依赖（某接口响应字段被另一接口请求使用）推断 1–3 条**核心业务链路**场景用例，"
            "例如 登录 → 浏览商品 → 加入购物车 → 下单 → 查询订单。每条链路用 extract 把上一步的结果传给下一步，"
            "每一步都要有断言；需要清理的数据在 teardown 中清理。"
        )
    elif mode == "points":
        task = (
            "任务：为下列测试点逐条生成可执行的接口用例（每个测试点 1 条，最多 2 条），"
            "并在用例中用 \"test_points\": [测试点id] 标注来源。测试点：\n"
            + json.dumps([{"id": p["id"], "title": p["title"], "intent": p.get("intent"), "module": p.get("module"),
                           "category": p.get("test_category")} for p in points or []], ensure_ascii=False)
        )
    else:
        task = (
            f"任务：为这些接口补充**业务语义类**用例（每个接口最多 {per_api} 条），重点是规则引擎做不到的："
            "业务规则、状态流转、关联数据一致性、列表筛选正确性、业务错误码。不要重复下面已有的用例标题。"
        )
    return (
        f"{task}\n\n{_DSL_BRIEF}\n{SOURCE_BRIEF}\n\n接口清单（* 表示必填）：\n{defs_text}\n\n"
        + (f"{rules_text}\n\n" if rules_text else "")
        + (f"补充说明：{hint}\n\n" if hint else "")
        + (f"已有用例标题（不要重复）：{json.dumps(existing[:80], ensure_ascii=False)}\n\n" if existing else "")
        + '输出：{"cases": [用例, ...]}'
    )


# ---------------------------------------------------------------------------
# AI case sanitising
# ---------------------------------------------------------------------------


def sanitize_ai_case(raw: Any, defs_by_key: dict[tuple[str, str], dict[str, Any]], *, service: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Only interfaces/fields of the asset library survive; unknown body
    fields are dropped (logged). Returns (case | None, warnings)."""
    warnings: list[str] = []
    if not isinstance(raw, dict):
        return None, ["not an object"]
    case = {k: raw[k] for k in ("name", "intent", "priority", "confidence", "variables", "setup", "steps", "teardown",
                                 "test_points", "data") if k in raw}
    case["tags"] = ["ai"] + [str(t) for t in raw.get("tags") or []][:3]
    if service:
        case["service"] = service
    for phase in ("setup", "steps", "teardown"):
        clean_steps = []
        for step in case.get(phase) or []:
            if not isinstance(step, dict):
                continue
            api = str(step.get("api") or "").strip()
            method, _, path = api.partition(" ")
            key = (method.upper(), path.strip())
            d = defs_by_key.get(key)
            if d is None:
                warnings.append(f"dropped step with unknown interface: {api or '(none)'}")
                if phase == "steps":
                    return None, warnings
                continue
            req = dict(step.get("request") or {})
            for k in ("url", "method"):
                req.pop(k, None)
            for hk in list((req.get("headers") or {}).keys()):
                if hk.lower() in ("authorization", "cookie", "access-token", "x-api-key", "api_key"):
                    req["headers"].pop(hk, None)
            # the asset's media type wins: models often default to JSON for form endpoints
            ctype = str((d.get("body") or {}).get("content_type") or "")
            target = "form" if "x-www-form-urlencoded" in ctype else "multipart" if "multipart" in ctype else "json" if "json" in ctype else ""
            if target:
                for bk in ("json", "form", "multipart"):
                    if bk != target and isinstance(req.get(bk), dict) and target not in req:
                        req[target] = req.pop(bk)
                        warnings.append(f"{api}: body sent as {target} ({ctype}) instead of {bk}")
            body_schema = (d.get("body") or {}).get("schema") or {}
            props = body_schema.get("properties") if isinstance(body_schema, dict) else None
            for bk in ("json", "form"):
                if isinstance(req.get(bk), dict) and props:
                    unknown = [f for f in req[bk] if f not in props]
                    for f in unknown:
                        req[bk].pop(f, None)
                    if unknown:
                        warnings.append(f"{api}: dropped unknown body fields {unknown}")
            req["method"], req["url"] = d["method"], d["path"]
            new_step = {"name": str(step.get("name") or api), "api": f"{d['method']} {d['path']}", "request": req,
                        "extract": step.get("extract") or {}, "assert": [a for a in step.get("assert") or [] if isinstance(a, dict)]}
            if step.get("when"):
                new_step["when"] = step["when"]
            if "auth" in step and (step["auth"] is None or isinstance(step["auth"], str)):
                new_step["auth"] = step["auth"]  # e.g. "none" for an anonymous step — part of the test meaning
            if isinstance(step.get("sleep_ms"), (int, float)) and not isinstance(step.get("sleep_ms"), bool):
                new_step["sleep_ms"] = step["sleep_ms"]
            clean_steps.append(new_step)
        case[phase] = clean_steps
    case["name"] = str(case.get("name") or "AI 用例")[:200]
    try:
        conf = float(case.get("confidence") if case.get("confidence") is not None else 0.6)
    except (TypeError, ValueError):
        conf = 0.6
    case["confidence"] = max(0.0, min(1.0, conf))
    try:
        case = validate_case(case)
    except DslError as exc:
        return None, warnings + [f"invalid DSL: {exc.issues[0]}"]
    if not any(s.get("assert") for s in case["steps"]):
        return None, warnings + ["case without assertions"]
    return case, warnings


# ---------------------------------------------------------------------------
# Validation classification (§5.4)
# ---------------------------------------------------------------------------


def classify_result(result: dict[str, Any], meta: dict[str, Any]) -> tuple[str, str]:
    """→ (category, reason) for a validation run."""
    if result.get("status") == "passed":
        return "passed", ""
    steps = result.get("steps") or []
    bad = next((s for s in steps if s.get("status") in ("failed", "error") and s.get("phase") != "teardown"), None)
    kind = result.get("error_kind") or (bad or {}).get("error_kind") or ""
    if bad is None:
        return ("env", result.get("error") or "") if kind == "env" else ("case_issue", result.get("error") or "case error")
    code = (bad.get("response") or {}).get("status")
    err = bad.get("error") or ""
    if kind in ("env", "blocked"):
        return "env", err
    if kind == "auth":
        return "env", f"鉴权失败：{err}"
    if kind == "case":
        return "case_issue", err
    if code in (502, 503, 504):
        return "env", f"HTTP {code}"
    if isinstance(code, int) and code >= 500:
        if bad.get("phase") == "setup":
            # the target interface was never reached: one root cause, reported once on its own case
            return "blocked", f"被前置接口阻塞（返回 {code}）：{bad.get('method')} {bad.get('url')}"
        return "defect", f"接口返回 {code}：{bad.get('method')} {bad.get('url')}"
    failed = [a for a in bad.get("assertions") or [] if not a.get("passed")]
    if failed and all(a.get("pending") for a in failed):
        return "uncertain", "与未确认的期望不符（期望来源无法核实）：" + "; ".join(str(a.get("message")) for a in failed)[:300]
    if any(a.get("type") == "schema" for a in failed) and all(a.get("type") in ("schema",) for a in failed):
        return "defect", "响应违反接口文档 Schema：" + "; ".join(str(a.get("message")) for a in failed)[:300]
    if bad.get("phase") == "setup":
        return "case_issue", f"前置步骤失败（HTTP {code}）"
    polarity = meta.get("polarity") or "positive"
    basis = meta.get("expect_basis") or "convention"
    confidence = float(meta.get("confidence") or 0.6)
    biz_fail = next((a for a in failed if a.get("envelope")), None)
    if biz_fail is not None and not any(a.get("type") == "status" for a in failed):
        # business verdict of the response envelope (HTTP status alone says nothing here)
        msg = str(biz_fail.get("message") or "")[:200]
        negative_expect = str(biz_fail.get("op") or "") in ("not_equals", "not_in")
        if polarity == "positive" and not negative_expect:
            return "case_issue", f"业务失败（{msg}），参数构造或前置数据可能有误"
        if meta.get("design_method") == "auth":
            return "defect", "未携带凭据业务仍然成功（鉴权未生效）"
        if basis == "documented" and confidence >= 0.7:
            return "defect", f"非法输入被业务层接受（{msg}）"
        return "uncertain", f"非法输入被业务层接受（{msg}，文档无明确依据）"
    status_fail = next((a for a in failed if a.get("type") == "status"), None)
    if status_fail is not None:
        if code in (401, 403) and meta.get("design_method") != "auth":
            return "env", f"HTTP {code}（凭据或权限配置）"
        if polarity == "positive":
            if code == 404:
                return "case_issue", "资源不存在（前置数据缺失或 ID 构造错误）"
            if code in (400, 405, 409, 415, 422):
                return "case_issue", f"HTTP {code}（参数构造可能有误）"
            return "uncertain", f"期望 {status_fail.get('expected')}，实际 {code}"
        # negative cases: the server accepted what it should reject
        if isinstance(code, int) and 200 <= code < 300:
            if meta.get("design_method") == "auth":
                return "defect", "未携带凭据仍然访问成功（鉴权未生效）"
            if basis == "documented" and confidence >= 0.7:
                return "defect", f"非法输入被接受（文档声明 {status_fail.get('expected')}，实际 {code}）"
            return "uncertain", f"非法输入被接受（期望 {status_fail.get('expected')}，实际 {code}，文档无明确依据）"
        return "uncertain", f"期望 {status_fail.get('expected')}，实际 {code}"
    if failed:
        if confidence < 0.7 or (basis != "documented" and meta.get("source") == "ai" and confidence < 0.8):
            return "uncertain", "业务期望依据不足：" + "; ".join(str(a.get("message")) for a in failed)[:300]
        return "defect", "业务结果与预期不符：" + "; ".join(str(a.get("message")) for a in failed)[:300]
    return "uncertain", err or "unknown failure"


def _observed_status(res: dict[str, Any] | None) -> int | None:
    for s in (res or {}).get("steps") or []:
        if s.get("phase") == "step" and s.get("status") in ("failed", "error"):
            return (s.get("response") or {}).get("status")
    return None


def _polarity(case: dict[str, Any]) -> str:
    """positive when every main-step status expectation is 2xx/3xx (and no
    business-code assertion expects a failure)."""
    from deeptutor.services.apiauto.envelope import is_code_path

    for step in case.get("steps") or []:
        for a in step.get("assert") or []:
            if isinstance(a, dict) and ("not_equals" in a or "not_in" in a) and \
                    is_code_path(str(a.get("jsonpath") or "")):
                return "negative"
            if "status" in a:
                spec = a["status"]
                values = spec if isinstance(spec, list) else [spec]
                if any(str(v).strip()[:1] in ("4", "5") for v in values if not isinstance(v, dict)):
                    return "negative"
    return "positive"


def evidence_for_llm(result: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    steps = []
    for s in (result.get("steps") or [])[:6]:
        steps.append(mask_for_llm({
            "phase": s.get("phase"), "name": s.get("name"), "status": s.get("status"), "method": s.get("method"),
            "url": s.get("url"), "request_body": (s.get("request") or {}).get("body"),
            "response_status": (s.get("response") or {}).get("status"),
            "response_body": (s.get("response") or {}).get("body") or (s.get("response") or {}).get("text"),
            "failed_assertions": [a for a in s.get("assertions") or [] if not a.get("passed")][:4],
            "error": s.get("error"),
        }, secrets, limit=1500))
    return {"status": result.get("status"), "error": result.get("error"), "steps": steps}


async def repair_case(case: dict[str, Any], result: dict[str, Any], reason: str, defs_text: str, *, meter: TokenMeter,
                      secrets: list[str], defs_by_key: dict[tuple[str, str], dict[str, Any]], service: str) -> tuple[dict[str, Any] | None, str]:
    """LLM repair constrained by the iron rule. Returns (new case | None, note)."""
    payload = {k: v for k, v in case.items() if not k.startswith("_")}
    prompt = (
        f"下面的接口用例在验证环境执行失败，初步判断是“用例问题”：{reason}\n\n"
        f"用例（JSON）：\n{json.dumps(payload, ensure_ascii=False)[:6000]}\n\n"
        f"执行证据（已脱敏）：\n{json.dumps(evidence_for_llm(result, secrets), ensure_ascii=False)[:6000]}\n\n"
        f"相关接口：\n{defs_text[:5000]}\n\n{_DSL_BRIEF}\n\n"
        "请只修改调用方式（参数、请求体、变量提取、补充前置/清理步骤），保持 steps 中的所有 assert 原样不动。"
        '输出：{"case": 修复后的完整用例, "note": "修改说明"}'
    )
    data = await llm_json(prompt, system=_SYSTEM_REPAIR, meter=meter, kind="apiauto_repair", max_tokens=3000)
    raw = (data or {}).get("case") if isinstance(data, dict) else None
    fixed, warns = sanitize_ai_case(raw, defs_by_key, service=service)
    if fixed is None:
        return None, "repair rejected: " + "; ".join(warns)[:200]
    if business_expectations(fixed) != business_expectations(case):
        return None, "repair rejected: business expectations were changed (iron rule)"
    for key in ("name", "intent", "priority", "tags", "test_points", "confidence"):
        if key in case:
            fixed[key] = case[key]
    from deeptutor.services.apiauto.dsl import keep_assert_meta

    keep_assert_meta(fixed, case)
    return fixed, str((data or {}).get("note") or "")[:300]


# ---------------------------------------------------------------------------
# Job
# ---------------------------------------------------------------------------


class _Chunk(list):
    """A re-queued half batch (never split again)."""

    _split = True


def _cache_key(defs: list[dict[str, Any]], config: dict[str, Any], mode: str) -> str:
    raw = json.dumps({"fp": sorted(d.get("fingerprint") or str(d["id"]) for d in defs), "mode": mode,
                      "per_api": config.get("per_api"), "hint": config.get("hint") or "",
                      "points": config.get("point_ids") or [], "rules": config.get("_rules") or "",
                      "v": 2}, sort_keys=True)  # v2: expectation sources in the prompt
    return "gen:" + hashlib.sha1(raw.encode()).hexdigest()


class GenJob:
    def __init__(self, store: Any, webauto_root: Path, job_id: str, config: dict[str, Any], *, actor: str,
                 transport: Any = None) -> None:
        self.store = store
        self.root = Path(webauto_root)
        self.job_id = job_id
        self.config = config
        self.actor = actor
        self.transport = transport
        self.settings = load_api_settings()
        self.log: list[dict[str, Any]] = []
        self.stats: dict[str, Any] = {"phase": "queued", "total": 0, "rule": 0, "ai": 0, "validated": 0, "done": 0,
                                      **{c: 0 for c in CATEGORIES}, "dropped": 0}
        budget = int(config.get("budget_tokens") or self.settings["ai_job_budget_tokens"])
        self.meter = TokenMeter(store, min(budget, int(self.settings["ai_job_budget_tokens"])), int(self.settings["ai_daily_budget_tokens"]))
        self.cancel = asyncio.Event()

    # -- progress ----------------------------------------------------------
    def emit(self, message: str, level: str = "info", **extra: Any) -> None:
        self.log.append({"t": round(time.time(), 2), "level": level, "msg": message, **extra})
        self.log = self.log[-300:]
        self.flush()

    def flush(self, **fields: Any) -> None:
        self.stats["tokens"] = self.meter.used
        self.stats["llm_calls"] = self.meter.calls
        self.stats["cache_hits"] = self.meter.cache_hits
        self.store.api_update_gen_job(self.job_id, stats=self.stats, log=self.log, tokens_used=self.meter.used, **fields)

    # -- scope ---------------------------------------------------------------
    def _defs(self) -> list[dict[str, Any]]:
        cfg = self.config
        if cfg.get("def_ids"):
            return self.store.api_list_defs(ids=[int(i) for i in cfg["def_ids"]])
        if cfg.get("service_id"):
            return self.store.api_list_defs(service_id=int(cfg["service_id"]))
        return self.store.api_list_defs(app_id=cfg.get("app_id")) if cfg.get("app_id") is not None else self.store.api_list_defs()

    def _points(self) -> list[dict[str, Any]]:
        ids = [int(i) for i in self.config.get("point_ids") or []]
        if not ids:
            return []
        try:
            from deeptutor.services.testcase.store import get_testcase_store

            return get_testcase_store().get_points(ids)
        except Exception as exc:  # noqa: BLE001
            self.emit(f"无法读取测试点：{exc}", "warn")
            return []

    # -- main ----------------------------------------------------------------
    async def run(self) -> None:
        try:
            await self._run()
            status = "cancelled" if self.cancel.is_set() else "done"
            self.stats["phase"] = status
            self.flush(status=status, finished_at=time.time())
        except Exception as exc:  # noqa: BLE001
            logger.exception("[apiauto gen %s] failed", self.job_id)
            self.stats["phase"] = "error"
            self.emit(f"生成任务失败：{exc}", "error")
            self.flush(status="error", error=str(exc)[:1000], finished_at=time.time())

    async def _run(self) -> None:
        cfg = self.config
        self.store.api_update_gen_job(self.job_id, status="running")
        defs = self._defs()
        points = self._points() if cfg.get("source_kind") == "test_points" else []
        all_defs = self.store.api_list_defs(app_id=cfg.get("app_id")) if cfg.get("app_id") is not None else self.store.api_list_defs()
        services = {s["id"]: s["name"] for s in self.store.api_list_services()}
        if not defs:
            raise ValueError("没有可用的接口资产（请先导入接口文档）")
        self.emit(f"范围：{len(defs)} 个接口" + (f"，{len(points)} 个测试点" if points else ""))
        strategies = [s for s in cfg.get("strategies") or rules.DEFAULT_STRATEGIES]
        per_api = int(cfg.get("per_api") or 8)
        candidates: list[dict[str, Any]] = []
        self.envelopes = await self._ensure_envelopes(defs, all_defs, services)
        defs_by_key_all = {(d["method"], d["path"]): d for d in all_defs}

        def env_for_step(step: dict[str, Any]) -> dict[str, Any] | None:
            m, _, pth = str(step.get("api") or "").partition(" ")
            d = defs_by_key_all.get((m.upper(), pth.strip()))
            return self.envelopes.get(d["service_id"]) if d else None

        self._env_for_step = env_for_step

        # 1) rules (not for test-point generation: those are semantic by nature)
        if cfg.get("source_kind") != "test_points" and cfg.get("use_rules", True):
            self.stats["phase"] = "rules"
            rule_cases = rules.generate_rule_cases(defs, strategies=strategies, per_api=per_api, service_names=services, all_defs=all_defs)
            if "crud_chain" in strategies:
                rule_cases += rules.crud_chains(defs, service_names=services, all_defs=all_defs)
            enveloped = 0
            for c in rule_cases:
                c["_meta"]["source"] = "rule"
                if self.envelopes and envelope_mod.apply_to_case(c, env_for_step):
                    enveloped += 1
            if enveloped:
                self.emit(f"按业务成功约定为 {enveloped} 条规则用例补充业务码断言")
            candidates += rule_cases
            self.stats["rule"] = len(rule_cases)
            self.emit(f"规则引擎生成 {len(rule_cases)} 条（0 token）")

        # skip what the library already has for these interfaces (re-running a job must not duplicate cases)
        scope_ids = {d["id"] for d in defs}
        have, _ = self.store.api_list_cases(limit=5000)
        have_titles = {c["title"] for c in have if c.get("status") not in ("deprecated", "archived")
                       and scope_ids & set(c.get("api_def_ids") or [])}

        def drop_existing() -> None:
            nonlocal candidates
            before = len(candidates)
            candidates = [c for c in candidates if c["name"] not in have_titles]
            if before - len(candidates):
                self.stats["skipped_existing"] = self.stats.get("skipped_existing", 0) + before - len(candidates)
                self.emit(f"跳过 {before - len(candidates)} 条用例库中已存在的同名用例")

        drop_existing()
        # 2) LLM
        if cfg.get("use_ai", True):
            self.stats["phase"] = "ai"
            candidates += await self._ai_cases(defs, all_defs, services, points,
                                               existing=[c["name"] for c in candidates] + sorted(have_titles), per_api=per_api)
            drop_existing()  # cached / non-compliant model output
        if self.cancel.is_set():
            return
        self.stats["total"] = len(candidates)
        self.flush()

        # 3) validation
        validated: list[tuple[dict[str, Any], str, str, dict[str, Any] | None]] = []
        env_id = cfg.get("env_id")
        if env_id and cfg.get("validate", True):
            self.stats["phase"] = "validating"
            self.emit(f"在验证环境 #{env_id} 实跑 {len(candidates)} 条用例")
            validated = await self._validate(candidates, int(env_id), all_defs, services)
        else:
            validated = [(c, "uncertain", "未验证（未选择验证环境）", None) for c in candidates]
        if self.cancel.is_set():
            return

        # 4) persist
        self.stats["phase"] = "saving"
        case_ids = self._persist(validated, points)
        self.flush(case_ids=case_ids)
        self.emit(f"完成：入库 {len(case_ids)} 条 · 通过 {self.stats['passed']} · 已修复 {self.stats['repaired']} · "
                  f"疑似缺陷 {self.stats['defect']} · 依赖阻塞 {self.stats['blocked']} · 环境问题 {self.stats['env']} · 待确认 {self.stats['uncertain']} · "
                  f"用例问题 {self.stats['case_issue']} · token {self.meter.used}")

    async def _ensure_envelopes(self, defs: list[dict[str, Any]], all_defs: list[dict[str, Any]],
                                services: dict[int, str]) -> dict[int, dict[str, Any]]:
        """Business envelopes of the services in scope; detects (and saves, ``source: auto``)
        one for services that have never been configured, from recent real responses or a
        few safe GET probes in the validation environment."""
        out: dict[int, dict[str, Any]] = {}
        for sid in sorted({d["service_id"] for d in defs if d.get("service_id")}):
            row = self.store.api_get_service(sid)
            if not row:
                continue
            meta = row.get("meta") or {}
            if "envelope" in meta:  # configured (possibly explicitly disabled)
                env = envelope_mod.normalize(meta.get("envelope"))
                if env:
                    out[sid] = env
                continue
            svc_defs = [d for d in all_defs if d.get("service_id") == sid]
            samples = self.store.api_response_samples([d["id"] for d in svc_defs])
            by_id = {d["id"]: f"{d['method']} {d['path']}" for d in svc_defs}
            pairs = [(by_id.get(i, str(i)), st, b) for i, st, b in samples]
            if len({k for k, _s, b in pairs if isinstance(b, dict)}) < 2 and self.config.get("env_id"):
                pairs += await self._probe(svc_defs, services.get(sid, ""))
            found = envelope_mod.detect(pairs)
            if found:
                self.store.api_update_service(sid, {"meta": {**meta, "envelope": found}})
                self.store.api_audit(self.actor or "system", "service.envelope_detect", f"service:{sid}", found)
                out[sid] = envelope_mod.normalize(found) or {}
                self.emit(f"服务「{row['name']}」自动识别业务成功约定：{envelope_mod.describe(out[sid])}"
                          "（可在 接口资产 → 服务 中修改或关闭）")
        return {k: v for k, v in out.items() if v}

    async def _probe(self, svc_defs: list[dict[str, Any]], service: str) -> list[tuple[str, int, Any]]:
        """A few safe GET calls (positive rule requests) to sample real responses."""
        gets = [d for d in svc_defs if d["method"] == "GET" and d.get("status") != "removed"][:4]
        if not gets:
            return []
        cases = [c for c in rules.generate_rule_cases(gets, strategies=["positive"], per_api=1, service_names={gets[0]["service_id"]: service},
                                                      all_defs=svc_defs) if not c.get("setup")]
        out: list[tuple[str, int, Any]] = []
        try:
            env = load_environment(self.store, self.root, int(self.config["env_id"]))
            async with CaseRunner(self.store, self.root, env, run_id=f"probe{self.job_id[-6:]}", actor=self.actor,
                                  transport=self.transport) as runner:
                for c in cases[:4]:
                    body = {k: v for k, v in c.items() if not k.startswith("_")}
                    res = await runner.run_case({"content": dump_case(body), "kind": "dsl"})
                    for st in res.get("steps") or []:
                        resp = st.get("response") or {}
                        if resp.get("status"):
                            out.append((c["steps"][0]["api"], int(resp["status"]), resp.get("body")))
        except Exception as exc:  # noqa: BLE001 — detection is best effort
            self.emit(f"业务成功约定探测失败：{exc}", "warn")
        return out

    async def _ai_cases(self, defs: list[dict[str, Any]], all_defs: list[dict[str, Any]], services: dict[int, str],
                        points: list[dict[str, Any]], *, existing: list[str], per_api: int) -> list[dict[str, Any]]:
        from deeptutor.services.apiauto.ai import ai_available

        if not ai_available():
            self.emit("未配置大模型，跳过 AI 生成（只用规则）", "warn")
            return []
        defs_by_key = {(d["method"], d["path"]): d for d in all_defs}
        out: list[dict[str, Any]] = []
        jobs: list[tuple[str, list[dict[str, Any]]]] = []
        if points:
            for i in range(0, len(points), 6):
                jobs.append(("points", points[i:i + 6]))
        else:
            batch = int(self.config.get("ai_batch") or 8)
            if self.config.get("ai_business", True):
                for i in range(0, len(defs), batch):
                    jobs.append(("business", defs[i:i + batch]))
            if "crud_chain" in (self.config.get("strategies") or rules.DEFAULT_STRATEGIES) or self.config.get("scenario", True):
                jobs.append(("scenario", defs[:60]))
        graph = rules.dependency_graph(all_defs)
        rules_by_service = exp_mod.service_rules(self.store, service_ids={d["service_id"] for d in defs if d.get("service_id")})
        code_paths = {services.get(sid): e["code_path"] for sid, e in (getattr(self, "envelopes", None) or {}).items() if e}
        for mode, chunk in jobs:
            if self.cancel.is_set():
                break
            scope_defs = defs if mode == "points" else chunk
            if mode == "scenario":
                ids = {d["id"] for d in chunk}
                related = {e["from"] for e in graph["edges"] if e["to"] in ids} | {e["to"] for e in graph["edges"] if e["from"] in ids}
                scope_defs = chunk + [d for d in all_defs if d["id"] in related and d["id"] not in ids]
            defs_text = rules.summarize_defs(scope_defs, limit_chars=14000)
            if mode == "scenario" and graph["edges"]:
                defs_text += "\n依赖（生产者 → 消费者）：\n" + "\n".join(
                    f"#{e['from']} {e['field']} → #{e['to']} {e['param']}" for e in graph["edges"][:40])
            rules_text = exp_mod.rules_prompt({n: r for n, r in rules_by_service.items()
                                               if n in {services.get(d.get("service_id")) for d in scope_defs}})
            key = _cache_key(scope_defs, {**self.config, "point_ids": [p["id"] for p in chunk] if mode == "points" else [],
                                          "_rules": hashlib.sha1(rules_text.encode()).hexdigest() if rules_text else ""}, mode)
            cached = self.store.api_cache_get(key) if self.config.get("use_cache", True) else None
            if cached is not None:
                raw_cases = cached
                self.meter.cache_hits += 1
                self.emit(f"[{mode}] 命中缓存：{len(raw_cases)} 条（0 token）")
            else:
                env_lines = sorted({f"服务 {services.get(sid, sid)}：{envelope_mod.describe(e)}" for sid, e in (getattr(self, "envelopes", None) or {}).items()
                                    if any(d.get("service_id") == sid for d in scope_defs)})
                hint = "\n".join([str(self.config.get("hint") or "")] + env_lines).strip()
                prompt = _gen_prompt(defs_text, mode=mode, existing=existing, per_api=min(per_api, 4),
                                     hint=hint, points=chunk if mode == "points" else None,
                                     rules_text=rules_text)
                try:
                    data = await llm_json(prompt, system=_SYSTEM_GEN, meter=self.meter, kind="apiauto_generate",
                                          max_tokens=6000 if mode != "business" else 5000)
                except BudgetExceeded as exc:
                    self.emit(f"Token 预算不足，降级为只用规则：{exc}", "warn")
                    break
                except AiUnavailable as exc:
                    self.emit(f"[{mode}] 大模型调用失败：{exc}", "warn")
                    data = None
                raw_cases = (data or {}).get("cases") if isinstance(data, dict) else None
                raw_cases = raw_cases if isinstance(raw_cases, list) else []
                if not raw_cases:
                    # empty / truncated answers happen with large batches: retry once as two halves
                    if mode == "business" and len(chunk) > 2 and not getattr(chunk, "_split", False):
                        half = len(chunk) // 2
                        jobs.append((mode, _Chunk(chunk[:half])))
                        jobs.append((mode, _Chunk(chunk[half:])))
                        self.emit(f"[{mode}] 大模型返回为空，拆成两批重试", "warn")
                    else:
                        self.emit(f"[{mode}] 大模型返回 0 条", "warn")
                    continue
                self.store.api_cache_put(key, raw_cases)
                self.emit(f"[{mode}] 大模型返回 {len(raw_cases)} 条（累计 {self.meter.used} token）")
            for raw in raw_cases:
                first_api = None
                if isinstance(raw, dict):
                    for s in raw.get("steps") or []:
                        if isinstance(s, dict) and s.get("api"):
                            first_api = str(s["api"])
                            break
                d0 = None
                if first_api:
                    m, _, p = first_api.partition(" ")
                    d0 = defs_by_key.get((m.upper(), p.strip()))
                service = services.get(d0["service_id"]) if d0 else ""
                case, warns = sanitize_ai_case(raw, defs_by_key, service=service or "")
                for w in warns[:3]:
                    self.emit(f"[{mode}] {w}", "warn")
                if case is None:
                    self.stats["dropped"] += 1
                    continue
                if getattr(self, "envelopes", None):
                    envelope_mod.apply_to_case(case, self._env_for_step)
                # expectation sources (P2-C): untraceable business values become 待确认
                case_defs = [defs_by_key[k] for k in step_api_keys(case) if k in defs_by_key]
                src = exp_mod.verify_sources(case, defs=case_defs, rules=rules_by_service.get(service or "", []),
                                             code_paths={code_paths[service]} if code_paths.get(service) else set())
                if src["pending"]:
                    self.stats["pending_expectations"] = self.stats.get("pending_expectations", 0) + src["pending"]
                if mode == "scenario":
                    case["tags"] = sorted(set(case["tags"]) | {"scenario"})
                if mode == "points":
                    valid_ids = {p["id"] for p in chunk}
                    tps = [int(t) for t in case.get("test_points") or [] if str(t).isdigit() and int(t) in valid_ids]
                    case["test_points"] = tps or [chunk[0]["id"]]
                case["_meta"] = {"source": "ai", "design_method": mode, "confidence": case.get("confidence", 0.6),
                                 "expect_basis": "ai", "polarity": _polarity(case), "def_id": d0["id"] if d0 else None}
                out.append(case)
                existing.append(case["name"])
            self.stats["ai"] = len(out)
            self.flush()
        return out

    async def _validate(self, candidates: list[dict[str, Any]], env_id: int, all_defs: list[dict[str, Any]],
                        services: dict[int, str]) -> list[tuple[dict[str, Any], str, str, dict[str, Any] | None]]:
        env = load_environment(self.store, self.root, env_id)
        defs_by_key = {(d["method"], d["path"]): d for d in all_defs}
        rounds = int(self.settings.get("repair_rounds") or 0)
        sem = asyncio.Semaphore(4)
        results: list[Any] = [None] * len(candidates)

        async def one(i: int, case: dict[str, Any], runner: CaseRunner) -> None:
            async with sem:
                if self.cancel.is_set():
                    results[i] = (case, "uncertain", "cancelled", None)
                    return
                meta = case.get("_meta") or {}
                body = {k: v for k, v in case.items() if not k.startswith("_")}
                res = await runner.run_case({"content": dump_case(body), "kind": "dsl"})
                category, reason = classify_result(res, meta)
                attempts = 0
                can_repair = meta.get("source") == "ai" or bool(self.config.get("repair_rule_cases"))
                while category == "case_issue" and attempts < rounds and can_repair:
                    attempts += 1
                    try:
                        defs_text = rules.summarize_defs([defs_by_key[k] for k in step_api_keys(body) if k in defs_by_key])
                        fixed, note = await repair_case(body, res, reason, defs_text, meter=self.meter, secrets=env.secrets(),
                                                        defs_by_key=defs_by_key, service=body.get("service") or "")
                    except (BudgetExceeded, AiUnavailable) as exc:
                        self.emit(f"修复跳过：{exc}", "warn")
                        break
                    if fixed is None:
                        self.emit(f"「{body['name'][:40]}」{note}", "warn")
                        break
                    res2 = await runner.run_case({"content": dump_case(fixed), "kind": "dsl"})
                    cat2, reason2 = classify_result(res2, meta)
                    self.emit(f"修复第 {attempts} 轮「{body['name'][:40]}」→ {cat2}" + (f"（{note}）" if note else ""))
                    body, res, category, reason = fixed, res2, cat2, reason2
                    if category == "passed":
                        category = "repaired"
                        break
                body["_meta"] = {**meta, "repair_rounds": attempts}
                results[i] = (body, category, reason, res)
                self.stats[category] = self.stats.get(category, 0) + 1
                self.stats["done"] += 1
                if self.stats["done"] % 5 == 0:
                    self.flush()

        async with CaseRunner(self.store, self.root, env, run_id=f"gen{self.job_id[-6:]}", cancel=self.cancel,
                              actor=self.actor, transport=self.transport) as runner:
            await asyncio.gather(*(one(i, c, runner) for i, c in enumerate(candidates)))
        # A 5xx on an interface that other generated cases exercise successfully is most
        # likely triggered by this case's input — still a robustness defect, but say so.
        ok_apis = {k for (c, cat, _r, _res) in results if cat in ("passed", "repaired") for k in step_api_keys(c)[:1]}
        for i, (c, cat, reason, res) in enumerate(results):
            if cat == "defect" and reason.startswith("接口返回 5") and step_api_keys(c)[:1] and step_api_keys(c)[0] in ok_apis:
                results[i] = (c, cat, reason + "（同一接口的其他用例通过，疑为特定输入触发的服务端异常）", res)
        self.flush()
        return results

    def _persist(self, validated: list[tuple[dict[str, Any], str, str, dict[str, Any] | None]],
                 points: list[dict[str, Any]]) -> list[int]:
        from deeptutor.services.apiauto.assets import bind_case_defs

        point_map = {p["id"]: p for p in points}
        case_ids: list[int] = []
        self._defect_keys: set[tuple[Any, ...]] = set()
        drop_categories = set(self.config.get("discard_categories") or [])
        for case, category, reason, res in validated:
            if category in drop_categories:
                continue
            meta = case.pop("_meta", {}) or {}
            if category == "uncertain" and not self.config.get("env_id"):
                category_saved = "unvalidated"
            else:
                category_saved = category
            tps = [int(t) for t in case.get("test_points") or []]
            req_ref = ""
            if tps and tps[0] in point_map:
                p = point_map[tps[0]]
                req_ref = f"{p.get('batch_id')}:{p.get('point_key') or p['id']}"
                case.setdefault("requirement_ref", req_ref)
            def_ids = bind_case_defs(self.store, case, app_id=None)
            status = "validated" if category in ("passed", "repaired") else "draft"
            case_id = self.store.api_create_case({
                "app_id": self.config.get("app_id"),
                "service_id": next((d["service_id"] for d in self.store.api_list_defs(ids=def_ids[:1])), None) if def_ids else None,
                "title": case["name"],
                "content": dump_case(case),
                "tags": case.get("tags") or [],
                "priority": case.get("priority") or ("P1" if meta.get("polarity") == "positive" else "P2"),
                "status": status,
                "source": meta.get("source") or "ai",
                "requirement_ref": req_ref,
                "test_point_ids": tps,
                "api_def_ids": def_ids,
                "gen_job_id": self.job_id,
                "meta": {"gen": {"category": category_saved, "reason": reason, "design_method": meta.get("design_method"),
                                 "confidence": meta.get("confidence"), "expect_basis": meta.get("expect_basis"),
                                 "polarity": meta.get("polarity"), "repair_rounds": meta.get("repair_rounds", 0),
                                 "validated_env": self.config.get("env_id"),
                                 "observed_status": _observed_status(res)}},
            }, author=f"ai:{self.actor}" if meta.get("source") == "ai" else self.actor,
                change_note=f"generated ({meta.get('source')}, {category_saved})")
            case_ids.append(case_id)
            if category == "defect" and res is not None:
                self._defect_draft(case_id, case, reason, res)
        return case_ids

    def _defect_draft(self, case_id: int, case: dict[str, Any], reason: str, res: dict[str, Any]) -> None:
        bad = next((s for s in res.get("steps") or [] if s.get("status") in ("failed", "error")), None) or {}
        expected = "; ".join(f"{a.get('type')}: {a.get('expected')}" for a in bad.get("assertions") or [] if not a.get("passed"))
        actual = (bad.get("response") or {}).get("status")
        # one draft per root cause: same interface + same server error (5xx) or same rule outcome
        from deeptutor.services.apiauto.runexec import _norm_path

        key = (bad.get("method"), _norm_path(str(bad.get("url") or "")), actual if isinstance(actual, int) and actual >= 500
               else reason.split("（")[0])
        if key in getattr(self, "_defect_keys", set()):
            return
        getattr(self, "_defect_keys", set()).add(key)
        body_md = "\n".join([
            f"**用例**：#{case_id} {case['name']}",
            f"**判定**：{reason}",
            f"**请求**：`{bad.get('method')} {bad.get('url')}`",
            f"**期望**：{expected or '-'}",
            f"**实际**：HTTP {actual}",
            "**复现（curl）**：",
            "```bash",
            bad.get("curl") or "",
            "```",
            "**响应片段**：",
            "```json",
            json.dumps((bad.get("response") or {}).get("body") or (bad.get("response") or {}).get("text"), ensure_ascii=False)[:1500],
            "```",
        ])
        self.store.api_create_defect({"case_id": case_id, "title": f"[疑似缺陷] {case['name']}"[:200], "body_md": body_md,
                                      "severity": "major" if isinstance(actual, int) and actual >= 500 else "normal",
                                      "created_by": f"ai-gen:{self.job_id}"})


# ---------------------------------------------------------------------------
# Job manager (one job at a time per process — 2-core server)
# ---------------------------------------------------------------------------


def start_job(store: Any, webauto_root: Path, config: dict[str, Any], *, actor: str, transport: Any = None) -> str:
    job_id = f"g{time.strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:6]}"
    clean = copy.deepcopy(config)
    store.api_create_gen_job(job_id, app_id=clean.get("app_id"), source_kind=str(clean.get("source_kind") or "defs"),
                             config=clean, created_by=actor)
    job = GenJob(store, webauto_root, job_id, clean, actor=actor, transport=transport)
    _CANCEL[job_id] = job.cancel

    async def runner() -> None:
        async with _JOB_LOCK:
            if job.cancel.is_set():
                job.flush(status="cancelled", finished_at=time.time())
                return
            await job.run()

    _TASKS[job_id] = asyncio.create_task(runner(), name=f"apiauto-gen-{job_id}")
    for jid in [j for j, t in _TASKS.items() if t.done()][:-20]:
        _TASKS.pop(jid, None)
        _CANCEL.pop(jid, None)
    return job_id


def cancel_job(job_id: str) -> bool:
    ev = _CANCEL.get(job_id)
    task = _TASKS.get(job_id)
    if ev is None or task is None or task.done():
        return False
    ev.set()
    return True


async def wait_job(job_id: str, timeout: float = 600) -> None:
    task = _TASKS.get(job_id)
    if task is not None:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout)


__all__ = ["GenJob", "cancel_job", "classify_result", "repair_case", "sanitize_ai_case", "start_job", "wait_job"]
