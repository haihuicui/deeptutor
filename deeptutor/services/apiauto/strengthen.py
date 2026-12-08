"""AI assertion strengthening (P2-C) — "is this case actually proving the business?"

For each selected case the job

1. measures the current assertion strength (``quality.assess``);
2. runs the case once in the chosen environment — only a passing case is
   strengthened (a failing one needs repair first) and its real responses are
   the evidence;
3. asks the model to **add** checks only: business code, key data fields,
   relations between steps and **state changes** (read the state in an added
   read-only setup step, read it again in an appended read-only step, compare
   with an ``expr`` such as ``after_count == before_count + 1``);
4. enforces "add only" mechanically: existing requests, extractions and
   assertions are restored from the original; added steps must be GET / HEAD;
5. checks the claimed source of every new expectation
   (``expectations.verify_sources``) — untraceable literal values become
   **待确认** (pending) and do not count toward strength;
6. re-runs the strengthened case. A new check that fails is dropped from the
   proposal; when it came from the document or a business rule it is reported
   as a *conflict* (a suspected defect, not something to paper over);
7. never saves: the user reviews the diff and saves it as a new version
   (an audited expectation change).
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
from deeptutor.services.apiauto import expectations as exp_mod
from deeptutor.services.apiauto import rules
from deeptutor.services.apiauto.ai import AiUnavailable, BudgetExceeded, TokenMeter, llm_json, mask_for_llm
from deeptutor.services.apiauto.dsl import ASSERT_META_KEYS, DslError, dump_case, parse_case, step_api_keys
from deeptutor.services.apiauto.engine import CaseRunner, load_environment
from deeptutor.services.apiauto.quality import assess
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)

KIND = "strengthen"
MAX_CASES = 10
_READ_METHODS = ("GET", "HEAD")

_SYSTEM = (
    "你是资深接口测试专家，负责增强接口用例的业务断言。只允许新增：断言、只读（GET）前置步骤、追加在末尾的只读校验步骤；"
    "绝对不允许修改或删除已有的请求、变量提取和断言。期望值必须有依据并标注来源，严禁编造字段或业务值。只输出 JSON 对象。"
)


def _strip(a: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in a.items() if k not in ASSERT_META_KEYS}


def _req_core(step: dict[str, Any]) -> str:
    req = step.get("request") or {}
    return json.dumps({k: req.get(k) for k in ("path_params", "params", "json", "form", "body", "graphql", "headers")
                       if req.get(k) not in (None, {}, "")}, sort_keys=True, ensure_ascii=False, default=str)


def _step_sig(step: dict[str, Any]) -> str:
    return f"{step.get('api')}|{_req_core(step)}"


def _unique_names(steps: list[dict[str, Any]], taken: set[str]) -> None:
    for s in steps:
        base = str(s.get("name") or s.get("api") or "step")
        name, n = base, 2
        while name in taken:
            name, n = f"{base} ({n})", n + 1
        s["name"] = name
        taken.add(name)


def merge_additions(original: dict[str, Any], proposed: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Original case + only the *additions* of the proposal.

    Returns (merged case, info) where info has ``new_asserts`` (ids of added
    assertion dicts), ``added_setup`` / ``added_steps`` (names) and ``rejected``
    (notes about dropped changes)."""
    merged = copy.deepcopy(original)
    info: dict[str, Any] = {"new_asserts": set(), "added_setup": [], "added_steps": [], "rejected": []}
    taken = {str(s.get("name")) for ph in ("setup", "steps", "teardown") for s in merged.get(ph) or []}
    # variables: new names only
    for k, v in (proposed.get("variables") or {}).items():
        merged.setdefault("variables", {}).setdefault(k, v)
    # setup: original first, then added read-only steps
    orig_setup = {_step_sig(s) for s in original.get("setup") or []}
    added_setup = []
    for s in proposed.get("setup") or []:
        if _step_sig(s) in orig_setup:
            continue
        if str((s.get("request") or {}).get("method") or "GET").upper() not in _READ_METHODS:
            info["rejected"].append(f"忽略新增的写操作前置步骤 {s.get('api')}")
            continue
        added_setup.append(copy.deepcopy(s))
    _unique_names(added_setup, taken)
    merged["setup"] = list(merged.get("setup") or []) + added_setup
    info["added_setup"] = [s["name"] for s in added_setup]
    # main steps: requests / extraction / checks of the original are kept as they are
    orig_steps = merged.get("steps") or []
    prop_steps = proposed.get("steps") or []
    for i, step in enumerate(orig_steps):
        if i >= len(prop_steps):
            break
        p = prop_steps[i]
        if str(p.get("api") or "") != str(step.get("api") or ""):
            info["rejected"].append(f"第 {i + 1} 步的接口被改动，已忽略该步的建议")
            continue
        if _req_core(p) != _req_core(step):
            info["rejected"].append(f"第 {i + 1} 步的请求被改动，已还原（只允许新增断言）")
        for var, spec in (p.get("extract") or {}).items():
            if var not in (step.get("extract") or {}):
                step.setdefault("extract", {})[var] = spec
        have = [_strip(a) for a in step.get("assert") or [] if isinstance(a, dict)]
        for a in p.get("assert") or []:
            if not isinstance(a, dict) or _strip(a) in have:
                continue
            a = copy.deepcopy(a)
            step.setdefault("assert", []).append(a)
            have.append(_strip(a))
            info["new_asserts"].add(id(a))
    appended = []
    for p in prop_steps[len(orig_steps):]:
        if str((p.get("request") or {}).get("method") or "GET").upper() not in _READ_METHODS:
            info["rejected"].append(f"忽略追加的写操作步骤 {p.get('api')}")
            continue
        p = copy.deepcopy(p)
        if not p.get("assert"):
            continue
        appended.append(p)
    _unique_names(appended, taken)
    for p in appended:
        for a in p.get("assert") or []:
            if isinstance(a, dict):
                info["new_asserts"].add(id(a))
    merged["steps"] = orig_steps + appended
    info["added_steps"] = [s["name"] for s in appended]
    return merged, info


