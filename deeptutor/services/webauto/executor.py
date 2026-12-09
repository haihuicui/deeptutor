"""Execution engine for web-automation scripts — R1 / R2 / R3 / R4 / R5 / E3.

* **Async queue** — ``submit()`` persists an execution (``web_exec_runs`` +
  one ``web_exec_items`` row per script) and returns its id immediately; a
  background task works through the items. A global semaphore caps the
  number of concurrently running browsers (``max_parallel``, default 2).
* **Environment injection** — every attempt receives ``BASE_URL`` and, when the
  environment has a test account, ``E2E_USERNAME`` / ``E2E_PASSWORD`` and a
  pre-authenticated ``storageState`` (``E2E_STORAGE_STATE``). Login states are
  produced by a deterministic login helper inside the sandbox and cached
  (encrypted) per account for ``login_state_ttl_h``.
* **Evidence** — TypeScript runs use ``trace/screenshot/video:
  retain-on-failure``; artefacts are copied to
  ``<webauto_root>/artifacts/<run_id>/<item_id>/`` and served through a
  whitelisted endpoint.
* **Retries / flaky** — up to ``retries`` extra attempts; "failed first, then
  passed" marks the item flaky.
* **Multi-user** — the engine never resolves the current user: every call gets
  the user's ``store`` + ``webauto_root`` explicitly (captured by the router at
  submit time), so background tasks and the scheduler write to the right
  per-user database (G3).
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import shutil
import time
from typing import Any
import uuid

from deeptutor.services.webauto import vault
from deeptutor.services.webauto.runner import (
    _classify,
    _parse_playwright_json,
    _python_report,
    _render_playwright_log,
    _strip_ansi,
)
from deeptutor.services.webauto.sandbox import Sandbox, get_sandbox
from deeptutor.services.webauto.settings import load_settings

logger = logging.getLogger(__name__)

_LOG_TAIL_MAX = 20_000
_ARTIFACT_SUFFIXES = {
    ".zip": "trace",
    ".png": "screenshot",
    ".jpg": "screenshot",
    ".jpeg": "screenshot",
    ".webm": "video",
    ".md": "context",
}
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")

# A script that types credentials itself is testing the login flow. Those
# runs must start logged out, so the environment's injected storageState is
# withheld for them (see ``_run_item``).
_LOGIN_FLOW_RE = re.compile(
    # Any test-scoped credential read (E2E_USERNAME, E2E_INVALID_PASSWORD, …)
    # or a password field locator — both mean the script exercises a login.
    r"E2E_[A-Za-z0-9_]*(?:USER|PASS|LOGIN|ACCOUNT)"
    r"|(?:getByTestId|get_by_test_id|getByLabel|get_by_label)\(\s*['\"](?:password|passwd|pwd)['\"]"
)


def _is_login_flow(content: str) -> bool:
    return bool(_LOGIN_FLOW_RE.search(content or ""))

_TS_CONFIG = """// Generated per attempt by DeepTutor — do not edit.
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: '.',
  testMatch: ['spec.spec.ts'],
  timeout: 90_000,
  workers: 1,
  retries: 0,
  outputDir: './test-results',
  reporter: [['list'], ['json', { outputFile: 'report.json' }]],
  use: {
    headless: true,
    ignoreHTTPSErrors: true,
    baseURL: process.env.BASE_URL ? process.env.BASE_URL.replace(/\/*$/, '/') : undefined,
    storageState: process.env.E2E_STORAGE_STATE || undefined,
    actionTimeout: 15_000,
    navigationTimeout: 45_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
});
"""

# Deterministic login helper (trusted code, runs inside the sandbox).
_LOGIN_HELPER = r'''
import json, os, re, sys
from playwright.sync_api import sync_playwright

cfg = json.load(open("login.json", encoding="utf-8"))
user = os.environ.get("E2E_USERNAME", "")
password = os.environ.get("E2E_PASSWORD", "")
USER_SEL = cfg.get("username_selector") or (
    "input[type=email], input[autocomplete=username], input[name*=user i], input[name*=login i], "
    "input[name*=email i], input[name*=account i], input[name*=phone i], input[id*=user i], "
    "input[placeholder*=用户], input[placeholder*=账号], input[placeholder*=手机], input[type=text]"
)
PASS_SEL = cfg.get("password_selector") or "input[type=password]"
SUBMIT_SEL = cfg.get("submit_selector") or (
    "button[type=submit], input[type=submit], button:has-text('登录'), button:has-text('登 录'), "
    "button:has-text('Login'), button:has-text('Log in'), button:has-text('Sign in')"
)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(base_url=os.environ["BASE_URL"].rstrip("/") + "/", ignore_https_errors=True)
    page = ctx.new_page()
    page.set_default_timeout(20000)
    try:
        page.goto((cfg.get("path") or "").lstrip("/") or "./", wait_until="domcontentloaded")
        page.locator(USER_SEL + " >> visible=true").first.fill(user)
        page.locator(PASS_SEL + " >> visible=true").first.fill(password)
        submit = page.locator(SUBMIT_SEL + " >> visible=true")
        if submit.count():
            submit.first.click()
        else:
            page.locator(PASS_SEL).first.press("Enter")
        if cfg.get("success_selector"):
            page.locator(cfg["success_selector"]).first.wait_for(state="visible")
        elif cfg.get("success_url_contains"):
            page.wait_for_url(re.compile(re.escape(cfg["success_url_contains"])))
        else:
            # Default heuristic: the password field goes away.
            page.locator(PASS_SEL + " >> visible=true").first.wait_for(state="detached", timeout=20000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        ctx.storage_state(path="state.json")
        page.screenshot(path="login-ok.png")
        print("LOGIN_OK", page.url)
    except Exception as exc:
        try:
            page.screenshot(path="login-failed.png", full_page=True)
        except Exception:
            pass
        print("LOGIN_FAILED", type(exc).__name__, str(exc).splitlines()[0][:300])
        sys.exit(1)
    finally:
        browser.close()
'''


class LoginError(RuntimeError):
    def __init__(self, message: str, screenshot_b64: str = "") -> None:
        super().__init__(message)
        self.screenshot_b64 = screenshot_b64


@dataclass
class _RunHandle:
    run_id: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[Any] | None = None
    # Extra env vars (e.g. ``BASE_URL`` for generation-time self-tests that
    # run without a stored environment). Environment values win on conflict.
    extra_env: dict[str, str] = field(default_factory=dict)


def artifacts_root(webauto_root: Path) -> Path:
    return Path(webauto_root) / "artifacts"


def resolve_artifact(webauto_root: Path, run_id: str, item_id: int, name: str) -> Path | None:
    """Whitelisted artefact lookup (no traversal: every segment is validated)."""
    if not SAFE_NAME_RE.match(run_id) or not SAFE_NAME_RE.match(name):
        return None
    base = artifacts_root(webauto_root).resolve()
    path = (base / run_id / str(int(item_id)) / name).resolve()
    if base not in path.parents or not path.is_file():
        return None
    return path


class ExecutionEngine:
    """Process-wide engine (one per server)."""

    def __init__(self) -> None:
        self._handles: dict[str, _RunHandle] = {}
        self._sem: asyncio.Semaphore | None = None
        self._sem_size = 0
        self._active = 0

    # ------------------------------------------------------------------
    def _semaphore(self) -> asyncio.Semaphore:
        size = load_settings()["max_parallel"]
        if self._sem is None or (size != self._sem_size and self._active == 0):
            self._sem = asyncio.Semaphore(size)
            self._sem_size = size
        return self._sem

    def is_active(self, run_id: str) -> bool:
        handle = self._handles.get(run_id)
        return bool(handle and handle.task and not handle.task.done())

    def queue_snapshot(self) -> dict[str, Any]:
        return {
            "max_parallel": self._sem_size or load_settings()["max_parallel"],
            "running_items": self._active,
            "active_runs": [rid for rid in self._handles if self.is_active(rid)],
        }

    # ------------------------------------------------------------------
    def submit(
        self,
        store: Any,
        webauto_root: Path,
        *,
        scripts: list[dict[str, Any]],
        env_id: int | None,
        credential_id: int | None = None,
        kind: str = "script",
        title: str = "",
        suite_id: int | None = None,
        trigger: str = "manual",
        triggered_by: str = "",
        retries: int = 0,
        notify: dict[str, Any] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> str:
        if not scripts:
            raise ValueError("no scripts to run")
        if env_id is not None and credential_id is None:
            credential_id = store.default_credential_id(env_id)
        run_id = f"x{time.strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:6]}"
        if not title:
            title = scripts[0].get("title") or "script" if len(scripts) == 1 else f"{len(scripts)} scripts"
        store.create_exec_run(
            run_id,
            kind=kind,
            title=str(title),
            scripts=scripts,
            env_id=env_id,
            credential_id=credential_id,
            suite_id=suite_id,
            trigger=trigger,
            triggered_by=triggered_by,
            retries=retries,
        )
        handle = _RunHandle(run_id, extra_env=dict(extra_env or {}))
        self._handles[run_id] = handle
        handle.task = asyncio.create_task(
            self._execute(handle, store, Path(webauto_root), notify=notify or {}),
            name=f"webauto-exec-{run_id}",
        )
        # Bound memory: forget finished handles.
        for rid in [r for r, h in self._handles.items() if h.task and h.task.done()][:-50]:
            self._handles.pop(rid, None)
        return run_id

    def cancel(self, run_id: str) -> bool:
        handle = self._handles.get(run_id)
        if not handle or not handle.task or handle.task.done():
            return False
        handle.cancel.set()
        return True

    # ------------------------------------------------------------------
    async def _execute(self, handle: _RunHandle, store: Any, webauto_root: Path, *, notify: dict[str, Any]) -> None:
        run_id = handle.run_id
        run = store.get_exec_run(run_id) or {}
        items = run.get("items") or []
        retries = int(run.get("retries") or 0)
        sandbox = get_sandbox(webauto_root / "sandbox")
        stats = {"total": len(items), "passed": 0, "failed": 0, "error": 0, "flaky": 0, "cancelled": 0}
        store.update_exec_run(run_id, status="running", started_at=time.time())
        final_status = "passed"
        error = ""
        web_items = [i for i in items if (i.get("case_type") or "web_script") != "api_case"]
        api_items = [i for i in items if i.get("case_type") == "api_case"]

        def tally(verdict: str) -> None:
            key = verdict if verdict in stats else "error"
            stats[key] += 1
            if verdict == "flaky":
                stats["passed"] += 1
            store.update_exec_run(run_id, stats=stats)

        try:
            if web_items:
                if load_settings()["sandbox"]["mode"] == "on" and not sandbox.isolated:
                    raise RuntimeError(f"sandbox required but unavailable: {sandbox.reason}")
                env = store.get_env(run["env_id"]) if run.get("env_id") else None
                run_env, secrets = await self._prepare_env(
                    store, webauto_root, sandbox, env, run.get("credential_id"), run_id
                )
                # Caller-supplied vars (self-test base URL) fill gaps only —
                # a stored environment's values always win.
                run_env = {**handle.extra_env, **run_env}
            for item in web_items:
                if handle.cancel.is_set():
                    store.update_exec_item(item["id"], status="cancelled", finished_at=time.time())
                    stats["cancelled"] += 1
                    continue
                verdict = await self._run_item(
                    store, webauto_root, sandbox, run_id, item, run_env, secrets, retries, handle.cancel
                )
                tally(verdict)
            if api_items:
                from deeptutor.services.apiauto.runexec import make_context, run_api_item

                api_ctx = make_context(store, webauto_root, run)

                async def one(item: dict[str, Any]) -> None:
                    if handle.cancel.is_set():
                        store.update_exec_item(item["id"], status="cancelled", finished_at=time.time())
                        stats["cancelled"] += 1
                        return
                    tally(await run_api_item(self, store, webauto_root, run_id, item, api_ctx, retries, handle.cancel))

                await asyncio.gather(*(one(i) for i in api_items))
        except LoginError as exc:
            error = f"login failed: {exc}"
            final_status = "error"
        except Exception as exc:  # infrastructure failure
            logger.exception("[webauto exec %s] failed", run_id)
            error = str(exc)[:2000]
            final_status = "error"
        if error:
            for item in store.list_exec_items(run_id):
                if item["status"] in ("queued", "running"):
                    store.update_exec_item(item["id"], status="error", error=error, finished_at=time.time())
                    stats["error"] += 1
        if handle.cancel.is_set():
            final_status = "cancelled"
        elif final_status != "error":
            if stats["failed"]:
                final_status = "failed"
            elif stats["error"]:
                final_status = "error"
        store.update_exec_run(run_id, status=final_status, stats=stats, error=error, finished_at=time.time())
        sandbox.cleanup(sandbox.runs_dir / run_id)
        if api_items:
            try:
                from deeptutor.services.apiauto.runexec import finalize_api_run

                finalize_api_run(store, run_id)
            except Exception:
                logger.exception("[webauto exec %s] api post-processing failed", run_id)
        if run.get("suite_id"):
            store.update_suite(int(run["suite_id"]), {"last_run_id": run_id})
        try:
            from deeptutor.services.webauto.notify import notify_run_finished

            await notify_run_finished(store, run_id, notify)
        except Exception:
            logger.exception("[webauto exec %s] notification failed", run_id)

    # ------------------------------------------------------------------
    async def _prepare_env(
        self,
        store: Any,
        webauto_root: Path,
        sandbox: Sandbox,
        env: dict[str, Any] | None,
        credential_id: int | None,
        run_id: str,
    ) -> tuple[dict[str, str], list[str]]:
        """Environment variables for every attempt + secrets to mask."""
        if env is None:
            return {}, []
        values: dict[str, str] = {"BASE_URL": env["base_url"]}
        for key, value in (env.get("variables") or {}).items():
            name = re.sub(r"[^A-Za-z0-9_]", "_", str(key)).upper()
            if name:
                values[f"E2E_{name}" if not name.startswith("E2E_") else name] = str(value)
        secrets: list[str] = []
        if credential_id:
            cred = store.get_credential_secret(int(credential_id))
            if cred:
                password = vault.decrypt(webauto_root, cred["secret_enc"])
                values["E2E_USERNAME"] = cred["username"]
                values["E2E_PASSWORD"] = password
                secrets.append(password)
                state = await ensure_login_state(store, webauto_root, env, cred, sandbox=sandbox, run_id=run_id)
                if state:
                    values["__STATE__"] = state
        return values, secrets

    async def _run_item(
        self,
        store: Any,
        webauto_root: Path,
        sandbox: Sandbox,
        run_id: str,
        item: dict[str, Any],
        run_env: dict[str, str],
        secrets: list[str],
        retries: int,
        cancel: asyncio.Event,
    ) -> str:
        """Run one script with retries → passed / flaky / failed / error / cancelled."""
        script = store.get_script(int(item["script_id"]))
        if script is None:
            store.update_exec_item(item["id"], status="error", error="script deleted", finished_at=time.time())
            return "error"
        store.update_exec_item(item["id"], status="queued")
        async with self._semaphore():
            self._active += 1
            started = time.time()
            store.update_exec_item(item["id"], status="running", started_at=started)
            history: list[str] = []
            result: dict[str, Any] = {}
            artifacts: list[dict[str, Any]] = []
            # Login-flow scripts must start from a logged-out browser: the
            # environment's injected storageState would otherwise land the
            # script on the post-login page and every login-form assertion
            # would fail. Credential reads (E2E_USERNAME/PASSWORD) are the
            # reliable signal that the flow under test *is* the login.
            item_env = run_env
            if "__STATE__" in run_env and _is_login_flow(str(script.get("content") or "")):
                item_env = {k: v for k, v in run_env.items() if k != "__STATE__"}
                logger.info(
                    "[webauto exec %s] login-flow script %s: skipping injected login state",
                    run_id,
                    item["script_id"],
                )
            try:
                for attempt in range(1, retries + 2):
                    if cancel.is_set():
                        break
                    result = await self._attempt(
                        webauto_root, sandbox, run_id, item, script, item_env, secrets, attempt, cancel
                    )
                    history.append(result["status"])
                    artifacts.extend(result.pop("artifacts", []))
                    store.update_exec_item(item["id"], attempts=attempt)
                    if result["status"] in ("passed", "cancelled", "error"):
                        break
            finally:
                self._active -= 1
        duration = round(time.time() - started, 2)
        if cancel.is_set() and (not history or history[-1] != "passed"):
            verdict = "cancelled"
        elif history and history[-1] == "passed":
            verdict = "flaky" if len(history) > 1 else "passed"
        elif history and history[-1] == "error":
            verdict = "error"
        else:
            verdict = "failed"
        item_status = {"flaky": "passed"}.get(verdict, verdict)
        report = result.get("report") or {}
        first_error = ""
        for test in report.get("tests") or []:
            if test.get("error"):
                first_error = test["error"]
                break
        if not first_error and verdict in ("failed", "error"):
            first_error = (result.get("log_tail") or "").strip().splitlines()[-1:][0][:500] if result.get("log_tail") else ""
        store.update_exec_item(
            item["id"],
            status=item_status,
            flaky=verdict == "flaky",
            duration_s=duration,
            error=first_error,
            log_tail=result.get("log_tail", ""),
            report={**report, "attempts": history},
            artifacts=artifacts,
            finished_at=time.time(),
        )
        # Keep the legacy per-script verdict (library "last result") in sync.
        if verdict != "cancelled":
            legacy = {"passed": "passed", "flaky": "passed", "failed": "failed"}.get(verdict, "error")
            try:
                store.record_script_run(
                    int(item["script_id"]),
                    status=legacy,
                    duration_s=duration,
                    log_tail=result.get("log_tail", ""),
                    report=report,
                )
            except Exception:
                logger.exception("record_script_run failed")
        return verdict

    async def _attempt(
        self,
        webauto_root: Path,
        sandbox: Sandbox,
        run_id: str,
        item: dict[str, Any],
        script: dict[str, Any],
        run_env: dict[str, str],
        secrets: list[str],
        attempt: int,
        cancel: asyncio.Event,
    ) -> dict[str, Any]:
        language = str(script.get("language") or "typescript")
        status = sandbox.status()
        ready = status["typescript_ready"] if language == "typescript" else status["python_ready"]
        if not ready:
            return {
                "status": "error",
                "log_tail": "Execution environment not initialised — open Settings → Automation and run "
                "'Initialise execution environment'.",
                "report": {},
                "artifacts": [],
            }
        workdir = sandbox.make_workdir(run_id, str(item["id"]), f"a{attempt}")
        extra = {k: v for k, v in run_env.items() if k != "__STATE__"}
        if run_env.get("__STATE__"):
            state_path = workdir / "state.json"
            state_path.write_text(run_env["__STATE__"], encoding="utf-8")
            _chown_like(state_path, workdir)
            state_path.chmod(0o600)
            extra["E2E_STORAGE_STATE"] = str(state_path)
        env = sandbox.base_env(workdir, extra)
        content = str(script.get("content") or "")
        try:
            if language == "typescript":
                (workdir / "spec.spec.ts").write_text(content, encoding="utf-8")
                (workdir / "playwright.config.ts").write_text(_TS_CONFIG, encoding="utf-8")
                for name in ("spec.spec.ts", "playwright.config.ts"):
                    _chown_like(workdir / name, workdir)
                node = shutil.which("node") or "node"
                code, output, reason = await sandbox.run(
                    [node, str(sandbox.node_cli), "test", "-c", "playwright.config.ts"],
                    cwd=workdir,
                    env=env,
                    cancel=cancel,
                )
                report_file = workdir / "report.json"
                report = (
                    _parse_playwright_json(report_file.read_text(encoding="utf-8", errors="replace"))
                    if report_file.exists()
                    else {"tests": [], "stats": {}}
                )
                output = _strip_ansi(output)
                log = output
                if report.get("tests"):
                    log = _render_playwright_log(report) + "\n\n---- raw output ----\n" + output[-8000:]
            else:
                (workdir / "script.py").write_text(content, encoding="utf-8")
                _chown_like(workdir / "script.py", workdir)
                code, output, reason = await sandbox.run(
                    [str(sandbox.python_bin), "script.py"], cwd=workdir, env=env, cancel=cancel
                )
                output = _strip_ansi(output)
                report = _python_report(str(script.get("title") or "script"), code, output)
                log = output
            if reason == "cancelled":
                verdict = "cancelled"
            elif reason == "timeout":
                verdict = "failed"
            else:
                verdict = _classify(code, output)
                verdict = {"timeout": "failed"}.get(verdict, verdict)
            artifacts = _collect_artifacts(webauto_root, run_id, int(item["id"]), workdir, attempt, verdict)
            return {
                "status": verdict,
                "log_tail": vault.mask(log, *secrets)[-_LOG_TAIL_MAX:],
                "report": json.loads(vault.mask(json.dumps(report, ensure_ascii=False), *secrets)),
                "artifacts": artifacts,
            }
        finally:
            sandbox.cleanup(workdir)


def _chown_like(path: Path, ref: Path) -> None:
    import os

    if not hasattr(os, "chown"):  # Windows: no POSIX ownership
        return
    try:
        st = ref.stat()
        import os

        os.chown(path, st.st_uid, st.st_gid)
    except (PermissionError, OSError):
        pass


def _collect_artifacts(
    webauto_root: Path, run_id: str, item_id: int, workdir: Path, attempt: int, verdict: str
) -> list[dict[str, Any]]:
    results_dir = workdir / "test-results"
    if not results_dir.exists():
        return []
    dest = artifacts_root(webauto_root) / run_id / str(item_id)
    out: list[dict[str, Any]] = []
    for path in sorted(results_dir.rglob("*")):
        if not path.is_file():
            continue
        kind = _ARTIFACT_SUFFIXES.get(path.suffix.lower())
        if not kind:
            continue
        dest.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9._-]", "_", path.name)
        name = f"a{attempt}-{stem}"
        counter = 1
        while (dest / name).exists():
            counter += 1
            name = f"a{attempt}-{counter}-{stem}"
        shutil.copyfile(path, dest / name)
        out.append({"name": name, "kind": kind, "size": (dest / name).stat().st_size, "attempt": attempt})
    return out


async def ensure_login_state(
    store: Any,
    webauto_root: Path,
    env: dict[str, Any],
    cred: dict[str, Any],
    *,
    sandbox: Sandbox | None = None,
    run_id: str = "",
    force: bool = False,
) -> str:
    """Return a storageState JSON string for ``env`` × ``cred`` (or "").

    login.mode:
      none          → no state
      storage_state → the uploaded state (as-is)
      form          → cached state if fresh, else run the login helper
    """
    login = env.get("login") or {}
    mode = login.get("mode") or "none"
    if mode == "none":
        return ""
    cached = vault.decrypt(webauto_root, cred.get("state_enc") or "")
    if mode == "storage_state":
        if not cached:
            raise LoginError("no storageState uploaded for this account")
        return cached
    ttl = load_settings()["login_state_ttl_h"] * 3600
    if cached and not force and (time.time() - float(cred.get("state_at") or 0)) < ttl:
        return cached
    state, _shot = await perform_login(webauto_root, env, cred, sandbox=sandbox, run_id=run_id)
    store.update_credential(int(cred["id"]), {"state_enc": vault.encrypt(webauto_root, state)})
    return state


async def perform_login(
    webauto_root: Path,
    env: dict[str, Any],
    cred: dict[str, Any],
    *,
    sandbox: Sandbox | None = None,
    run_id: str = "",
) -> tuple[str, str]:
    """Run the login helper in the sandbox → (storageState JSON, screenshot b64)."""
    sandbox = sandbox or get_sandbox(Path(webauto_root) / "sandbox")
    if not sandbox.status()["python_ready"]:
        raise LoginError("execution environment not initialised (Settings → Automation)")
    password = vault.decrypt(webauto_root, cred.get("secret_enc") or "")
    workdir = sandbox.make_workdir(run_id or f"login{uuid.uuid4().hex[:8]}", f"login-{cred['id']}")
    try:
        (workdir / "login.json").write_text(json.dumps(env.get("login") or {}), encoding="utf-8")
        (workdir / "login_helper.py").write_text(_LOGIN_HELPER, encoding="utf-8")
        for name in ("login.json", "login_helper.py"):
            _chown_like(workdir / name, workdir)
        child_env = sandbox.base_env(
            workdir,
            {"BASE_URL": env["base_url"], "E2E_USERNAME": cred.get("username") or "", "E2E_PASSWORD": password},
        )
        code, output, _reason = await sandbox.run(
            [str(sandbox.python_bin), "login_helper.py"], cwd=workdir, env=child_env, timeout=120
        )
        shot_name = "login-ok.png" if code == 0 else "login-failed.png"
        shot = ""
        if (workdir / shot_name).exists():
            shot = base64.b64encode((workdir / shot_name).read_bytes()).decode("ascii")
        state_file = workdir / "state.json"
        if code != 0 or not state_file.exists():
            message = vault.mask(_strip_ansi(output), password).strip().splitlines()
            line = next((m for m in reversed(message) if "LOGIN_FAILED" in m), message[-1] if message else "")
            raise LoginError(line.replace("LOGIN_FAILED", "").strip()[:500] or "login failed", shot)
        return state_file.read_text(encoding="utf-8"), shot
    finally:
        sandbox.cleanup(workdir)
        if not run_id:
            sandbox.cleanup(workdir.parent)


def purge_old_artifacts(webauto_root: Path, keep_days: int) -> int:
    base = artifacts_root(webauto_root)
    if not base.exists():
        return 0
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for child in base.iterdir():
        try:
            if child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


_engine: ExecutionEngine | None = None


def get_execution_engine() -> ExecutionEngine:
    global _engine
    if _engine is None:
        _engine = ExecutionEngine()
    return _engine


__all__ = [
    "ExecutionEngine",
    "LoginError",
    "ensure_login_state",
    "get_execution_engine",
    "perform_login",
    "purge_old_artifacts",
    "resolve_artifact",
]
