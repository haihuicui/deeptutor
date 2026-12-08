"""ApiEngine — executes DSL cases with httpx (REST + GraphQL).

Pipeline per step (design §6.1)::

    when → render template → resolve URL (service map) → auth injection →
    safety gates (egress / production) → QPS limiter → send (network retries,
    401 refresh, manual redirects) → extract → assertions → contract check →
    evidence (masked request / response, timings, curl, variables)

The engine never resolves the current user — callers pass the store and the
user's webauto root explicitly, exactly like the web execution engine.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import shlex
import time
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

import httpx

from deeptutor.services.apiauto import security
from deeptutor.services.apiauto import envelope as envelope_mod
from deeptutor.services.apiauto.assertions import AssertionContext, evaluate, schema_errors
from deeptutor.services.apiauto.dsl import DslError, parse_case
from deeptutor.services.apiauto.expr import (
    MISSING,
    TemplateError,
    eval_condition,
    jsonpath_first,
    render,
)
from deeptutor.services.apiauto.settings import load_api_settings

logger = logging.getLogger(__name__)

_SENSITIVE_HEADER = re.compile(r"auth|token|cookie|secret|api[-_]?key|session|passw|signature", re.I)
_SENSITIVE_KEY = re.compile(r"passw|secret|token|api[-_]?key|credential|private", re.I)
_TRANSIENT_STATUS = {502, 503, 504}
# Test hook: an ``httpx.MockTransport`` installed here is used by every runner
# that was not given an explicit transport.
DEFAULT_TRANSPORT: httpx.AsyncBaseTransport | None = None


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


@dataclass
class AuthProfile:
    id: int
    name: str
    kind: str
    config: dict[str, Any]
    secrets: dict[str, Any]
    ttl_s: int = 1800
    updated_at: float = 0.0


@dataclass
class ApiEnvironment:
    env_id: int | None = None
    env_name: str = ""
    app_id: int | None = None
    base_url: str = ""
    services: dict[str, str] = field(default_factory=dict)
    variables: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    protection: str = "normal"
    qps_limit: float = 5.0
    timeout_s: float = 30.0
    verify_tls: bool = True
    policy: security.EgressPolicy = field(default_factory=lambda: security.EgressPolicy(allowed_hosts=[]))
    profiles: dict[str, AuthProfile] = field(default_factory=dict)
    default_profile: str | None = None
    approvals: list[dict[str, Any]] = field(default_factory=list)
    service_ids: list[int] = field(default_factory=list)
    service_names: dict[int, str] = field(default_factory=dict)
    db_key: str = ""
    # business response envelopes by service name (see envelope.py)
    envelopes: dict[str, dict[str, Any]] = field(default_factory=dict)

    def secrets(self) -> list[str]:
        out: list[str] = []
        for p in self.profiles.values():
            for v in p.secrets.values():
                if isinstance(v, str) and len(v) >= 4:
                    out.append(v)
        return out


def load_environment(store: Any, webauto_root: Path, env_id: int | None, *, app_id: int | None = None) -> ApiEnvironment:
    """Assemble the run-time environment (decrypts auth-profile secrets)."""
    from deeptutor.services.webauto import vault

    settings = load_api_settings()
    if not env_id and app_id is not None:
        # no explicit environment → the application's default (or only) environment
        try:
            app_envs = store.list_envs(app_id=app_id)
        except Exception:  # noqa: BLE001
            app_envs = []
        if app_envs:
            env_id = int(app_envs[0]["id"])
    env = store.get_env(int(env_id)) if env_id else None
    config = store.api_get_env_config(int(env_id)) if env_id else store.api_get_env_config(0)
    if env and app_id is None:
        app_id = env.get("app_id")
    services_rows = store.api_list_services(app_id) if app_id is not None else store.api_list_services()
    base_url = (env or {}).get("base_url", "").rstrip("/")
    services: dict[str, str] = {}
    for row in services_rows:
        url = (config.get("services") or {}).get(row["name"])
        if not url and base_url:
            url = base_url + (row.get("base_path") or "")
        if not url:
            url = (row.get("meta") or {}).get("suggested_url") or ""
        if url:
            services[row["name"]] = url.rstrip("/")
    for name, url in (config.get("services") or {}).items():
        services.setdefault(name, str(url).rstrip("/"))
    if base_url:
        services.setdefault("default", base_url)
    variables = {**((env or {}).get("variables") or {}), **(config.get("variables") or {})}

    profiles: dict[str, AuthProfile] = {}
    default_profile = None
    allowed_hosts = {security.host_of(base_url)} | {security.host_of(u) for u in services.values()}
    if env_id:
        for p in store.api_list_auth_profiles(int(env_id), with_secret=True):
            raw = vault.decrypt(webauto_root, p.get("secret_enc") or "") if p.get("secret_enc") else ""
            try:
                secrets = json.loads(raw) if raw.strip().startswith("{") else ({"value": raw} if raw else {})
            except json.JSONDecodeError:
                secrets = {"value": raw}
            profiles[p["name"]] = AuthProfile(
                id=p["id"], name=p["name"], kind=p["kind"], config=p["config"], secrets=secrets,
                ttl_s=int(p["ttl_s"] or 1800), updated_at=float(p.get("updated_at") or 0),
            )
            if p["is_default"]:
                default_profile = p["name"]
            token_url = (p["config"] or {}).get("token_url")
            if token_url:
                allowed_hosts.add(security.host_of(str(token_url)))
    policy = security.EgressPolicy(
        allowed_hosts={h for h in allowed_hosts if h},
        allow_entries=list(config.get("egress_allow") or []) + list(settings.get("egress_allow") or []),
        allow_private=bool(config.get("allow_private")),
    )
    return ApiEnvironment(
        env_id=int(env_id) if env_id else None,
        env_name=(env or {}).get("name", ""),
        app_id=app_id,
        base_url=base_url,
        services=services,
        variables=variables,
        headers=dict(config.get("headers") or {}),
        protection=str(config.get("protection") or "normal"),
        qps_limit=float(config.get("qps_limit") or 5),
        timeout_s=float(config.get("timeout_s") or 30),
        verify_tls=bool(config.get("verify_tls", True)),
        policy=policy,
        profiles=profiles,
        default_profile=default_profile,
        approvals=store.api_active_approvals(int(env_id)) if env_id else [],
        service_ids=[r["id"] for r in services_rows],
        service_names={r["id"]: r["name"] for r in services_rows},
        db_key=str(getattr(store, "db_path", "")),
        envelopes={r["name"]: e for r in services_rows if (e := envelope_mod.normalize((r.get("meta") or {}).get("envelope")))},
    )


# ---------------------------------------------------------------------------
# QPS limiter (process-wide, per environment)
# ---------------------------------------------------------------------------


class _Bucket:
    def __init__(self, rate: float) -> None:
        self.rate = max(0.2, rate)
        self.capacity = max(1.0, self.rate)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self.lock = asyncio.Lock()

    async def take(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


_buckets: dict[tuple[str, int | None], _Bucket] = {}


def _bucket(env: ApiEnvironment) -> _Bucket:
    key = (env.db_key, env.env_id)
    bucket = _buckets.get(key)
    if bucket is None or abs(bucket.rate - max(0.2, env.qps_limit)) > 1e-6:
        bucket = _Bucket(env.qps_limit)
        _buckets[key] = bucket
    return bucket


# ---------------------------------------------------------------------------
# Auth token cache (process-wide)
# ---------------------------------------------------------------------------


@dataclass
class AuthToken:
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    expires_at: float = 0.0
    secrets: list[str] = field(default_factory=list)


_token_cache: dict[tuple[str, int, float], AuthToken] = {}


def clear_token_cache() -> None:
    _token_cache.clear()


class AuthError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def mask_headers(headers: dict[str, str], secrets: list[str]) -> dict[str, str]:
    out = {}
    for k, v in headers.items():
        if _SENSITIVE_HEADER.search(k):
            v = str(v)
            out[k] = (v[:6] + "***") if len(v) > 12 else "***"
        else:
            out[k] = mask_text(str(v), secrets)
    return out


def mask_text(text: str, secrets: list[str]) -> str:
    for s in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        text = text.replace(s, "***")
    return text


def mask_obj(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if _SENSITIVE_KEY.search(str(k)) and isinstance(v, (str, int)) and v not in ("", None) else mask_obj(v, secrets))
                for k, v in value.items()}
    if isinstance(value, list):
        return [mask_obj(v, secrets) for v in value]
    if isinstance(value, str):
        return mask_text(value, secrets)
    return value


def to_curl(method: str, url: str, headers: dict[str, str], body: bytes | None, secrets: list[str]) -> str:
    parts = ["curl", "-X", method, shlex.quote(mask_text(url, secrets))]
    for k, v in mask_headers(headers, secrets).items():
        if k.lower() in ("content-length", "host", "accept-encoding", "connection", "user-agent"):
            continue
        parts += ["-H", shlex.quote(f"{k}: {v}")]
    if body:
        text = body.decode("utf-8", errors="replace")
        try:
            text = json.dumps(mask_obj(json.loads(text), secrets), ensure_ascii=False)
        except (json.JSONDecodeError, ValueError):
            text = mask_text(text, secrets)
        parts += ["--data-raw", shlex.quote(text[:20_000])]
    return " ".join(parts)


def path_regex(template: str) -> re.Pattern[str]:
    escaped = re.escape(template.rstrip("/") or "/")
    return re.compile("^" + re.sub(r"\\\{[^}/]+\\\}", r"[^/]+", escaped) + "/?$")


def _parse_body(resp: httpx.Response) -> tuple[Any, str]:
    text = resp.text if resp.content else ""
    ctype = resp.headers.get("content-type", "")
    body: Any = None
    if text and ("json" in ctype or text.lstrip()[:1] in ("{", "[")):
        try:
            body = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            body = None
    return body, text


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode("utf-8", errors="ignore"), True


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


class CaseRunner:
    """Runs one case against one environment and returns structured evidence."""

    def __init__(
        self,
        store: Any,
        webauto_root: Path,
        env: ApiEnvironment,
        *,
        run_id: str = "",
        case_id: int | None = None,
        cancel: asyncio.Event | None = None,
        record_baselines: bool = False,
        actor: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.store = store
        self.root = Path(webauto_root)
        self.env = env
        self.run_id = run_id
        self.case_id = case_id
        self.cancel = cancel
        self.record_baselines = record_baselines
        self.actor = actor
        self.transport = transport
        self.settings = load_api_settings()
        self.secrets: list[str] = env.secrets()
        self._client: httpx.AsyncClient | None = None
        self._defs_cache: list[dict[str, Any]] | None = None

    # -- lifecycle -------------------------------------------------------
    async def __aenter__(self) -> "CaseRunner":
        self._client = httpx.AsyncClient(
            verify=self.env.verify_tls, follow_redirects=False, timeout=self.env.timeout_s,
            transport=self.transport or DEFAULT_TRANSPORT,
            headers={"User-Agent": "DeepTutor-ApiAuto/1.0"},
        )
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- public ----------------------------------------------------------
    async def run_case(self, case_row: dict[str, Any], *, dataset_rows: list[dict[str, Any]] | None = None,
                       row_index: int | None = None, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.time()
        if self._client is None:
            async with self:
                return await self.run_case(case_row, dataset_rows=dataset_rows, row_index=row_index, variables=variables)
        if case_row.get("kind") == "python":
            from deeptutor.services.apiauto.python_case import run_python_case

            return await run_python_case(self, case_row)
        try:
            case = parse_case(case_row.get("content") or "")
        except DslError as exc:
            return {"status": "error", "error_kind": "case", "error": str(exc), "issues": exc.issues, "steps": [],
                    "iterations": 0, "duration_ms": 0}
        rows: list[dict[str, Any]] = list(case.get("data") or [])
        if dataset_rows:
            rows = list(dataset_rows)
        if row_index is not None and rows:
            rows = [rows[min(max(0, row_index), len(rows) - 1)]]
        if not rows:
            rows = [{}]
        timeout = float(case.get("timeout_s") or 0) or 300.0
        all_steps: list[dict[str, Any]] = []
        verdicts: list[str] = []
        kinds: list[str] = []
        errors: list[str] = []
        final_vars: dict[str, Any] = {}
        for iteration, row in enumerate(rows):
            if self.cancel is not None and self.cancel.is_set():
                verdicts.append("cancelled")
                break
            try:
                result = await asyncio.wait_for(
                    self._run_iteration(case, case_row, row, iteration, variables or {}), timeout=timeout
                )
            except asyncio.TimeoutError:
                result = {"status": "error", "error_kind": "env", "error": f"case timed out after {timeout:.0f}s",
                          "steps": [], "variables": {}}
            all_steps.extend(result["steps"])
            verdicts.append(result["status"])
            if result.get("error_kind"):
                kinds.append(result["error_kind"])
            if result.get("error"):
                errors.append((f"[row {iteration + 1}] " if len(rows) > 1 else "") + result["error"])
            final_vars = result.get("variables") or {}
        if "cancelled" in verdicts:
            status = "cancelled"
        elif "error" in verdicts:
            status = "error"
        elif "failed" in verdicts:
            status = "failed"
        else:
            status = "passed"
        failed_asserts = sum(1 for s in all_steps for a in s.get("assertions") or [] if not a.get("passed"))
        return {
            "status": status,
            "error_kind": kinds[0] if kinds else "",
            "error": "\n".join(errors)[:4000],
            "steps": all_steps,
            "iterations": len(rows),
            "duration_ms": round((time.time() - started) * 1000, 1),
            "stats": {
                "steps": sum(1 for s in all_steps if s["phase"] == "step"),
                "passed": sum(1 for s in all_steps if s["status"] == "passed"),
                "failed": sum(1 for s in all_steps if s["status"] in ("failed", "error")),
                "assertions_failed": failed_asserts,
            },
            "variables": mask_obj(final_vars, self.secrets),
        }

    # -- iteration -------------------------------------------------------
    def _base_ctx(self, case: dict[str, Any], row: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
        prefix = f"at_{(self.run_id or 'dbg')[-8:]}_"
        ctx: dict[str, Any] = {}
        ctx.update(self.env.variables)
        ctx["env"] = dict(self.env.variables)
        ctx["svc"] = dict(self.env.services)
        ctx["run"] = {"id": self.run_id or "debug", "prefix": prefix}
        ctx["__prefix__"] = prefix
        ctx.update(extra)
        case_vars = render(case.get("variables") or {}, ctx, strict=False)
        ctx.update(case_vars)
        ctx.update(render(row or {}, ctx, strict=False))
        return ctx

    async def _run_iteration(self, case: dict[str, Any], case_row: dict[str, Any], row: dict[str, Any],
                             iteration: int, extra: dict[str, Any]) -> dict[str, Any]:
        ctx = self._base_ctx(case, row, extra)
        steps_out: list[dict[str, Any]] = []
        status, error_kind, error = "passed", "", ""
        default_service = case.get("service") or (
            self.env.service_names.get(int(case_row["service_id"])) if case_row.get("service_id") else None
        )
        case_auth = case.get("auth")
        for phase in ("setup", "steps"):
            for index, step in enumerate(case.get(phase) or []):
                if self.cancel is not None and self.cancel.is_set():
                    return {"status": "cancelled", "steps": steps_out, "variables": ctx}
                res = await self.run_step(step, ctx, phase="step" if phase == "steps" else phase, index=index, iteration=iteration,
                                          default_service=default_service, case_auth=case_auth)
                steps_out.append(res)
                if res["status"] in ("failed", "error"):
                    status = "error" if res["status"] == "error" else "failed"
                    error_kind = res.get("error_kind") or ("assertion" if status == "failed" else "case")
                    error = f"{res['name']}: {res.get('error') or self._first_failed(res)}"
                    break
            if status != "passed":
                break
        for index, step in enumerate(case.get("teardown") or []):
            res = await self.run_step(step, ctx, phase="teardown", index=index, iteration=iteration,
                                      default_service=default_service, case_auth=case_auth)
            steps_out.append(res)
        return {"status": status, "error_kind": error_kind, "error": error, "steps": steps_out, "variables": _public_vars(ctx)}

    @staticmethod
    def _first_failed(step: dict[str, Any]) -> str:
        for a in step.get("assertions") or []:
            if not a.get("passed"):
                return f"[{a.get('type')}] {a.get('message', '')}"
        return step.get("error") or "failed"

    # -- step ------------------------------------------------------------
    async def run_step(self, step: dict[str, Any], ctx: dict[str, Any], *, phase: str = "step", index: int = 0,
                       iteration: int = 0, default_service: str | None = None, case_auth: Any = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "iteration": iteration, "phase": phase, "index": index, "name": str(step.get("name") or f"step {index + 1}"),
            "api_def_id": None, "method": "", "url": "", "request": {}, "response": {}, "timings": {},
            "assertions": [], "extracted": {}, "curl": "", "status": "passed", "error_kind": "", "error": "",
            "contract": [], "retried": 0,
        }
        if "when" in step and not eval_condition(step["when"], ctx):
            out["status"] = "skipped"
            return out
        if step.get("sleep_ms"):
            await asyncio.sleep(min(float(step["sleep_ms"]), 30_000) / 1000)
        req_spec = dict(step.get("request") or {})
        try:
            req = render(req_spec, ctx, strict=True)
        except TemplateError as exc:
            out.update(status="error", error_kind="case", error=str(exc), method=str(req_spec.get("method") or ""),
                       url=str(req_spec.get("url") or ""))
            return out
        method = str(req.get("method") or "GET").upper()
        try:
            url = self._resolve_url(str(req.get("url") or ""), req.get("path_params") or {}, default_service)
        except ValueError as exc:
            out.update(status="error", error_kind="case", error=str(exc), method=method)
            return out
        out["method"], out["url"] = method, mask_text(url, self.secrets)
        api_def = self._bind_def(step.get("api"), method, url, default_service)
        if api_def:
            out["api_def_id"] = api_def["id"]

        headers = {**{k: str(v) for k, v in self.env.headers.items()}}
        headers.update({str(k): str(v) for k, v in (req.get("headers") or {}).items() if v is not None})
        params = {str(k): v for k, v in (req.get("params") or {}).items() if v is not None}
        content: bytes | None = None
        if req.get("graphql"):
            gql = req["graphql"]
            payload = {"query": gql.get("query"), "variables": gql.get("variables") or {}}
            if gql.get("operation_name"):
                payload["operationName"] = gql["operation_name"]
            content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif "json" in req and req["json"] is not None:
            content = json.dumps(req["json"], ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif req.get("form") is not None:
            content = urlencode({k: ("" if v is None else (json.dumps(v) if isinstance(v, (dict, list)) else str(v)))
                                 for k, v in req["form"].items()}, doseq=True).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif req.get("body") is not None:
            content = str(req["body"]).encode("utf-8")

        # auth
        auth_name = step.get("auth", case_auth if case_auth is not None else self.env.default_profile)
        if str(auth_name or "").lower() == "default":
            auth_name = self.env.default_profile
        token: AuthToken | None = None
        if auth_name and str(auth_name).lower() != "none":
            profile = self.env.profiles.get(str(auth_name))
            if profile is None:
                out.update(status="error", error_kind="case", error=f"auth profile '{auth_name}' is not defined in this environment")
                return out
            try:
                token = await self._acquire(profile)
            except security.EgressDenied as exc:
                out.update(status="error", error_kind="blocked", error=f"auth: {exc}")
                return out
            except AuthError as exc:
                out.update(status="error", error_kind="auth", error=str(exc))
                return out

        timeout = float(req.get("timeout_s") or self.env.timeout_s)
        try:
            approval = security.check_method(method, protection=self.env.protection, approvals=self.env.approvals,
                                             case_id=self.case_id)
            if approval and self.store is not None:
                self.store.api_audit(self.actor or "system", "production_write", f"env:{self.env.env_id}",
                                     {"method": method, "url": out["url"], "approval_id": approval["id"], "case_id": self.case_id})
            resp, timings, sent, retried = await self._send(method, url, headers, params, content, token, timeout,
                                                            auth_profile=self.env.profiles.get(str(auth_name)) if auth_name else None)
        except security.EgressDenied as exc:
            out.update(status="error", error_kind="blocked", error=str(exc))
            out["request"] = self._request_evidence(method, url, headers, params, content, token)
            return out
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            out.update(status="error", error_kind="env", error=f"{type(exc).__name__}: {exc}"[:500])
            out["request"] = self._request_evidence(method, url, headers, params, content, token)
            out["curl"] = to_curl(method, self._full_url(url, params, token), self._final_headers(headers, token), content, self.secrets)
            return out
        except AuthError as exc:
            out.update(status="error", error_kind="auth", error=str(exc))
            return out
        out["retried"] = retried
        out["timings"] = timings
        body, text = _parse_body(resp)
        limit = int(self.settings.get("max_body_bytes") or 65536)
        shown, truncated = _truncate(text, limit)
        out["request"] = self._request_evidence(method, str(sent.url), dict(sent.headers), {}, sent.content or None, None)
        out["url"] = mask_text(str(sent.url), self.secrets)
        out["curl"] = to_curl(method, str(sent.url), dict(sent.headers), sent.content or None, self.secrets)
        resp_headers = dict(resp.headers)
        out["response"] = {
            "status": resp.status_code,
            "reason": resp.reason_phrase,
            "headers": mask_headers(resp_headers, self.secrets),
            "body": mask_obj(body, self.secrets) if body is not None else None,
            "text": None if body is not None else mask_text(shown, self.secrets),
            "size": len(resp.content or b""),
            "truncated": truncated,
            "content_type": resp.headers.get("content-type", ""),
        }

        # extract
        extracted: dict[str, Any] = {}
        extract_errors: list[str] = []
        for var, spec in (step.get("extract") or {}).items():
            value = _extract(spec, resp, body, text)
            if value is MISSING:
                extract_errors.append(f"{var} ← {spec}")
                ctx[str(var)] = None
            else:
                ctx[str(var)] = value
                extracted[str(var)] = value
        out["extracted"] = mask_obj(extracted, self.secrets)

        # assertions
        latency = float(timings.get("total_ms") or 0)
        step_key = f"{phase}:{index}:{out['name']}"
        actx = AssertionContext(
            status=resp.status_code, headers=resp_headers, body=body, text=text, latency_ms=latency, variables=ctx,
            schema_for_status=(lambda code: response_schema(api_def, code)) if api_def else None,
            snapshot_get=(lambda key: self.store.api_get_snapshot(self.case_id, key)) if self.case_id and self.store else None,
            snapshot_put=(lambda key, val: self.store.api_put_snapshot(self.case_id, key, val)) if self.case_id and self.store else None,
            script_runner=self._script_runner(), step_key=step_key,
        )
        results = []
        for a in step.get("assert") or []:
            results.append(await evaluate(a, actx))
        service_name = self.env.service_names.get(api_def["service_id"]) if api_def else None
        env_cfg = self.env.envelopes.get(service_name or default_service or "")
        if env_cfg and phase != "teardown":
            results = envelope_mod.check_step(env_cfg, step, resp.status_code, body, results)
        out["assertions"] = [mask_obj(r, self.secrets) for r in results]
        # contract (non-failing): documented response schema for this status
        if api_def and body is not None:
            schema = response_schema(api_def, resp.status_code)
            if schema:
                out["contract"] = schema_errors(schema, body)[:5]
            elif str(resp.status_code) not in (api_def.get("responses") or {}) and (api_def.get("responses") or {}) and \
                    "default" not in (api_def.get("responses") or {}):
                out["contract"] = [f"status {resp.status_code} is not documented"]
        failed = [r for r in results if not r.get("passed")]
        if failed:
            out["status"] = "failed"
            out["error_kind"] = "assertion"
            out["error"] = "; ".join(f"[{r.get('type')}] {r.get('message', '')}" for r in failed[:3])[:2000]
        elif extract_errors and phase != "teardown":
            out["status"] = "failed"
            out["error_kind"] = "case"
            out["error"] = "extraction failed: " + "; ".join(extract_errors)[:500]
        if self.record_baselines and self.store is not None and self.env.env_id and api_def:
            try:
                self.store.api_record_latency(f"{api_def['method']} {api_def['path']}", self.env.env_id, latency)
            except Exception:  # noqa: BLE001
                logger.debug("latency baseline update failed", exc_info=True)
        return out

    # -- request plumbing --------------------------------------------------
    def _resolve_url(self, raw: str, path_params: dict[str, Any], default_service: str | None) -> str:
        url = raw.strip()
        for k, v in (path_params or {}).items():
            if v is None or str(v).strip() in ("", "None", "null") or ("{{" in str(v)):
                raise ValueError(f"path parameter '{k}' is empty (missing variable?)")
            url = url.replace("{" + str(k) + "}", quote(str(v), safe=""))
        unresolved = re.findall(r"\{([A-Za-z_][\w-]*)\}", url.split("?")[0])
        if unresolved:
            raise ValueError(f"path parameter(s) not provided: {', '.join(unresolved)}")
        if url.startswith(("http://", "https://")):
            return url
        base = ""
        if default_service and default_service in self.env.services:
            base = self.env.services[default_service]
        elif len([k for k in self.env.services if k != "default"]) == 1:
            base = next(v for k, v in self.env.services.items() if k != "default")
        elif "default" in self.env.services:
            base = self.env.services["default"]
        if not base:
            raise ValueError(f"relative URL '{raw}' but the environment has no base URL / service address")
        if not url:
            return base
        return base.rstrip("/") + "/" + url.lstrip("/")

    def _defs(self) -> list[dict[str, Any]]:
        if self._defs_cache is None:
            if self.store is None or not self.env.service_ids:
                self._defs_cache = []
            else:
                self._defs_cache = [d for d in self.store.api_list_defs(app_id=self.env.app_id)] if self.env.app_id is not None \
                    else self.store.api_list_defs()
        return self._defs_cache

    def _bind_def(self, api: Any, method: str, url: str, default_service: str | None) -> dict[str, Any] | None:
        defs = self._defs()
        if not defs:
            return None
        if api:
            m, _, p = str(api).strip().partition(" ")
            for d in defs:
                if d["method"] == m.upper() and d["path"] == p.strip():
                    return d
        path = urlsplit(url).path
        for d in defs:
            if d["method"] != method:
                continue
            svc_url = self.env.services.get(d.get("service_name") or "", "")
            base_path = urlsplit(svc_url).path.rstrip("/") if svc_url else ""
            rel = path[len(base_path):] if base_path and path.startswith(base_path) else path
            if path_regex(d["path"]).match(rel):
                return d
        return None

    def _final_headers(self, headers: dict[str, str], token: AuthToken | None) -> dict[str, str]:
        out = dict(headers)
        if token:
            out.update(token.headers)
            if token.cookies:
                cookie = "; ".join(f"{k}={v}" for k, v in token.cookies.items())
                out["Cookie"] = (out.get("Cookie", "") + "; " + cookie).strip("; ")
        return out

    def _full_url(self, url: str, params: dict[str, Any], token: AuthToken | None) -> str:
        merged = dict(params)
        if token:
            merged.update(token.params)
        if not merged:
            return url
        sep = "&" if "?" in url else "?"
        return url + sep + urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in merged.items()}, doseq=True)

    def _request_evidence(self, method: str, url: str, headers: dict[str, str], params: dict[str, Any],
                          content: bytes | None, token: AuthToken | None) -> dict[str, Any]:
        body_text = (content or b"").decode("utf-8", errors="replace")
        body: Any = None
        try:
            body = json.loads(body_text) if body_text.strip()[:1] in ("{", "[") else None
        except (json.JSONDecodeError, ValueError):
            body = None
        return {
            "method": method,
            "url": mask_text(url, self.secrets),
            "headers": mask_headers(self._final_headers(headers, token), self.secrets),
            "params": mask_obj(params, self.secrets),
            "body": mask_obj(body, self.secrets) if body is not None else None,
            "text": None if body is not None else mask_text(body_text[:20_000], self.secrets) or None,
        }

    async def _send(self, method: str, url: str, headers: dict[str, str], params: dict[str, Any], content: bytes | None,
                    token: AuthToken | None, timeout: float, *, auth_profile: AuthProfile | None = None
                    ) -> tuple[httpx.Response, dict[str, Any], httpx.Request, int]:
        retries = int(self.settings.get("network_retries") or 0)
        refreshed = False
        attempt = 0
        while True:
            full = self._full_url(url, params, token)
            final_headers = self._final_headers(headers, token)
            try:
                resp, timings, sent = await self._send_once(method, full, final_headers, content, timeout)
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt < retries:
                    attempt += 1
                    await asyncio.sleep(0.5 * attempt)
                    continue
                raise
            if resp.status_code in _TRANSIENT_STATUS and attempt < retries:
                attempt += 1
                await asyncio.sleep(0.5 * attempt)
                continue
            if resp.status_code == 401 and auth_profile is not None and auth_profile.kind in ("login", "oauth2") and not refreshed:
                refreshed = True
                token = await self._acquire(auth_profile, force=True)
                continue
            return resp, timings, sent, attempt

    async def _send_once(self, method: str, url: str, headers: dict[str, str], content: bytes | None, timeout: float
                         ) -> tuple[httpx.Response, dict[str, Any], httpx.Request]:
        assert self._client is not None
        marks: dict[str, float] = {}

        async def trace(event: str, info: dict[str, Any]) -> None:
            marks[event] = time.perf_counter()

        current_url, current_method, current_content = url, method, content
        hops = 0
        started = time.perf_counter()
        while True:
            await asyncio.to_thread(self.env.policy.check, current_url)
            await _bucket(self.env).take()
            request = self._client.build_request(current_method, current_url, headers=headers, content=current_content,
                                                 timeout=timeout, extensions={"trace": trace})
            t0 = time.perf_counter()
            resp = await self._client.send(request)
            await resp.aread()
            t_end = time.perf_counter()
            if resp.is_redirect and hops < 5 and resp.headers.get("location"):
                hops += 1
                current_url = urljoin(current_url, resp.headers["location"])
                if resp.status_code in (301, 302, 303) and current_method not in ("GET", "HEAD"):
                    current_method, current_content = "GET", None
                continue
            break

        def span(a: str, b: str) -> float | None:
            if a in marks and b in marks:
                return round((marks[b] - marks[a]) * 1000, 1)
            return None

        timings = {
            "total_ms": round((t_end - started) * 1000, 1),
            "connect_ms": span("connection.connect_tcp.started", "connection.connect_tcp.complete"),
            "tls_ms": span("connection.start_tls.started", "connection.start_tls.complete"),
            "send_ms": span("http11.send_request_headers.started", "http11.send_request_body.complete")
            or span("http2.send_request_headers.started", "http2.send_request_body.complete"),
            "ttfb_ms": round((marks.get("http11.receive_response_headers.complete", marks.get("http2.receive_response_headers.complete", t_end)) - t0) * 1000, 1),
            "download_ms": span("http11.receive_response_body.started", "http11.receive_response_body.complete"),
            "redirects": hops,
        }
        return resp, timings, request

    # -- auth ------------------------------------------------------------
    async def _acquire(self, profile: AuthProfile, *, force: bool = False) -> AuthToken:
        kind = profile.kind
        cfg = profile.config or {}
        sec = profile.secrets or {}
        if kind == "none":
            return AuthToken()
        if kind == "basic":
            user = str(cfg.get("username") or sec.get("username") or "")
            pwd = str(sec.get("password") or sec.get("value") or "")
            raw = base64.b64encode(f"{user}:{pwd}".encode()).decode()
            self._remember(raw, pwd)
            return AuthToken(headers={"Authorization": f"Basic {raw}"})
        if kind == "bearer":
            tok = str(sec.get("token") or sec.get("value") or "")
            self._remember(tok)
            header = str(cfg.get("header") or "Authorization")
            prefix = cfg.get("prefix", "Bearer ")
            return AuthToken(headers={header: f"{prefix}{tok}"})
        if kind == "apikey":
            key = str(sec.get("key") or sec.get("value") or "")
            self._remember(key)
            name = str(cfg.get("name") or "X-API-Key")
            if str(cfg.get("in") or "header") == "query":
                return AuthToken(params={name: key})
            return AuthToken(headers={name: f"{cfg.get('prefix', '')}{key}"})
        cache_key = (self.env.db_key, profile.id, profile.updated_at)
        cached = _token_cache.get(cache_key)
        if cached and not force and cached.expires_at > time.time():
            for s in cached.secrets:
                self._remember(s)
            return cached
        if kind == "oauth2":
            token = await self._oauth2(profile)
        elif kind == "login":
            token = await self._login_flow(profile)
        else:
            raise AuthError(f"unsupported auth kind: {kind}")
        _token_cache[cache_key] = token
        if self.store is not None and force:
            try:
                self.store.api_audit(self.actor or "system", "auth_refresh", f"auth:{profile.id}", {"reason": "401"})
            except Exception:  # noqa: BLE001
                pass
        return token

    def _remember(self, *values: str) -> None:
        for v in values:
            if v and len(v) >= 4 and v not in self.secrets:
                self.secrets.append(v)

    async def _oauth2(self, profile: AuthProfile) -> AuthToken:
        cfg, sec = profile.config, profile.secrets
        grant = str(cfg.get("grant") or "client_credentials")
        form = {"grant_type": grant, "client_id": str(cfg.get("client_id") or "")}
        if sec.get("client_secret"):
            form["client_secret"] = str(sec["client_secret"])
        if cfg.get("scope"):
            form["scope"] = str(cfg["scope"])
        if grant == "password":
            form["username"] = str(cfg.get("username") or "")
            form["password"] = str(sec.get("password") or "")
        self._remember(str(sec.get("client_secret") or ""), str(sec.get("password") or ""))
        token_url = str(cfg.get("token_url") or "")
        if not token_url:
            raise AuthError("oauth2 profile needs token_url")
        try:
            resp, _t, _r = await self._send_once("POST", token_url, {"Content-Type": "application/x-www-form-urlencoded",
                                                                     "Accept": "application/json"},
                                                 urlencode(form).encode(), self.env.timeout_s)
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            raise AuthError(f"token endpoint unreachable: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthError(f"token endpoint returned {resp.status_code}: {mask_text(resp.text[:200], self.secrets)}")
        data = resp.json() if resp.content else {}
        access = str(data.get("access_token") or "")
        if not access:
            raise AuthError("token endpoint returned no access_token")
        self._remember(access)
        ttl = min(float(data.get("expires_in") or profile.ttl_s), float(profile.ttl_s)) * 0.9
        return AuthToken(headers={"Authorization": f"{data.get('token_type', 'Bearer').capitalize()} {access}"},
                         expires_at=time.time() + ttl, secrets=[access])

    async def _login_flow(self, profile: AuthProfile) -> AuthToken:
        """Call the login API → extract the token → inject it (design §6.2)."""
        cfg, sec = profile.config, profile.secrets
        ctx = {**self.env.variables, "env": dict(self.env.variables), "svc": dict(self.env.services),
               "secret": sec, **{k: v for k, v in (cfg.get("variables") or {}).items()}}
        self._remember(*[str(v) for v in sec.values() if isinstance(v, str)])
        req_spec = cfg.get("request") or {}
        try:
            req = render(req_spec, ctx, strict=True)
            url = self._resolve_url(str(req.get("url") or ""), {}, cfg.get("service"))
        except (TemplateError, ValueError) as exc:
            raise AuthError(f"login request: {exc}") from exc
        method = str(req.get("method") or "POST").upper()
        headers = {str(k): str(v) for k, v in (req.get("headers") or {}).items()}
        headers = {**self.env.headers, **headers}
        content = None
        if req.get("json") is not None:
            content = json.dumps(req["json"], ensure_ascii=False).encode()
            headers.setdefault("Content-Type", "application/json")
        elif req.get("form") is not None:
            content = urlencode({k: str(v) for k, v in req["form"].items()}).encode()
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        if req.get("params"):
            url = self._full_url(url, req["params"], None)
        try:
            resp, _t, _r = await self._send_once(method, url, headers, content, self.env.timeout_s)
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            raise AuthError(f"login API unreachable: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthError(f"login API returned HTTP {resp.status_code}: {mask_text(resp.text[:200], self.secrets)}")
        body, text = _parse_body(resp)
        ok_check = cfg.get("success")
        if ok_check:
            verdict = await evaluate(ok_check, AssertionContext(status=resp.status_code, headers=dict(resp.headers), body=body,
                                                                text=text, latency_ms=0, variables=ctx))
            if not verdict.get("passed"):
                raise AuthError(f"login rejected: {verdict.get('message')}")
        ex = cfg.get("extract") or {"from": "jsonpath", "path": "$.token"}
        src = str(ex.get("from") or "jsonpath")
        if src in ("header", "cookie"):
            value = _extract({src: ex.get("name") or ex.get("path") or ""}, resp, body, text)
        elif src == "regex":
            value = _extract({"regex": ex.get("path") or ex.get("pattern") or ""}, resp, body, text)
        else:
            value = _extract({"jsonpath": ex.get("path") or "$.token"}, resp, body, text)
        if value is MISSING or value in (None, ""):
            raise AuthError(f"login succeeded (HTTP {resp.status_code}) but no token found via {ex}")
        token_value = str(value)
        self._remember(token_value)
        inject = cfg.get("inject") or {"in": "header", "name": "Authorization", "prefix": "Bearer "}
        where = str(inject.get("in") or "header")
        name = str(inject.get("name") or "Authorization")
        prefix = str(inject.get("prefix") or "")
        token = AuthToken(expires_at=time.time() + profile.ttl_s, secrets=[token_value])
        if where == "query":
            token.params[name] = prefix + token_value
        elif where == "cookie":
            token.cookies[name] = prefix + token_value
        else:
            token.headers[name] = prefix + token_value
        return token

    async def test_auth(self, profile_name: str) -> dict[str, Any]:
        profile = self.env.profiles.get(profile_name)
        if profile is None:
            return {"ok": False, "error": "profile not found"}
        started = time.time()
        try:
            if self._client is None:
                async with self:
                    token = await self._acquire(profile, force=True)
            else:
                token = await self._acquire(profile, force=True)
        except (AuthError, security.EgressDenied) as exc:
            return {"ok": False, "error": str(exc), "duration_ms": round((time.time() - started) * 1000)}
        return {
            "ok": True,
            "duration_ms": round((time.time() - started) * 1000),
            "injects": {
                "headers": mask_headers(token.headers, self.secrets),
                "params": {k: "***" for k in token.params},
                "cookies": {k: "***" for k in token.cookies},
            },
            "expires_at": token.expires_at or None,
        }

    def _script_runner(self) -> Any:
        async def run(code: str, payload: dict[str, Any]) -> tuple[bool, str]:
            from deeptutor.services.apiauto.python_case import run_script_assertion

            return await run_script_assertion(self.root, code, payload, cancel=self.cancel)

        return run


def _public_vars(ctx: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ctx.items() if not k.startswith("__") and k not in ("env", "svc", "run", "secret")}


def _extract(spec: Any, resp: httpx.Response, body: Any, text: str) -> Any:
    if isinstance(spec, str):
        if spec.startswith("$"):
            return jsonpath_first(body, spec) if body is not None else MISSING
        spec = {"jsonpath": spec}
    if not isinstance(spec, dict):
        return MISSING
    if "jsonpath" in spec:
        return jsonpath_first(body, str(spec["jsonpath"])) if body is not None else MISSING
    if "jmespath" in spec:
        import jmespath

        found = jmespath.search(str(spec["jmespath"]), body) if body is not None else None
        return MISSING if found is None else found
    if "header" in spec:
        value = resp.headers.get(str(spec["header"]))
        return MISSING if value is None else value
    if "cookie" in spec:
        value = resp.cookies.get(str(spec["cookie"]))
        return MISSING if value is None else value
    if "regex" in spec:
        m = re.search(str(spec["regex"]), text or "")
        if not m:
            return MISSING
        group = int(spec.get("group", 1 if m.groups() else 0))
        return m.group(group)
    if spec.get("status"):
        return resp.status_code
    if spec.get("body"):
        return body if body is not None else text
    return MISSING


def response_schema(api_def: dict[str, Any] | None, status: int) -> dict[str, Any] | None:
    if not api_def:
        return None
    responses = api_def.get("responses") or {}
    entry = responses.get(str(status)) or responses.get(f"{str(status)[0]}XX") or responses.get(f"{str(status)[0]}xx")
    if entry is None and 200 <= status < 300:
        entry = responses.get("default") if not any(str(k).startswith("2") for k in responses) else None
    if not isinstance(entry, dict):
        return None
    schema = entry.get("schema")
    return schema if isinstance(schema, dict) and schema else None


__all__ = [
    "ApiEnvironment",
    "AuthError",
    "AuthProfile",
    "CaseRunner",
    "clear_token_cache",
    "load_environment",
    "mask_obj",
    "mask_text",
    "path_regex",
    "response_schema",
    "to_curl",
]
