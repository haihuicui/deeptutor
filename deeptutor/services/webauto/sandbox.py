"""Execution sandbox for untrusted (LLM-generated / user-edited) scripts — R6.

Layout (``sandbox.root``, default ``/var/lib/deeptutor-runner``)::

    package.json + node_modules/@playwright/test   ← root-owned, world-readable
    ms-playwright/                                  ← browsers (PLAYWRIGHT_BROWSERS_PATH)
    pyenv/                                          ← venv with the Python playwright package
    runs/<run_id>/<item_id>/                        ← per-attempt workdir, owned by the
                                                       sandbox user, deleted after collection

Isolation when the server runs as root and ``sandbox.mode`` allows it:

* ``systemd-run --scope -p MemoryMax -p CPUQuota -p TasksMax`` — a transient
  cgroup per attempt (memory / CPU / process-count caps);
* ``setpriv --reuid --regid --clear-groups --no-new-privs`` — drops to the
  dedicated low-privilege user with *no* supplementary groups (systemd-run's
  own ``--uid`` keeps root's group 0, which we do not want);
* a scrubbed environment: only PATH/HOME/locale + the run's ``BASE_URL`` /
  ``E2E_*`` variables — server secrets (LLM keys, JWT secret…) never leak in;
* the user cannot read ``/root`` (the app, its data, the vault key).

Without root (local development) the same layout is used in-process under
``<user_root>/webauto/sandbox`` with only the scrubbed env + timeout.

Windows has no setpriv / systemd cgroups, so it always uses that in-process
mode: the scrubbed environment keeps the handful of variables Windows
processes need to start (SYSTEMROOT, PATHEXT…), output is forced to UTF-8,
and timeouts / cancellation kill the whole process tree via ``taskkill``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from typing import Any

try:  # POSIX only — absent on Windows, where the sandbox is never isolated.
    import pwd
except ImportError:  # pragma: no cover - exercised on Windows
    pwd = None  # type: ignore[assignment]

from deeptutor.services.webauto.settings import load_settings

logger = logging.getLogger(__name__)

PLAYWRIGHT_TEST_VERSION = "^1.53.2"
_OUTPUT_MAX = 400_000
_SETUP_STEP_TIMEOUT_S = 1200
_IS_WINDOWS = os.name == "nt"
# Variables a Windows child process needs just to start (SYSTEMROOT: Winsock /
# crypto init; PATHEXT + COMSPEC: ``.cmd`` shims such as npm).
_WINDOWS_ENV_KEYS = (
    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT",
    "PROGRAMDATA", "PROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)

_PACKAGE_JSON = {
    "name": "deeptutor-webauto-sandbox",
    "private": True,
    "version": "1.0.0",
    "description": "Execution sandbox for DeepTutor web automation (managed; do not edit).",
    "devDependencies": {"@playwright/test": PLAYWRIGHT_TEST_VERSION},
}


@dataclass
class Sandbox:
    root: Path
    user: str | None  # None → in-process (no privilege drop)
    memory_mb: int
    cpu_percent: int
    tasks_max: int
    timeout_s: int
    reason: str = ""

    # ------------------------------------------------------------------
    @property
    def isolated(self) -> bool:
        return self.user is not None

    @property
    def node_cli(self) -> Path:
        return self.root / "node_modules" / "@playwright" / "test" / "cli.js"

    @property
    def python_bin(self) -> Path:
        if _IS_WINDOWS:
            return self.root / "pyenv" / "Scripts" / "python.exe"
        return self.root / "pyenv" / "bin" / "python"

    @property
    def browsers_dir(self) -> Path:
        return self.root / "ms-playwright"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    def status(self) -> dict[str, Any]:
        node = shutil.which("node")
        chromium = self.browsers_dir.exists() and any(
            p.name.startswith("chromium") for p in self.browsers_dir.iterdir()
        )
        return {
            "isolated": self.isolated,
            "user": self.user or "",
            "root": str(self.root),
            "reason": self.reason,
            "limits": {
                "memory_mb": self.memory_mb,
                "cpu_percent": self.cpu_percent,
                "tasks_max": self.tasks_max,
                "timeout_s": self.timeout_s,
            },
            "node": bool(node),
            "typescript_ready": bool(node and self.node_cli.exists() and chromium),
            "python_ready": bool(self.python_bin.exists() and chromium),
            "chromium_installed": bool(chromium),
        }

    # ------------------------------------------------------------------
    def make_workdir(self, *parts: str) -> Path:
        path = self.runs_dir.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        if self.isolated:
            info = pwd.getpwnam(self.user or "")
            for p in [path, *[q for q in path.parents if self.runs_dir in q.parents]]:
                os.chown(p, info.pw_uid, info.pw_gid)
                os.chmod(p, 0o700)
        return path

    def base_env(self, workdir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(workdir),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": str(workdir),
            "PLAYWRIGHT_BROWSERS_PATH": str(self.browsers_dir),
            "CI": "1",
            "FORCE_COLOR": "0",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if not self.isolated:
            # Dev mode: keep the interpreter's PATH so node/npx resolve.
            env["PATH"] = os.environ.get("PATH", env["PATH"])
        if _IS_WINDOWS:
            env.update({k: os.environ[k] for k in _WINDOWS_ENV_KEYS if os.environ.get(k)})
            # Keep temp files / browser profile inside the attempt's workdir.
            for key in ("TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
                env[key] = str(workdir)
            # The console code page (e.g. GBK) cannot encode every character a
            # test may print; force UTF-8 so output never crashes a script.
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
        env.update({k: v for k, v in (extra or {}).items() if v is not None})
        return env

    def wrap(self, argv: list[str]) -> list[str]:
        if not self.isolated:
            return argv
        return [
            "systemd-run",
            "--scope",
            "--quiet",
            "--collect",
            "-p",
            f"MemoryMax={self.memory_mb}M",
            "-p",
            "MemorySwapMax=0",
            "-p",
            f"CPUQuota={self.cpu_percent}%",
            "-p",
            f"TasksMax={self.tasks_max}",
            "--",
            "setpriv",
            f"--reuid={self.user}",
            f"--regid={self.user}",
            "--clear-groups",
            "--no-new-privs",
            "--",
            *argv,
        ]

    async def run(
        self,
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: float | None = None,
        cancel: asyncio.Event | None = None,
    ) -> tuple[int | None, str, str]:
        """Run argv in the sandbox → (exit code | None, output, end_reason).

        end_reason: ``exit`` / ``timeout`` / ``cancelled`` / ``spawn_error``.
        """
        timeout = timeout or self.timeout_s
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.wrap(argv),
                cwd=str(cwd),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
        except (FileNotFoundError, PermissionError) as exc:
            return 127, f"cannot start process: {exc}", "spawn_error"

        chunks: list[bytes] = []
        size = 0

        async def pump() -> None:
            nonlocal size
            assert proc.stdout is not None
            while True:
                block = await proc.stdout.read(65536)
                if not block:
                    break
                chunks.append(block)
                size += len(block)
                while size > _OUTPUT_MAX and len(chunks) > 1:
                    size -= len(chunks.pop(0))

        pump_task = asyncio.create_task(pump())
        wait_task = asyncio.create_task(proc.wait())
        waiters: set[asyncio.Future[Any]] = {wait_task}
        cancel_task = None
        if cancel is not None:
            cancel_task = asyncio.create_task(cancel.wait())
            waiters.add(cancel_task)
        done, _ = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        reason = "exit"
        if wait_task not in done:
            reason = "cancelled" if cancel_task is not None and cancel_task in done else "timeout"
            _kill_group(proc.pid)
            try:
                await asyncio.wait_for(proc.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()
        try:
            await asyncio.wait_for(pump_task, timeout=10)
        except asyncio.TimeoutError:
            pump_task.cancel()
        output = b"".join(chunks).decode("utf-8", errors="replace")
        if reason == "timeout":
            output += f"\n[sandbox] killed after {timeout:.0f}s timeout"
            return None, output, reason
        if reason == "cancelled":
            output += "\n[sandbox] cancelled by user"
            return None, output, reason
        return proc.returncode, output, reason

    def cleanup(self, path: Path) -> None:
        if self.runs_dir in path.parents:
            shutil.rmtree(path, ignore_errors=True)

    # ------------------------------------------------------------------
    async def setup(self, progress: Callable[[str], Awaitable[None]] | None = None) -> dict[str, Any]:
        """Install the toolchains into the sandbox root (idempotent, long)."""

        async def report(line: str) -> None:
            logger.info("[webauto sandbox setup] %s", line)
            if progress is not None:
                await progress(line)

        results: dict[str, Any] = {"steps": [], "ok": True}
        env = {
            **os.environ,
            "PLAYWRIGHT_BROWSERS_PATH": str(self.browsers_dir),
        }

        async def step(name: str, argv: list[str], cwd: Path) -> bool:
            await report(f"$ {' '.join(argv)}")
            code, output = await _run_plain(argv, cwd=cwd, env=env, timeout=_SETUP_STEP_TIMEOUT_S)
            ok = code == 0
            results["steps"].append({"name": name, "ok": ok, "log_tail": output[-6000:]})
            results["ok"] = results["ok"] and ok
            await report(("✓ " if ok else "✗ ") + name + ("" if ok else f" (exit {code})"))
            return ok

        self.root.mkdir(parents=True, exist_ok=True)
        self.browsers_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        if self.isolated:
            info = pwd.getpwnam(self.user or "")
            os.chmod(self.root, 0o755)
            os.chown(self.runs_dir, info.pw_uid, info.pw_gid)
            os.chmod(self.runs_dir, 0o750)
        (self.root / "package.json").write_text(json.dumps(_PACKAGE_JSON, indent=2), encoding="utf-8")
        await report(f"Sandbox root: {self.root} (isolated={self.isolated}, user={self.user or '-'})")

        npm = shutil.which("npm")
        node = shutil.which("node")
        if npm and node:
            if await step("npm install @playwright/test", [npm, "install", "--no-audit", "--no-fund"], self.root):
                await step(
                    "playwright install chromium (TypeScript)",
                    [node, str(self.node_cli), "install", "chromium"],
                    self.root,
                )
        else:
            results["ok"] = False
            results["steps"].append({"name": "node/npm", "ok": False, "log_tail": "node/npm not on PATH"})
            await report("node/npm not found — TypeScript execution unavailable")

        if not self.python_bin.exists():
            uv = _find_uv()
            # On Windows ``python3`` is often the Microsoft Store stub.
            system_python = sys.executable if _IS_WINDOWS else (shutil.which("python3") or sys.executable)
            if uv:
                await step("create venv", [uv, "venv", "--python", system_python, str(self.root / "pyenv")], self.root)
            else:
                await step("create venv", [system_python, "-m", "venv", str(self.root / "pyenv")], self.root)
        if self.python_bin.exists():
            try:
                from importlib.metadata import version

                pw_version = version("playwright")
            except Exception:
                pw_version = ""
            spec = f"playwright=={pw_version}" if pw_version else "playwright"
            uv = _find_uv()
            if uv:
                ok = await step(
                    f"pip install {spec}",
                    [uv, "pip", "install", "--python", str(self.python_bin), spec],
                    self.root,
                )
            else:
                ok = await step(f"pip install {spec}", [str(self.python_bin), "-m", "pip", "install", spec], self.root)
            if ok:
                await step(
                    "playwright install chromium (Python)",
                    [str(self.python_bin), "-m", "playwright", "install", "chromium"],
                    self.root,
                )
        # Everything except runs/ must be readable (not writable) by the sandbox user.
        if self.isolated:
            await _run_plain(
                ["chmod", "-R", "a+rX", str(self.root / "node_modules"), str(self.browsers_dir), str(self.root / "pyenv")],
                cwd=self.root,
                env=env,
                timeout=300,
            )
        results["status"] = self.status()
        return results


def _find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / ("uv.exe" if _IS_WINDOWS else "uv")
    return str(candidate) if candidate.exists() else None


def _kill_group(pid: int) -> None:
    if _IS_WINDOWS:
        # No process groups / SIGKILL: kill the whole tree (node → chromium).
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


async def _run_plain(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: float) -> tuple[int | None, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        return 127, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        _kill_group(proc.pid)
        return None, "timeout"
    return proc.returncode, out.decode("utf-8", errors="replace")


def get_sandbox(fallback_root: Path) -> Sandbox:
    """Build the sandbox from settings; ``fallback_root`` is used when the
    privileged sandbox is unavailable (``<user_root>/webauto/sandbox``)."""
    cfg = load_settings()
    sb = cfg["sandbox"]
    mode = sb["mode"]
    user: str | None = None
    reason = ""
    root = Path(fallback_root)
    if mode != "off" and (_IS_WINDOWS or pwd is None):
        reason = (
            "Windows: no low-privilege user / resource limits — scripts run as the "
            "server's own account with a scrubbed environment and the timeout"
        )
        if mode == "on":
            reason = "REQUIRED but unavailable: " + reason
    elif mode != "off":
        problems = []
        if os.geteuid() != 0:
            problems.append("server is not running as root")
        try:
            pwd.getpwnam(sb["user"])
        except KeyError:
            problems.append(f"user {sb['user']!r} does not exist")
        if not shutil.which("systemd-run") or not shutil.which("setpriv"):
            problems.append("systemd-run/setpriv not available")
        if problems:
            reason = "; ".join(problems)
            if mode == "on":
                # Still return an object; executor refuses to run on mode=on.
                reason = "REQUIRED but unavailable: " + reason
        else:
            user = sb["user"]
            root = Path(sb["root"])
    else:
        reason = "disabled in settings"
    return Sandbox(
        root=root,
        user=user,
        memory_mb=sb["memory_mb"],
        cpu_percent=sb["cpu_percent"],
        tasks_max=sb["tasks_max"],
        timeout_s=cfg["timeout_s"],
        reason=reason,
    )


__all__ = ["Sandbox", "get_sandbox", "PLAYWRIGHT_TEST_VERSION"]
