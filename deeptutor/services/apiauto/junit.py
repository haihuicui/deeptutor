"""JUnit XML for executions (web scripts + API cases) — consumed by CI
systems (Jenkins / GitLab / GitHub Actions test reporters)."""

from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET


def run_to_junit(store: Any, run: dict[str, Any]) -> str:
    items = run.get("items") or []
    suite = ET.Element("testsuite", {
        "name": str(run.get("title") or run.get("id")),
        "tests": str(len(items)),
        "failures": str(sum(1 for i in items if i.get("status") == "failed")),
        "errors": str(sum(1 for i in items if i.get("status") == "error")),
        "skipped": str(sum(1 for i in items if i.get("status") in ("cancelled", "queued", "skipped"))),
        "time": f"{sum(float(i.get('duration_s') or 0) for i in items):.3f}",
        "timestamp": str(run.get("started_at") or ""),
        "id": str(run.get("id")),
    })
    props = ET.SubElement(suite, "properties")
    for key in ("id", "status", "trigger", "env_id", "suite_id"):
        ET.SubElement(props, "property", {"name": key, "value": str(run.get(key) if run.get(key) is not None else "")})
    for item in items:
        kind = item.get("case_type") or "web_script"
        case = ET.SubElement(suite, "testcase", {
            "classname": "api" if kind == "api_case" else "web",
            "name": f"{item.get('script_title') or item.get('script_id')} (#{item.get('script_id')})",
            "time": f"{float(item.get('duration_s') or 0):.3f}",
        })
        status = item.get("status")
        message = (item.get("error") or "").splitlines()[0][:300] if item.get("error") else status or ""
        if status == "failed":
            el = ET.SubElement(case, "failure", {"message": message, "type": "assertion"})
            el.text = item.get("log_tail") or item.get("error") or ""
        elif status == "error":
            el = ET.SubElement(case, "error", {"message": message, "type": (item.get("report") or {}).get("error_kind") or "error"})
            el.text = item.get("log_tail") or item.get("error") or ""
        elif status in ("cancelled", "queued", "skipped"):
            ET.SubElement(case, "skipped", {"message": status or ""})
        if item.get("flaky"):
            ET.SubElement(case, "system-out").text = "flaky: passed after retry"
    root = ET.Element("testsuites", {"name": "deeptutor-automation"})
    root.append(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


__all__ = ["run_to_junit"]
