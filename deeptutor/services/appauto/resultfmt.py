"""统一结果格式 zhice.result/v1，以及它和 JUnit XML 的互转。

每种测试类型（能力包）执行完都产出同一种结果文件，平台只认这一种：

    {"schema": "zhice.result/v1", "kind": "web-ui",
     "tool": {"name": "playwright", "version": "1.65.0"},
     "started_at": "2026-11-13T02:00:00Z", "duration_ms": 41234,
     "results": [{"key": "TC-001", "title": "TC-001 正确账号登录", "file": "tests/login.spec.ts", "suite": "登录",
                  "status": "passed|failed|flaky|skipped", "duration_ms": 1830, "retries": 0,
                  "error": {"message": "…", "location": "tests/login.spec.ts:12"},
                  "evidence": [{"kind": "screenshot|trace|video|log|response", "name": "…", "path": "相对路径"}],
                  "ext": {…各类型自己的字段，如接口测试的请求与响应、性能测试的分位数…}}]}

totals 由平台根据 results 计算，文件里给不给都可以。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

SCHEMA = "zhice.result/v1"
STATUSES = ("passed", "failed", "flaky", "skipped")
_CASE_RE = re.compile(r"\b([A-Z]{2,6}-\d{1,6})\b")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MAX_RESULTS = 20000


def clean(text, limit: int = 4000) -> str:
    return _CTRL.sub("", _ANSI.sub("", str(text or "")))[:limit]


def case_key(title: str, file: str = "") -> str:
    m = _CASE_RE.search(title or "")
    return m.group(1) if m else clean(f"{file} › {title}" if file else title, 300)


def normalize(doc: dict) -> dict:
    """校验并补全一份结果。不合格时抛 ValueError（消息可以直接给用户看）。"""
    if not isinstance(doc, dict):
        raise ValueError("结果必须是 JSON 对象")
    if doc.get("schema") not in (SCHEMA, None, ""):
        raise ValueError(f"不支持的结果格式：{doc.get('schema')}（当前支持 {SCHEMA}）")
    items = doc.get("results")
    if not isinstance(items, list):
        raise ValueError("结果里缺少 results 数组")
    if len(items) > MAX_RESULTS:
        raise ValueError(f"单次执行最多 {MAX_RESULTS} 条结果")
    out, seen = [], {}
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise ValueError(f"results[{i}] 不是对象")
        status = str(it.get("status") or "").lower()
        status = {"pass": "passed", "ok": "passed", "expected": "passed", "fail": "failed", "error": "failed", "unexpected": "failed",
                  "timedout": "failed", "skip": "skipped", "pending": "skipped"}.get(status, status)
        if status not in STATUSES:
            raise ValueError(f"results[{i}].status 取值不对：{it.get('status')}（应为 {' / '.join(STATUSES)}）")
        title, file = clean(it.get("title"), 500), clean(it.get("file"), 400)
        key = clean(it.get("key"), 300) or case_key(title, file)
        if not key:
            raise ValueError(f"results[{i}] 既没有 key 也没有 title")
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:                       # 同一编号出现多次（参数化用例）：加序号区分
            key = f"{key}#{seen[key]}"
        err = it.get("error") or {}
        if isinstance(err, str):
            err = {"message": err}
        evidence = []
        for ev in (it.get("evidence") or [])[:20]:
            if isinstance(ev, dict) and (ev.get("path") or ev.get("key")):
                evidence.append({"kind": clean(ev.get("kind") or "file", 20), "name": clean(ev.get("name") or (ev.get("path") or "").split("/")[-1], 200),
                                 **({"path": clean(ev["path"], 500)} if ev.get("path") else {}), **({"key": ev["key"], "size": int(ev.get("size") or 0)} if ev.get("key") else {})})
        out.append({"key": key, "title": title or key, "file": file, "suite": clean(it.get("suite"), 300), "status": status,
                    "duration_ms": max(0, int(it.get("duration_ms") or 0)), "retries": max(0, int(it.get("retries") or 0)),
                    "error": {"message": clean(err.get("message"), 6000), "location": clean(err.get("location"), 400)} if status in ("failed", "flaky") else {"message": "", "location": ""},
                    "evidence": evidence, "ext": it.get("ext") if isinstance(it.get("ext"), dict) else {}})
    tool = doc.get("tool") if isinstance(doc.get("tool"), dict) else {}
    return {"schema": SCHEMA, "kind": clean(doc.get("kind") or "web-ui", 20), "tool": {"name": clean(tool.get("name"), 60), "version": clean(tool.get("version"), 40)},
            "started_at": clean(doc.get("started_at"), 40), "duration_ms": max(0, int(doc.get("duration_ms") or sum(r["duration_ms"] for r in out))),
            "results": out, "totals": totals(out)}


def totals(results: list) -> dict:
    t = {"total": len(results), "passed": 0, "failed": 0, "flaky": 0, "skipped": 0}
    for r in results:
        t[r["status"]] += 1
    ran = t["total"] - t["skipped"]
    t["pass_rate"] = round(100.0 * (t["passed"] + t["flaky"]) / ran, 1) if ran else 0.0
    return t


def from_junit(xml_text: str, kind: str = "other") -> dict:
    """JUnit XML → 统一格式。给只能产出 JUnit 的工具和 CI 用。"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"JUnit XML 解析失败：{exc}")
    results = []
    for suite in ([root] if root.tag == "testsuite" else root.iter("testsuite")):
        for tc in suite.findall("testcase"):
            name, cls = tc.get("name") or "", tc.get("classname") or ""
            failure = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
            skipped = tc.find("skipped") is not None
            flaky = tc.find("flakyFailure") is not None or tc.find("rerunFailure") is not None
            status = "skipped" if skipped else "failed" if failure is not None else "flaky" if flaky else "passed"
            message = ""
            if failure is not None:
                message = ((failure.get("message") or "") + "\n" + (failure.text or "")).strip()
            try:
                dur = int(float(tc.get("time") or 0) * 1000)
            except ValueError:
                dur = 0
            results.append({"title": name, "file": tc.get("file") or cls, "suite": suite.get("name") or "", "status": status,
                            "duration_ms": dur, "error": {"message": message}})
    return normalize({"kind": kind, "tool": {"name": "junit"}, "results": results})


