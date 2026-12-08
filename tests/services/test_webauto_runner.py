"""Unit tests for the validation runner's structured report layer."""

from __future__ import annotations

import json

from deeptutor.services.webauto.runner import (
    _parse_playwright_json,
    _python_report,
    _render_playwright_log,
)


PLAYWRIGHT_JSON = {
    "config": {},
    "suites": [
        {
            "title": "gen-1.spec.ts",
            "suites": [
                {
                    "title": "结算信息页必填项错误校验",
                    "specs": [
                        {
                            "title": "空表单提交停留在当前页",
                            "ok": False,
                            "tests": [
                                {
                                    "results": [
                                        {
                                            "status": "failed",
                                            "duration": 1234,
                                            "error": {
                                                "message": "expect(page).toHaveURL failed\n\nExpected: ..."
                                            },
                                        }
                                    ]
                                }
                            ],
                        },
                        {
                            "title": "填写必填项后继续",
                            "ok": True,
                            "tests": [{"results": [{"status": "passed", "duration": 88}]}],
                        },
                    ],
                }
            ],
        }
    ],
    "stats": {
        "total": 2,
        "expected": 1,
        "unexpected": 1,
        "skipped": 0,
        "duration": 1322,
    },
}


class TestPlaywrightJsonReport:
    def test_parses_nested_suites_with_title_paths(self):
        report = _parse_playwright_json(json.dumps(PLAYWRIGHT_JSON))
        assert len(report["tests"]) == 2
        failed, passed = report["tests"]
        assert failed["status"] == "failed"
        assert "结算信息页必填项错误校验" in failed["title"]
        assert "空表单提交停留在当前页" in failed["title"]
        assert "expect(page).toHaveURL failed" in failed["error"]
        assert passed["status"] == "passed"
        assert report["stats"] == {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "skipped": 0,
            "duration_ms": 1322,
        }

    def test_non_json_output_yields_empty(self):
        report = _parse_playwright_json("Error: browser not installed")
        assert report["tests"] == []

    def test_log_rendering(self):
        report = _parse_playwright_json(json.dumps(PLAYWRIGHT_JSON))
        log = _render_playwright_log(report)
        assert "✗" in log and "✓" in log
        assert "1 passed, 1 failed" in log


class TestPythonReport:
    def test_passed(self):
        report = _python_report("smoke", 0, "PASS\n")
        assert report["stats"]["passed"] == 1
        assert report["tests"][0]["status"] == "passed"
        assert report["tests"][0]["error"] == ""

    def test_failed_extracts_error_line(self):
        report = _python_report("smoke", 1, "Traceback...\nAssertionError: title mismatch\n")
        assert report["stats"]["failed"] == 1
        assert "AssertionError" in report["tests"][0]["error"]

    def test_timeout(self):
        report = _python_report("smoke", None, "")
        assert report["tests"][0]["status"] == "timedOut"
