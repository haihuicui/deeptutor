"""Python fallback (design §4.3): ``kind: python`` cases and ``script``
assertions run in the existing execution sandbox (``dtrunner`` + systemd
resource limits), never in the server process.

A Python case gets a tiny dependency-free helper module ``apiauto`` with a
``ctx`` object::

    from apiauto import ctx
    r = ctx.request("GET", "/pet/1")             # relative → service base URL
    ctx.check(r.status == 200, "status is 200")
    pet = r.json()
    ctx.check(pet["id"] == 1, "returns the requested pet")

The environment's headers and the default auth profile's credentials are
injected; the egress allow-list is enforced by the helper as well.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time
from typing import Any

_HELPER = r'''
import json, sys, time, urllib.request, urllib.parse, urllib.error, fnmatch

_DATA = json.load(open("ctx.json", encoding="utf-8"))
_STEPS = []
_FAILS = []


class Resp:
    def __init__(self, status, headers, raw, elapsed):
        self.status = status
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.text = raw.decode("utf-8", errors="replace")
        self.elapsed_ms = elapsed

    def json(self):
        return json.loads(self.text)


class Ctx:
    vars = _DATA.get("variables") or {}
    svc = _DATA.get("services") or {}
    base_url = _DATA.get("base_url") or ""

    def _allowed(self, url):
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        hosts = set(_DATA.get("allowed_hosts") or [])
        entries = _DATA.get("allow_entries") or []
        return host in hosts or any(fnmatch.fnmatch(host, e) for e in entries)

    def request(self, method, url, params=None, json_body=None, data=None, headers=None, timeout=30):
        if not url.startswith(("http://", "https://")):
            url = self.base_url.rstrip("/") + "/" + url.lstrip("/")
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        if not self._allowed(url):
            raise PermissionError("egress blocked: " + url)
        hdrs = dict(_DATA.get("headers") or {})
        hdrs.update(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        elif data is not None:
            body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else str(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        req = urllib.request.Request(url, data=body, method=method.upper(), headers=hdrs)
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = Resp(r.status, dict(r.headers), r.read(), round((time.time() - t0) * 1000, 1))
        except urllib.error.HTTPError as e:
            resp = Resp(e.code, dict(e.headers or {}), e.read() or b"", round((time.time() - t0) * 1000, 1))
        _STEPS.append({"method": method.upper(), "url": url, "status": resp.status, "elapsed_ms": resp.elapsed_ms,
                       "body": resp.text[:4000]})
        return resp

    def check(self, condition, message="check failed"):
        _STEPS.append({"check": message, "passed": bool(condition)})
        if not condition:
            _FAILS.append(message)
        return bool(condition)


ctx = Ctx()


def _finish():
    json.dump({"steps": _STEPS, "fails": _FAILS}, open("result.json", "w", encoding="utf-8"), ensure_ascii=False)


import atexit
atexit.register(_finish)
'''

_ASSERT_RUNNER = r'''
import json, sys
payload = json.load(open("payload.json", encoding="utf-8"))
status = payload["status"]; headers = payload["headers"]; body = resp = payload["body"]
text = payload["text"]; latency_ms = payload["latency_ms"]; vars = payload["vars"]
try:
    exec(compile(open("assertion.py", encoding="utf-8").read(), "assertion.py", "exec"))
except AssertionError as exc:
    print("ASSERT_FAILED", str(exc) or "assertion failed")
    sys.exit(1)
print("ASSERT_OK")
'''


def _sandbox(root: Path) -> Any:
    from deeptutor.services.webauto.sandbox import get_sandbox

    return get_sandbox(Path(root) / "sandbox")


def _chown(path: Path, ref: Path) -> None:
    from deeptutor.services.webauto.executor import _chown_like

    _chown_like(path, ref)


async def run_script_assertion(root: Path, code: str, payload: dict[str, Any], *, cancel: asyncio.Event | None = None
                               ) -> tuple[bool, str]:
    sandbox = _sandbox(root)
    if not sandbox.status()["python_ready"]:
        return False, "execution sandbox not initialised (Settings → Automation)"
    workdir = sandbox.make_workdir(f"apiassert{int(time.time() * 1000)}")
    try:
        (workdir / "payload.json").write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
        (workdir / "assertion.py").write_text(code, encoding="utf-8")
        (workdir / "runner.py").write_text(_ASSERT_RUNNER, encoding="utf-8")
        for name in ("payload.json", "assertion.py", "runner.py"):
            _chown(workdir / name, workdir)
        code_, output, reason = await sandbox.run([str(sandbox.python_bin), "runner.py"], cwd=workdir,
                                                  env=sandbox.base_env(workdir), timeout=30, cancel=cancel)
        if reason != "exit":
            return False, f"script assertion {reason}"
        if code_ == 0 and "ASSERT_OK" in output:
            return True, "script passed"
        line = next((ln for ln in output.splitlines() if ln.startswith("ASSERT_FAILED")), output.strip().splitlines()[-1:] or [""])
        text = line if isinstance(line, str) else (line[0] if line else "")
        return False, text.replace("ASSERT_FAILED", "").strip()[:500] or "script failed"
    finally:
        sandbox.cleanup(workdir)
        sandbox.cleanup(workdir.parent) if workdir.parent != sandbox.runs_dir else None


async def run_python_case(runner: Any, case_row: dict[str, Any]) -> dict[str, Any]:
    from deeptutor.services.apiauto.engine import mask_text

    started = time.time()
    sandbox = _sandbox(runner.root)
    if not sandbox.status()["python_ready"]:
        return {"status": "error", "error_kind": "env", "error": "execution sandbox not initialised (Settings → Automation)",
                "steps": [], "iterations": 0, "duration_ms": 0}
    env = runner.env
    headers = dict(env.headers)
    if env.default_profile and env.default_profile in env.profiles:
        try:
            token = await runner._acquire(env.profiles[env.default_profile])
            headers.update(token.headers)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error_kind": "auth", "error": str(exc), "steps": [], "iterations": 0, "duration_ms": 0}
    base = env.services.get("default") or next(iter(env.services.values()), "")
    data = {
        "base_url": base,
        "services": env.services,
        "variables": env.variables,
        "headers": headers,
        "allowed_hosts": sorted(env.policy.allowed_hosts),
        "allow_entries": [e for e in env.policy.allow_entries if "/" not in e],
    }
    workdir = sandbox.make_workdir(runner.run_id or f"apidbg{int(time.time())}", f"case{case_row.get('id')}")
    try:
        helper_dir = workdir
        (helper_dir / "apiauto.py").write_text(_HELPER, encoding="utf-8")
        (workdir / "ctx.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        (workdir / "case.py").write_text(str(case_row.get("content") or ""), encoding="utf-8")
        for name in ("apiauto.py", "ctx.json", "case.py"):
            _chown(workdir / name, workdir)
        (workdir / "ctx.json").chmod(0o600)
        code, output, reason = await sandbox.run([str(sandbox.python_bin), "case.py"], cwd=workdir,
                                                 env=sandbox.base_env(workdir, {"PYTHONPATH": str(workdir)}),
                                                 cancel=runner.cancel)
        result: dict[str, Any] = {}
        if (workdir / "result.json").exists():
            try:
                result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                result = {}
        secrets = runner.secrets + [v for v in headers.values() if len(v) > 8]
        steps = []
        for i, s in enumerate(result.get("steps") or []):
            if "check" in s:
                steps.append({"iteration": 0, "phase": "step", "index": i, "name": s["check"], "status": "passed" if s["passed"] else "failed",
                              "assertions": [{"type": "script", "passed": s["passed"], "message": s["check"]}], "method": "", "url": "",
                              "request": {}, "response": {}, "timings": {}, "extracted": {}, "curl": "", "error_kind": "" if s["passed"] else "assertion",
                              "error": "" if s["passed"] else s["check"]})
            else:
                steps.append({"iteration": 0, "phase": "step", "index": i, "name": f"{s['method']} {mask_text(s['url'], secrets)}",
                              "status": "passed", "method": s["method"], "url": mask_text(s["url"], secrets), "request": {},
                              "response": {"status": s["status"], "text": mask_text(s.get("body") or "", secrets)},
                              "timings": {"total_ms": s.get("elapsed_ms")}, "assertions": [], "extracted": {}, "curl": "",
                              "error_kind": "", "error": ""})
        log = mask_text(output, secrets)[-4000:]
        if reason == "cancelled":
            status, kind, error = "cancelled", "", ""
        elif reason == "timeout":
            status, kind, error = "error", "env", "python case timed out"
        elif result.get("fails"):
            status, kind, error = "failed", "assertion", "; ".join(result["fails"])[:2000]
        elif code != 0:
            kind = "blocked" if "egress blocked" in output else ("env" if "URLError" in output or "timed out" in output else "case")
            status, error = "error" if kind != "case" else "failed", log.strip().splitlines()[-1] if log.strip() else "script failed"
        else:
            status, kind, error = "passed", "", ""
        return {"status": status, "error_kind": kind, "error": error, "steps": steps, "iterations": 1, "log": log,
                "duration_ms": round((time.time() - started) * 1000, 1),
                "stats": {"steps": len(steps), "passed": sum(1 for s in steps if s["status"] == "passed"),
                          "failed": sum(1 for s in steps if s["status"] != "passed"), "assertions_failed": len(result.get("fails") or [])}}
    finally:
        sandbox.cleanup(workdir)


__all__ = ["run_python_case", "run_script_assertion"]