def _clean_step(step: Any, defs_by_key: dict[tuple[str, str], dict[str, Any]], service: str) -> tuple[dict[str, Any] | None, str]:
    """One AI step through the same sanitiser as generated cases → (step | None, reason)."""
    from deeptutor.services.apiauto.generate import sanitize_ai_case

    if not isinstance(step, dict):
        return None, "不是对象"
    probe = copy.deepcopy(step)
    dummy = not [a for a in probe.get("assert") or [] if isinstance(a, dict)]
    if dummy:
        probe["assert"] = [{"status": "2xx"}]
    case, warns = sanitize_ai_case({"name": "probe", "steps": [probe]}, defs_by_key, service=service)
    if case is None:
        return None, "; ".join(warns)[:160]
    out = case["steps"][0]
    if dummy:
        out["assert"] = []
    return out, ""


def additions_to_case(original: dict[str, Any], data: dict[str, Any], defs_by_key: dict[tuple[str, str], dict[str, Any]],
                      service: str) -> tuple[dict[str, Any] | None, list[str]]:
    """The model's answer → a proposed full case (then constrained by :func:`merge_additions`).

    Preferred shape (additions only)::

        {"add_asserts": [{"step": 0, "assert": {...}}], "add_extract": [{"step": 0, "var": "n", "path": "$.x"}],
         "setup_append": [<step>], "steps_append": [<step>], "note": "..."}

    A full ``{"case": {...}}`` is accepted as well."""
    from deeptutor.services.apiauto.generate import sanitize_ai_case

    notes: list[str] = []
    if isinstance(data.get("case"), dict) and (data["case"].get("steps") or not any(
            k in data for k in ("add_asserts", "steps_append", "setup_append"))):
        proposed, warns = sanitize_ai_case(data["case"], defs_by_key, service=service)
        return proposed, ([] if proposed else ["AI 输出无效：" + "; ".join(warns)[:200]])
    proposed = copy.deepcopy(original)
    steps = proposed.get("steps") or []
    names = {str(st.get("name")): i for i, st in enumerate(steps)}

    def index_of(ref: Any) -> int | None:
        if isinstance(ref, bool):
            return None
        if isinstance(ref, int) and 0 <= ref < len(steps):
            return ref
        if isinstance(ref, str):
            if ref.strip().isdigit() and int(ref) < len(steps):
                return int(ref)
            return names.get(ref.strip())
        return None

    for item in data.get("add_asserts") or []:
        if not isinstance(item, dict):
            continue
        i = index_of(item.get("step", item.get("step_name")))
        checks = item.get("assert") if "assert" in item else {k: v for k, v in item.items() if k not in ("step", "step_name")}
        for a in checks if isinstance(checks, list) else [checks]:
            if i is None or not isinstance(a, dict) or not a:
                notes.append(f"忽略无法定位步骤的断言：{json.dumps(item, ensure_ascii=False)[:80]}")
                continue
            steps[i].setdefault("assert", []).append(a)
    for item in data.get("add_extract") or []:
        if not isinstance(item, dict):
            continue
        i = index_of(item.get("step", item.get("step_name")))
        if i is not None and item.get("var") and item.get("path"):
            steps[i].setdefault("extract", {}).setdefault(str(item["var"]), item["path"])
    for key, phase in (("setup_append", "setup"), ("steps_append", "steps")):
        for raw in data.get(key) or []:
            st, why = _clean_step(raw, defs_by_key, service)
            if st is None:
                notes.append(f"忽略无效的新增步骤 {(raw or {}).get('api') if isinstance(raw, dict) else raw}：{why}")
                continue
            proposed.setdefault(phase, []).append(st)
    try:
        from deeptutor.services.apiauto.dsl import validate_case

        proposed = validate_case(proposed)
    except DslError as exc:
        return None, [f"AI 输出无效：{exc.issues[0]}"]
    return proposed, notes


