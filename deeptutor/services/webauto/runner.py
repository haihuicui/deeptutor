"""Validation runner — executes generated Playwright scripts headlessly and
records the verdict.

Two toolchains, one per script language:

* **TypeScript** — a dedicated runner workspace (``<user_root>/webauto/runner``)
  with a pinned ``@playwright/test`` (same major line as the platform's own
  web e2e). Lazily initialized by :meth:`ValidationRunner.setup_environment`:
  ``npm install`` + ``npx playwright install chromium``.
* **Python** — a plain sync-Playwright script run with the app interpreter
  (no pytest dependency); requires the ``playwright`` package (the same one
  the exploration backend uses) plus its Chromium.

Security posture: scripts are LLM-generated, i.e. untrusted code. Execution
is always user-triggered, runs in an isolated workspace, headless, with a
hard timeout, and no shell interpolation anywhere (argv arrays only).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any

from deeptutor.services.path_service import get_path_service

logger = logging.getLogger(__name__)

VALIDATE_TIMEOUT_S = 120
_SETUP_STEP_TIMEOUT_S = 900
_LOG_TAIL_MAX = 20_000

# Pinned to the platform's own e2e toolchain (web/package.json) so generated
# scripts are written against the same API surface they are validated with.
PLAYWRIGHT_TEST_VERSION = "^1.53.2"

_RUNNER_PACKAGE_JSON = {
    "name": "deeptutor-webauto-runner",
    "private": True,
    "version": "0.1.0",
    "description": "Validation harness for generated Playwright scripts (managed by DeepTutor; do not edit).",
    "devDependencies": {"@playwright/test": PLAYWRIGHT_TEST_VERSION},
}

_RUNNER_CONFIG_TS = """// Managed by DeepTutor web automation — do not edit.
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [['line']],
  use: {
    headless: true,
    ignoreHTTPSErrors: true,
    actionTimeout: 15_000,
    navigationTimeout: 45_000,
  },
});
"""


def _ms_playwright_cache() -> Path | None:
    """Default browser cache shared by Playwright's JS and Python drivers."""
    home = Path.home()
    candidates = [
        home / "AppData" / "Local" / "ms-playwright",  # Windows
        home / ".cache" / "ms-playwright",  # Linux
        home / "Library" / "Caches" / "ms-playwright",  # macOS
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _chromium_installed() -> bool:
    cache = _ms_playwright_cache()
    if cache is None:
        return False
    return any(path.is_dir() and path.name.startswith("chromium") for path in cache.iterdir())


def _which(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


class ValidationRunner:
    """Owns the runner workspace, environment setup, and script execution."""

    def __init__(self, root: Path | None = None) -> None:
        base = root or (get_path_service().get_user_root() / "webauto")
        self.root = Path(base)
        self.runner_dir = self.root / "runner"
        self.workspaces_dir = self.root / "workspaces"

    # ------------------------------------------------------------------
    # Environment
    # ------------------------------------------------------------------
    def environment_status(self) -> dict[str, Any]:
        """Probe what validation can run right now (fast, no side effects)."""
        node = _which("node")
        npm = _which("npm", "npm.cmd")
        npx = _which("npx", "npx.cmd")
        try:
            import playwright  # noqa: F401

            python_playwright = True
        except Exception:
            python_playwright = False
        runner_initialized = (self.runner_dir / "node_modules" / "@playwright" / "test").exists()
        chromium = _chromium_installed()
        return {
            "node": {"available": node is not None, "path": node or ""},
            "npm": {"available": npm is not None and npx is not None},
            "python_playwright": python_playwright,
            "runner_initialized": runner_initialized,
            "chromium_installed": chromium,
            "typescript_ready": bool(npm and npx and runner_initialized and chromium),
            "python_ready": bool(python_playwright and chromium),
        }

    async def setup_environment(
        self,
        progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Initialize the validation toolchains (long; run as a task).

        ``progress`` receives human-readable step lines. Steps are
        independent: a failing one is reported but does not abort the rest
        (the user may only care about one toolchain).
        """

        async def report(line: str) -> None:
            logger.info("[webauto setup] %s", line)
            if progress is not None:
                await progress(line)

        results: dict[str, Any] = {"steps": [], "ok": True}

        async def step(name: str, argv: list[str], *, cwd: Path | None = None) -> None:
            await report(f"$ {' '.join(argv)}")
            code, output = await _run_process(argv, cwd=cwd, timeout=_SETUP_STEP_TIMEOUT_S)
            ok = code == 0
            results["steps"].append({"name": name, "ok": ok, "log_tail": output[-_LOG_TAIL_MAX:]})
            results["ok"] = results["ok"] and ok
            await report(("✓ " if ok else "✗ ") + name + ("" if ok else f" (exit {code})"))

        self._write_runner_files()
        await report(f"Runner workspace ready: {self.runner_dir}")

        npm = _which("npm", "npm.cmd")
        npx = _which("npx", "npx.cmd")
        if npm and npx:
            await step(
                "npm install (@playwright/test)",
                [npm, "install", "--no-audit", "--no-fund"],
                cwd=self.runner_dir,
            )
            await step(
                "npx playwright install chromium",
                [npx, "playwright", "install", "chromium"],
                cwd=self.runner_dir,
            )
        else:
            results["steps"].append(
                {"name": "node/npm", "ok": False, "log_tail": "node/npm not found on PATH"}
            )
            results["ok"] = False
            await report("node/npm not found on PATH — TypeScript validation unavailable.")

        try:
            import playwright  # noqa: F401

            await step(
                "python -m playwright install chromium",
                [sys.executable, "-m", "playwright", "install", "chromium"],
            )
        except Exception:
            await report(
                "Python playwright package not installed — Python validation unavailable "
                "(pip install playwright)."
            )

        results["environment"] = self.environment_status()
        return results

    def _write_runner_files(self) -> None:
        tests_dir = self.runner_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        (self.runner_dir / "package.json").write_text(
            json.dumps(_RUNNER_PACKAGE_JSON, indent=2), encoding="utf-8"
        )
        (self.runner_dir / "playwright.config.ts").write_text(_RUNNER_CONFIG_TS, encoding="utf-8")

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    async def validate(self, script: dict[str, Any]) -> dict[str, Any]:
        """Run one script headlessly; return ``{status, duration_s, log_tail, report}``.

        ``report`` is the structured, UI-renderable breakdown:
        ``{tests: [{title, status, duration_ms, error}], stats: {...}}`` —
        for TypeScript from Playwright's JSON reporter, for Python a
        single-entry report synthesized from the exit code + traceback.

        Never raises for script failures — every outcome is a verdict dict.
        Infrastructure problems raise :class:`ValidationSetupError` so the
        router can answer 409 with setup guidance.
        """
        language = str(script.get("language") or "typescript")
        script_id = int(script.get("id") or 0)
        started = time.monotonic()
        if language == "typescript":
            code, output, report = await self._validate_typescript(script)
        else:
            code, output, report = await self._validate_python(script)
        duration = time.monotonic() - started
        output = _strip_ansi(output)
        status = _classify(code, output)
        return {
            "status": status,
            "duration_s": round(duration, 2),
            "log_tail": output[-_LOG_TAIL_MAX:],
            "report": report,
        }

    async def _validate_typescript(
        self, script: dict[str, Any]
    ) -> tuple[int | None, str, dict[str, Any]]:
        status = self.environment_status()
        if not status["typescript_ready"]:
            raise ValidationSetupError(
                "TypeScript validation environment is not ready "
                "(needs node/npm, the runner workspace, and Chromium). "
                "Run POST /api/webauto/environment/setup first."
            )
        npx = _which("npx", "npx.cmd")
        assert npx is not None
        tests_dir = self.runner_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        spec_path = tests_dir / f"gen-{int(script.get('id') or 0)}.spec.ts"
        spec_path.write_text(str(script.get("content") or ""), encoding="utf-8")
        # JSON reporter: machine-readable verdict per test; the human log is
        # rendered from it (raw JSON is not a readable log).
        code, output = await _run_process(
            [
                npx,
                "playwright",
                "test",
                spec_path.name,
                "--config",
                "playwright.config.ts",
                "--reporter=json",
            ],
            cwd=self.runner_dir,
            timeout=VALIDATE_TIMEOUT_S,
        )
        report = _parse_playwright_json(output)
        log = _render_playwright_log(report) if report.get("tests") else output[-_LOG_TAIL_MAX:]
        return code, log, report

    async def _validate_python(
        self, script: dict[str, Any]
    ) -> tuple[int | None, str, dict[str, Any]]:
        status = self.environment_status()
        if not status["python_playwright"]:
            raise ValidationSetupError(
                "Python playwright package not installed "
                "(pip install playwright && python -m playwright install chromium)."
            )
        workspace = self.workspaces_dir / f"script-{int(script.get('id') or 0)}"
        workspace.mkdir(parents=True, exist_ok=True)
        script_path = workspace / "script.py"
        script_path.write_text(str(script.get("content") or ""), encoding="utf-8")
        code, output = await _run_process(
            [sys.executable, str(script_path)],
            cwd=workspace,
            timeout=VALIDATE_TIMEOUT_S,
        )
        report = _python_report(str(script.get("title") or "script"), code, output)
        return code, output, report


class ValidationSetupError(RuntimeError):
    """The validation toolchain is not initialized (→ HTTP 409)."""


def _classify(code: int | None, output: str) -> str:
    """exit 0 → passed; timeout → timeout; infra-shaped failure → error; else failed."""
    if code is None:
        return "timeout"
    if code == 0:
        return "passed"
    infra_markers = (
        "ModuleNotFoundError",
        "Cannot find module",
        "Executable doesn't exist",
        "playwright install",
        "not recognized",
        "command not found",
    )
    if any(marker in output for marker in infra_markers):
        return "error"
    return "failed"


_ANSI_RE = re.compile(r"\[[0-9;]*m")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


# ---------------------------------------------------------------------------
# Structured reports
# ---------------------------------------------------------------------------


def _parse_playwright_json(output: str) -> dict[str, Any]:
    """Parse Playwright's JSON reporter output into a compact report.

    Returns ``{"tests": [{title, status, duration_ms, error}], "stats": {...}}``;
    empty tests when the output is not the reporter's JSON (e.g. an early
    infra failure printed plain text).
    """
    output = _strip_ansi(output)
    start = output.find("{")
    if start == -1:
        return {"tests": [], "stats": {}}
    try:
        data = json.loads(output[start:])
    except json.JSONDecodeError:
        return {"tests": [], "stats": {}}
    tests: list[dict[str, Any]] = []
    for suite in _walk_suites(data.get("suites") or []):
        for spec in suite:
            title = " › ".join(t for t in spec.get("_title_path", []) if t) or str(
                spec.get("title") or "test"
            )
            results = spec.get("_results") or []
            # A spec is "flaky" when a retry passed; we run workers=1 with no
            # retries, so the last result is the verdict.
            last = results[-1] if results else {}
            error = ""
            err = last.get("error") or {}
            if isinstance(err, dict):
                # Keep the first few lines: the assertion diff head is where
                # the diagnosis lives; the full stack stays in the log.
                error = "\n".join(_strip_ansi(str(err.get("message") or "")).splitlines()[:8])[:2000]
            tests.append(
                {
                    "title": title,
                    "status": str(last.get("status") or spec.get("outcome") or "unknown"),
                    "duration_ms": int(last.get("duration") or 0),
                    "error": error,
                }
            )
    stats_raw = data.get("stats") or {}
    stats = {
        "total": int(stats_raw.get("total") or len(tests)),
        "passed": int(stats_raw.get("expected") or 0),
        "failed": int(stats_raw.get("unexpected") or 0),
        "skipped": int(stats_raw.get("skipped") or 0),
        "duration_ms": int(stats_raw.get("duration") or 0),
    }
    return {"tests": tests, "stats": stats}


def _walk_suites(suites: list[Any]) -> list[list[dict[str, Any]]]:
    """Flatten Playwright's nested suite tree into spec lists, carrying the
    suite path so titles read as 'describe › test'."""
    out: list[list[dict[str, Any]]] = []

    def walk(suite: Any, trail: list[str]) -> None:
        if not isinstance(suite, dict):
            return
        name = str(suite.get("title") or "")
        path = [*trail, name] if name else trail
        specs = []
        for spec in suite.get("specs") or []:
            if isinstance(spec, dict):
                spec = dict(spec)
                spec["_title_path"] = [*path, str(spec.get("title") or "")]
                spec["_results"] = [
                    r for t in (spec.get("tests") or []) for r in (t.get("results") or [])
                ]
                specs.append(spec)
        if specs:
            out.append(specs)
        for child in suite.get("suites") or []:
            walk(child, path)

    for top in suites:
        walk(top, [])
    return out


def _render_playwright_log(report: dict[str, Any]) -> str:
    """Human-readable log rendered from the structured report."""
    lines: list[str] = []
    for test in report.get("tests") or []:
        mark = {"passed": "✓", "failed": "✗", "timedOut": "✗", "skipped": "-"}.get(
            test.get("status"), "?"
        )
        lines.append(f"{mark} {test['title']} ({test['duration_ms']}ms)")
        if test.get("error"):
            lines.append(f"    {test['error']}")
    stats = report.get("stats") or {}
    if stats:
        lines.append(
            f"\n{stats.get('passed', 0)} passed, {stats.get('failed', 0)} failed"
            f" ({stats.get('duration_ms', 0)}ms)"
        )
    return "\n".join(lines)


def _python_report(title: str, code: int | None, output: str) -> dict[str, Any]:
    """Synthesize a single-test report for a plain Python script run."""
    output = _strip_ansi(output)
    status = _classify(code, output)
    error = ""
    if status != "passed":
        # Last traceback line is the compact diagnosis (e.g. the AssertionError).
        for line in reversed(output.splitlines()):
            line = line.strip()
            if line and ("Error" in line or "assert" in line.lower() or "Timeout" in line):
                error = line[:500]
                break
    return {
        "tests": [
            {
                "title": title,
                "status": {"passed": "passed", "timeout": "timedOut"}.get(status, "failed"),
                "duration_ms": 0,
                "error": error,
            }
        ],
        "stats": {
            "total": 1,
            "passed": 1 if status == "passed" else 0,
            "failed": 0 if status == "passed" else 1,
            "skipped": 0,
            "duration_ms": 0,
        },
    }


async def _run_process(
    argv: list[str],
    *,
    cwd: Path | None = None,
    timeout: float,
) -> tuple[int | None, str]:
    """Run argv (no shell) with a hard timeout; return (exit code, combined output)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError as exc:
        return 127, f"executable not found: {exc}"
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None, f"process timed out after {timeout:.0f}s and was killed"
    return proc.returncode, stdout.decode("utf-8", errors="replace")


__all__ = ["ValidationRunner", "ValidationSetupError", "VALIDATE_TIMEOUT_S"]