def to_junit(run_name: str, results: list, duration_ms: int = 0) -> str:
    """统一格式 → JUnit XML（flaky 记为通过并带 flakyFailure，多数 CI 能识别）。"""
    t = totals(results)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuites name={quoteattr(run_name)} tests="{t["total"]}" failures="{t["failed"]}" skipped="{t["skipped"]}" time="{duration_ms / 1000:.3f}">']
    suites: dict[str, list] = {}
    for r in results:
        suites.setdefault(r.get("file") or r.get("suite") or "tests", []).append(r)
    for name, items in suites.items():
        st = totals(items)
        lines.append(f'  <testsuite name={quoteattr(name)} tests="{st["total"]}" failures="{st["failed"]}" skipped="{st["skipped"]}" '
                     f'time="{sum(i["duration_ms"] for i in items) / 1000:.3f}">')
        for r in items:
            head = f'    <testcase name={quoteattr(r["title"])} classname={quoteattr(r.get("suite") or name)} time="{r["duration_ms"] / 1000:.3f}"'
            msg = (r.get("error") or {}).get("message", "") if isinstance(r.get("error"), dict) else str(r.get("error") or "")
            if r["status"] == "passed":
                lines.append(head + "/>")
            elif r["status"] == "skipped":
                lines.append(head + "><skipped/></testcase>")
            elif r["status"] == "flaky":
                lines.append(head + f'><flakyFailure message={quoteattr(msg[:200])}>{escape(msg)}</flakyFailure></testcase>')
            else:
                lines.append(head + f'><failure message={quoteattr(msg.splitlines()[0][:200] if msg else "failed")}>{escape(msg)}</failure></testcase>')
        lines.append("  </testsuite>")
    lines.append("</testsuites>")
    return "\n".join(lines) + "\n"