def _failures(res: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """(phase, step name) → {"error": bool, "failed_idx": {assert index}} of a result."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for s in res.get("steps") or []:
        if s.get("status") not in ("failed", "error"):
            continue
        key = (str(s.get("phase")), str(s.get("name")))
        f = out.setdefault(key, {"error": False, "failed_idx": set(), "messages": {}, "step_error": str(s.get("error") or "")[:160]})
        if s.get("status") == "error" or (s.get("error_kind") or "assertion") != "assertion":
            f["error"] = True
        for j, a in enumerate(s.get("assertions") or []):
            if not a.get("passed") and not a.get("implicit"):
                f["failed_idx"].add(j)
                f["messages"][j] = str(a.get("message") or "")[:200]
        if not s.get("assertions") and s.get("error"):
            f["error"] = True
    return out


def prune_failures(case: dict[str, Any], info: dict[str, Any], res: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], str]:
    """Drop added steps / added checks that failed in ``res`` (in place).

    Returns (changed, conflicts, fatal) — ``fatal`` is set when an *original*
    part failed (the case is not stable enough to strengthen)."""
    fails = _failures(res)
    changed, conflicts = False, []
    notes = info.setdefault("dropped", [])
    added_setup, added_steps = set(info["added_setup"]), set(info["added_steps"])
    for (phase, name), f in fails.items():
        if phase == "setup" and name in added_setup:
            case["setup"] = [s for s in case.get("setup") or [] if s.get("name") != name]
            added_setup.discard(name)
            notes.append(f"新增前置步骤「{name}」执行失败已移除：{f['step_error']}")
            changed = True
            continue
        if phase == "teardown":
            continue
        if phase != "step":
            return changed, conflicts, f"{phase} 步骤「{name}」失败"
        step = next((s for s in case.get("steps") or [] if s.get("name") == name), None)
        if step is None:
            continue
        if name in added_steps and (f["error"] or not f["failed_idx"]):
            case["steps"] = [s for s in case["steps"] if s.get("name") != name]
            added_steps.discard(name)
            notes.append(f"新增步骤「{name}」执行失败已移除：{f['step_error']}")
            changed = True
            continue
        asserts = step.get("assert") or []
        drop = set()
        for j in sorted(f["failed_idx"]):
            if j >= len(asserts):
                continue
            a = asserts[j]
            if id(a) not in info["new_asserts"]:
                return changed, conflicts, f"原有断言失败（{name}）：用例当前不稳定，请先处理"
            drop.add(j)
            msg = f["messages"].get(j, "")
            if msg.startswith("assertion error") or "unresolved" in msg:
                # could not be evaluated (e.g. a variable of a removed step) — not evidence against the system
                notes.append(f"新增断言无法求值已移除（{name}）：{msg[:120]}")
            elif id(a) in info.get("verified_ids", set()):
                # only a value actually found in the doc / rule text is evidence against the system
                conflicts.append({"step": name, "check": _strip(a), "source": a.get("source"), "ref": a.get("ref") or "",
                                  "message": msg})
            else:
                cited = f"，AI 引用 {a.get('source')} {a.get('ref') or ''}".rstrip() if a.get("source") in ("doc", "requirement") else ""
                notes.append(f"新增断言与实际响应不符已移除（{name}{cited}，未能核实为缺陷）：{msg[:120]}")
        if f["error"] and not drop:
            if name in added_steps:
                case["steps"] = [s for s in case["steps"] if s.get("name") != name]
                added_steps.discard(name)
                changed = True
                continue
            return changed, conflicts, f"步骤「{name}」执行出错"
        if drop:
            step["assert"] = [a for j, a in enumerate(asserts) if j not in drop]
            changed = True
    info["added_setup"], info["added_steps"] = [n for n in info["added_setup"] if n in added_setup], \
        [n for n in info["added_steps"] if n in added_steps]
    # appended steps left without checks are pointless
    case["steps"] = [s for s in case.get("steps") or [] if s.get("name") not in added_steps or s.get("assert")]
    return changed, conflicts, ""


def _count_new(case: dict[str, Any], info: dict[str, Any]) -> tuple[int, int]:
    added = pending = 0
    for phase in ("steps",):
        for s in case.get(phase) or []:
            for a in s.get("assert") or []:
                if isinstance(a, dict) and id(a) in info["new_asserts"]:
                    added += 1
                    pending += 1 if a.get("pending") else 0
    return added, pending


async def propose(store: Any, root: Path, case_row: dict[str, Any], *, runner: CaseRunner, env: Any, meter: TokenMeter,
                  all_defs: list[dict[str, Any]], services: list[dict[str, Any]]) -> dict[str, Any]:
    from deeptutor.services.apiauto.generate import _DSL_BRIEF, evidence_for_llm

    base = {"case_id": case_row["id"], "case_name": case_row.get("title") or "", "status": "skipped",
            "base_version": case_row.get("version")}
    if case_row.get("kind") != "dsl":
        return {**base, "reason": "仅支持 DSL 用例"}
    try:
        original = parse_case(case_row["content"])
    except DslError as exc:
        return {**base, "reason": f"DSL 无法解析：{exc}"}
    svc = next((s for s in services if s["id"] == case_row.get("service_id")), None) or \
        next((s for s in services if s["name"] == original.get("service")), None)
    env_cfg = envelope_mod.normalize(((svc or {}).get("meta") or {}).get("envelope")) if svc else None
    code_paths = {env_cfg["code_path"]} if env_cfg else set()
    implicit = bool(env_cfg and env_cfg.get("enforce"))
    before = assess(original, code_paths=code_paths, implicit_business=implicit)
    base["before"] = before
    first = await runner.run_case({"content": dump_case(original), "kind": "dsl"})
    if first.get("status") != "passed":
        bad = next((s for s in first.get("steps") or [] if s.get("status") in ("failed", "error")), {}) or {}
        return {**base, "reason": "用例当前执行未通过，请先修复（AI 修复）再增强断言",
                "detail": str(bad.get("error") or "")[:200]}
    defs_by_key = {(d["method"], d["path"]): d for d in all_defs}
    used_keys = step_api_keys(original)
    used = [defs_by_key[k] for k in used_keys if k in defs_by_key]
    sid = (svc or {}).get("id") or (used[0]["service_id"] if used else None)
    readers = [d for d in all_defs if d.get("service_id") == sid and d["method"] in _READ_METHODS
               and (d["method"], d["path"]) not in used_keys][:25]
    defs_text = rules.summarize_defs(used, limit_chars=5000)
    readers_text = rules.summarize_defs(readers, limit_chars=3500) if readers else ""
    # real responses of the read-only interfaces the model may add — field paths must not be guessed
    samples: dict[int, Any] = {}
    for did, st_code, body in store.api_response_samples([d["id"] for d in readers]):
        if did not in samples and isinstance(body, (dict, list)) and isinstance(st_code, int) and st_code < 400:
            samples[did] = body
    by_def = {d["id"]: f"{d['method']} {d['path']}" for d in readers}
    samples_text = "\n".join(
        f"{by_def[did]} → {json.dumps(mask_for_llm(body, env.secrets(), limit=200), ensure_ascii=False, default=str)[:900]}"
        for did, body in list(samples.items())[:8])
    rule_list = exp_mod.parse_rules(str(((svc or {}).get("meta") or {}).get("business_rules") or ""))
    rules_text = exp_mod.rules_prompt({svc["name"]: rule_list}) if svc and rule_list else ""
    prompt = (
        f"下面的接口用例已在测试环境执行通过，但断言强度为「{before['level']}」（{'、'.join(before['reasons'])}），"
        "通过并不能证明业务正确。请为它补充业务断言，优先级：\n"
        "1. 业务结果码/状态（若尚未校验）；\n"
        "2. 关键业务数据：回显请求值、数量/金额/状态等字段、列表筛选结果；\n"
        "3. 状态变化：写操作前用只读 GET 前置步骤读取状态并 extract（如 before_count），"
        "在 steps 末尾追加只读 GET 步骤再次读取并 extract（after_count），用 {\"expr\": \"after_count == before_count + 1\"} 断言变化；\n"
        "4. 跨步骤关联：后续步骤的值等于前面 extract 的变量（写成 \"{{var}}\"）。\n"
        "约束：已有步骤的请求、extract、断言保持原样（只能在其 assert 中追加）；新增步骤只能是 GET；"
        "只使用接口清单中的接口与字段；执行证据中的响应可用来确认字段路径。\n"
        "重要：断言表达的是“应该怎样”（规格），不是“现在怎样”。业务规则/文档与执行证据矛盾时，不要迁就实际响应，"
        "仍按规则写断言并标注 source 与 ref——平台复验时会把它报告为疑似缺陷，交给人判断；不要因为矛盾而省略该规则。\n"
        f"{exp_mod.SOURCE_BRIEF}\n\n"
        f"用例（JSON）：\n{json.dumps(original, ensure_ascii=False)[:6000]}\n\n"
        f"执行证据（已脱敏）：\n{json.dumps(evidence_for_llm(first, env.secrets()), ensure_ascii=False)[:6000]}\n\n"
        + (f"{envelope_mod.describe(env_cfg)}\n\n" if env_cfg else "")
        + (f"{rules_text}\n\n" if rules_text else "")
        + f"相关接口：\n{defs_text}\n\n"
        + (f"可用于读取状态的只读接口：\n{readers_text}\n\n" if readers_text else "")
        + (f"这些只读接口最近的真实响应（字段路径以此为准，不要猜测）：\n{samples_text}\n\n" if samples_text else "")
        + f"{_DSL_BRIEF}\n\n"
        "只输出新增部分（step 为 steps 数组下标，从 0 开始；新增步骤的写法同上面的步骤格式，必须写 api）：\n"
        '{"add_asserts": [{"step": 0, "assert": {"jsonpath": "$.x", "equals": 1, "source": "request"}}],\n'
        ' "add_extract": [{"step": 0, "var": "变量名", "path": "$.jsonpath"}],\n'
        ' "setup_append": [只读前置步骤], "steps_append": [追加在末尾的只读校验步骤],\n'
        ' "note": "新增了哪些校验（中文，一两句）"}\n'
        '没有可补充的内容时输出 {"note": "原因"}。'
    )
    service = original.get("service") or ""
    proposed, add_notes, note = None, [], ""
    for attempt in range(2):
        data = await llm_json(prompt, system=_SYSTEM, meter=meter, kind="apiauto_strengthen", max_tokens=4000)
        data = data if isinstance(data, dict) else {}
        note = str(data.get("note") or "")[:300]
        if not any(data.get(k) for k in ("add_asserts", "add_extract", "setup_append", "steps_append", "case")):
            if not set(data) - {"note"}:
                return {**base, "status": "unchanged", "reason": note or "AI 没有给出增强方案", "tokens": meter.used}
            proposed, add_notes = None, [f"输出格式不符（字段：{', '.join(sorted(data))[:80]}）"]
        else:
            proposed, add_notes = additions_to_case(original, data, defs_by_key, service)
        if proposed is not None:
            break
        prompt += f"\n\n上一次输出无法使用：{'; '.join(add_notes)[:200]}。请严格按上面的 JSON 格式只输出新增部分。"
    if proposed is None:
        return {**base, "status": "failed", "reason": "; ".join(add_notes)[:300] or "AI 输出无效", "tokens": meter.used}
    merged, info = merge_additions(original, proposed)
    info["rejected"] = add_notes + info["rejected"]
    src_stats = exp_mod.verify_sources(merged, defs=used + readers, rules=rule_list, code_paths=code_paths,
                                       only_new=info["new_asserts"])
    info["verified_ids"] = src_stats.pop("verified_ids", set())
    added, _pending = _count_new(merged, info)
    if not added:
        return {**base, "status": "unchanged", "reason": note or "没有可新增的断言", "notes": info["rejected"], "tokens": meter.used}
    conflicts: list[dict[str, Any]] = []
    verification: dict[str, Any] = {}
    status = "failed"
    for _attempt in range(5):  # each pass removes what failed; cascades (setup → expr → step) need a few
        res = await runner.run_case({"content": dump_case(merged), "kind": "dsl"})
        verification = {"status": res.get("status")}
        if res.get("status") == "passed":
            status = "verified"
            break
        changed, new_conf, fatal = prune_failures(merged, info, res)
        conflicts.extend(new_conf)
        if fatal:
            verification["error"] = fatal
            break
        if not changed:
            bad = next((s for s in res.get("steps") or [] if s.get("status") in ("failed", "error")), {}) or {}
            verification["error"] = str(bad.get("error") or "复验失败")[:300]
            break
        if not _count_new(merged, info)[0]:
            break
    added, pending = _count_new(merged, info)
    after = assess(merged, code_paths=code_paths, implicit_business=implicit)
    out = {**base, "status": status if added else "unchanged", "note": note, "before": before, "after": after,
           "added": added, "pending": pending, "conflicts": conflicts[:10], "verification": verification,
           "notes": (info["rejected"] + src_stats["notes"] + info.get("dropped", []))[:14], "tokens": meter.used}
    if not added:
        out["reason"] = "新增的断言都与实际响应不符，已全部丢弃" if conflicts or verification else "没有可新增的断言"
        return out
    if status == "verified":
        new_yaml = dump_case(merged)
        out["content"] = new_yaml
        out["diff"] = "".join(difflib.unified_diff(dump_case(original).splitlines(True), new_yaml.splitlines(True),
                                                   f"v{case_row.get('version')}", "strengthen"))
    return out


# ---------------------------------------------------------------------------
# Job
# ---------------------------------------------------------------------------

_TASKS: dict[str, asyncio.Task] = {}


def start_strengthen(store: Any, root: Path, case_ids: list[int], *, env_id: int, actor: str, transport: Any = None) -> str:
    ids = [int(i) for i in dict.fromkeys(case_ids)]
    if not ids:
        raise ValueError("请选择用例")
    job_id = f"s{time.strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:6]}"
    config = {"case_ids": ids[:MAX_CASES], "env_id": env_id}
    store.api_create_gen_job(job_id, app_id=None, source_kind=KIND, config=config, created_by=actor)
    stats: dict[str, Any] = {"phase": KIND, "total": min(len(ids), MAX_CASES), "done": 0, "verified": 0, "unchanged": 0,
                             "skipped": 0, "failed": 0, "skipped_over_limit": max(0, len(ids) - MAX_CASES), "proposals": []}
    log: list[dict[str, Any]] = []

    def emit(msg: str, level: str = "info") -> None:
        log.append({"t": time.time(), "level": level, "msg": msg})
        store.api_update_gen_job(job_id, stats=stats, log=log[-200:])

    async def runner_task() -> None:
        settings = load_api_settings()
        meter = TokenMeter(store, min(80_000, int(settings["ai_job_budget_tokens"])), int(settings["ai_daily_budget_tokens"]))
        store.api_update_gen_job(job_id, status="running")
        try:
            env = load_environment(store, root, env_id)
            all_defs = store.api_list_defs()
            services = store.api_list_services()
            async with CaseRunner(store, root, env, run_id=f"strengthen{uuid.uuid4().hex[:6]}", actor=actor,
                                  transport=transport) as runner:
                for cid in config["case_ids"]:
                    row = store.api_get_case(cid)
                    if row is None:
                        continue
                    emit(f"增强「{row.get('title')}」…")
                    try:
                        p = await propose(store, root, row, runner=runner, env=env, meter=meter, all_defs=all_defs,
                                          services=services)
                    except (BudgetExceeded, AiUnavailable) as exc:
                        emit(f"AI 不可用或预算不足，停止：{exc}", "warn")
                        break
                    stats["proposals"].append(p)
                    stats["done"] += 1
                    stats[p["status"]] = stats.get(p["status"], 0) + 1
                    if p["status"] == "verified":
                        emit(f"  ✓ {p['before']['level']} → {p['after']['level']}，新增 {p['added']} 条断言"
                             + (f"（{p['pending']} 条待确认）" if p.get("pending") else "")
                             + (f"；{len(p['conflicts'])} 条与文档/规则冲突（疑似缺陷）" if p.get("conflicts") else ""))
                    else:
                        emit(f"  — {p.get('reason') or (p.get('verification') or {}).get('error') or p['status']}",
                             "warn" if p["status"] == "failed" else "info")
                    store.api_update_gen_job(job_id, tokens_used=meter.used)
            store.api_update_gen_job(job_id, status="done", stats=stats, log=log, tokens_used=meter.used, finished_at=time.time())
            store.api_audit(actor or "system", "case.ai_strengthen", ",".join(str(i) for i in config["case_ids"]),
                            {"job_id": job_id, "verified": stats["verified"], "tokens": meter.used})
        except Exception as exc:  # noqa: BLE001
            logger.exception("strengthen job %s failed", job_id)
            log.append({"t": time.time(), "level": "error", "msg": str(exc)})
            store.api_update_gen_job(job_id, status="error", error=str(exc)[:500], stats=stats, log=log,
                                     tokens_used=meter.used, finished_at=time.time())

    from deeptutor.services.apiauto.generate import _JOB_LOCK

    async def locked() -> None:
        async with _JOB_LOCK:
            await runner_task()

    _TASKS[job_id] = asyncio.create_task(locked(), name=f"apiauto-strengthen-{job_id}")
    for jid in [j for j, t in _TASKS.items() if t.done()][:-20]:
        _TASKS.pop(jid, None)
    return job_id


async def wait_strengthen(job_id: str, timeout: float = 600) -> None:
    task = _TASKS.get(job_id)
    if task is not None:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout)


__all__ = ["merge_additions", "propose", "prune_failures", "start_strengthen", "wait_strengthen"]
