"""Business response envelope ("业务成功约定").

Many APIs answer HTTP 200 even for business errors and carry the verdict in the
body, e.g. Fecmall ``{"code": 200, "message": "process success", "data": {...}}``
vs ``{"code": 1400002, "message": "... can not empty", "data": ""}``. A case that
only asserts ``status: 2xx`` passes on such a failure. The envelope is declared
per service (``api_services.meta.envelope``)::

    enabled: true
    code_path: "$.code"          # business verdict field
    success: [200]               # values meaning success (loose comparison)
    message_path: "$.message"    # error message (evidence / clustering)
    data_path: "$.data"          # payload root (used by data-level rule assertions)
    errors_http_200: true        # business errors come back as HTTP 200
    enforce: true                # implicit success check on positive steps
    source: manual | auto        # auto = detected from real responses

It is applied in three places:
* generation — positive steps get an explicit success assertion, negative steps of
  ``errors_http_200`` services assert "business code is not success" instead of 4xx;
* engine — explicit code assertions are tagged/explained, an implicit check
  protects positive steps that do not assert the code (old / hand-written cases),
  and negative steps expecting 4xx accept "HTTP 200 + business failure" when the
  service declares ``errors_http_200``;
* classification — a business failure is reported as such (not as a pass).
"""

from __future__ import annotations

from collections import Counter
import re
from typing import Any

from deeptutor.services.apiauto.assertions import loose_equal
from deeptutor.services.apiauto.expr import JsonPathError, jsonpath

CODE_KEYS = ("code", "errcode", "errCode", "error_code", "errorCode", "err_code", "errno", "err_no", "ret", "retcode",
             "ret_code", "resultCode", "result_code", "status_code", "statusCode", "success", "ok", "status")


def is_code_path(path: str, code_paths: set[str] | None = None) -> bool:
    """Whether a JSONPath addresses the business result code: the service's declared
    code path, or — without one — a *top-level* code-like key (``$.code``, ``$.errcode``).
    ``$.data.currency.code`` is business data, not a result code."""
    path = str(path or "").strip()
    if code_paths:
        return path in code_paths  # the service declared its rule: nothing else is a result code
    m = re.fullmatch(r"\$\.([A-Za-z_]\w*)", path)
    # "status" is too often business data (e.g. a pet's status) to be guessed as a result code
    return bool(m and m.group(1) in CODE_KEYS and m.group(1) != "status")
MESSAGE_KEYS = ("message", "msg", "errmsg", "errMsg", "error_msg", "errorMsg", "errorMessage", "error_message", "desc",
                "error", "info")
DATA_KEYS = ("data", "result", "results", "payload", "content", "body", "obj")
SUCCESS_VALUES: tuple[Any, ...] = (0, 200, "0", "200", True, "success", "SUCCESS", "Success", "ok", "OK", "00000", "0000",
                                   "000000", 1000, 10000, "S")


def normalize(raw: Any) -> dict[str, Any] | None:
    """Validated envelope config, or None when absent / disabled / malformed."""
    if not isinstance(raw, dict) or not raw.get("enabled", True):
        return None
    code_path = str(raw.get("code_path") or "").strip()
    if not code_path.startswith("$"):
        return None
    success = raw.get("success")
    if not isinstance(success, list):
        success = [success] if success not in (None, "") else []
    norm: list[Any] = []
    for v in success:
        if isinstance(v, str):
            v = v.strip()
            if v.isdigit() and (v == "0" or not v.startswith("0")):
                v = int(v)  # UI input "200" → 200; "00000" stays a string code
        if v != "" and v not in norm:
            norm.append(v)
    success = norm
    if not success:
        return None
    return {
        "enabled": True,
        "code_path": code_path,
        "success": success[:10],
        "message_path": str(raw.get("message_path") or "").strip(),
        "data_path": str(raw.get("data_path") or "").strip(),
        "errors_http_200": bool(raw.get("errors_http_200", True)),
        "enforce": bool(raw.get("enforce", True)),
        "source": str(raw.get("source") or "manual"),
    }


def _first(body: Any, path: str) -> Any:
    if not path or body is None:
        return None
    try:
        found = jsonpath(body, path)
    except JsonPathError:
        return None
    return found[0] if found else None


def verdict(env: dict[str, Any], body: Any) -> tuple[bool | None, Any, str]:
    """(success?, code, message) — success is None when the body carries no code."""
    if not isinstance(body, (dict, list)):
        return None, None, ""
    try:
        found = jsonpath(body, env["code_path"])
    except JsonPathError:
        return None, None, ""
    if not found:
        return None, None, ""
    code = found[0]
    ok = any(loose_equal(code, s) for s in env["success"])
    msg = _first(body, env.get("message_path") or "")
    return ok, code, "" if msg is None else str(msg)[:200]


def success_assertion(env: dict[str, Any]) -> dict[str, Any]:
    if len(env["success"]) == 1:
        return {"jsonpath": env["code_path"], "equals": env["success"][0]}
    return {"jsonpath": env["code_path"], "in": list(env["success"])}


def failure_assertion(env: dict[str, Any]) -> dict[str, Any]:
    if len(env["success"]) == 1:
        return {"jsonpath": env["code_path"], "not_equals": env["success"][0]}
    return {"jsonpath": env["code_path"], "not_in": list(env["success"])}


def _status_values(spec: Any) -> list[str]:
    values = spec if isinstance(spec, list) else [spec]
    return [str(v).strip().lower() for v in values if not isinstance(v, dict)]


def step_polarity(step: dict[str, Any], env: dict[str, Any] | None = None) -> str:
    """positive | negative | unknown — from the step's status / business-code assertions."""
    for a in step.get("assert") or []:
        if not isinstance(a, dict):
            continue
        if "status" in a:
            vals = _status_values(a["status"])
            if vals and all(v[:1] in ("4", "5") for v in vals):
                return "negative"
            if vals and all(v[:1] in ("2", "3") for v in vals):
                return "positive"
        if env and a.get("jsonpath") == env["code_path"]:
            if "not_equals" in a or "not_in" in a:
                return "negative"
            if "equals" in a or "in" in a:
                return "positive"
    return "unknown" if any("status" in a for a in step.get("assert") or [] if isinstance(a, dict)) else "positive"


def asserts_code(step: dict[str, Any], env: dict[str, Any]) -> bool:
    return any(isinstance(a, dict) and a.get("jsonpath") == env["code_path"] for a in step.get("assert") or [])


def apply_to_step(step: dict[str, Any], env: dict[str, Any]) -> bool:
    """Make a generated step envelope-aware (in place). Returns True when changed."""
    asserts = [a for a in step.get("assert") or [] if isinstance(a, dict)]
    if asserts_code(step, env):
        return False
    polarity = step_polarity(step, env)
    if polarity == "positive":
        step["assert"] = asserts + [success_assertion(env)]
        return True
    if polarity == "negative" and env.get("errors_http_200"):
        kept = [a for a in asserts if "status" not in a]
        step["assert"] = kept + [failure_assertion(env)]
        return True
    return False


def apply_to_case(case: dict[str, Any], env_for_step: Any) -> int:
    """``env_for_step(step) -> envelope | None``. Returns the number of changed steps."""
    changed = 0
    for phase in ("setup", "steps"):
        for step in case.get(phase) or []:
            if not step.get("assert") and phase == "setup":
                continue
            env = env_for_step(step)
            if env and apply_to_step(step, env):
                changed += 1
    return changed


def describe(env: dict[str, Any]) -> str:
    """One-line Chinese description for prompts / UI."""
    ok = " 或 ".join(repr(s) for s in env["success"])
    parts = [f"业务成功约定：{env['code_path']} == {ok} 表示成功"]
    if env.get("errors_http_200"):
        parts.append("业务失败时 HTTP 状态码仍为 200（必须用业务码判断成败，不能用 HTTP 4xx）")
    if env.get("message_path"):
        parts.append(f"错误信息在 {env['message_path']}")
    if env.get("data_path"):
        parts.append(f"业务数据在 {env['data_path']} 下")
    return "；".join(parts)


# ---------------------------------------------------------------------------
# Engine hook
# ---------------------------------------------------------------------------


def check_step(env: dict[str, Any], step: dict[str, Any], http_status: int, body: Any,
               results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Post-process assertion results of one executed step (returns the new list).

    * explicit assertions on the code path are tagged ``envelope`` and carry the message;
    * negative steps expecting 4xx on an ``errors_http_200`` service accept HTTP 200 +
      business failure (the business layer rejected the request, as declared);
    * positive steps without a code assertion get an implicit success check.
    """
    ok, code, message = verdict(env, body)
    out = []
    for r in results:
        r = dict(r)
        if r.get("type") == "jsonpath" and r.get("target") == env["code_path"]:
            r["envelope"] = True
            if not r.get("passed") and message:
                r["message"] = f"{r.get('message', '')}（{message}）"
        elif (r.get("type") == "status" and not r.get("passed") and env.get("errors_http_200") and http_status == 200
              and ok is False and step_polarity(step, env) == "negative"):
            r.update(passed=True, envelope=True,
                     message=f"HTTP 200 + 业务码 {code}（业务层拒绝，符合业务成功约定）" + (f"：{message}" if message else ""))
        out.append(r)
    if env.get("enforce") and ok is not None and not asserts_code(step, env) and step_polarity(step, env) == "positive" \
            and 200 <= int(http_status or 0) < 300:
        out.append({
            "type": "envelope", "target": env["code_path"], "op": "in", "expected": env["success"], "actual": code,
            "passed": bool(ok), "implicit": True, "envelope": True,
            "message": ("业务成功" if ok else f"HTTP {http_status} 但业务码 {code} 表示失败" + (f"：{message}" if message else "")),
        })
    return out


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def detect(samples: list[tuple[str, int, Any]]) -> dict[str, Any] | None:
    """Infer the envelope from real responses ``(interface key, http status, body)``.

    Conservative: a top-level scalar field with a code-like name present in ≥80 %
    of JSON-object bodies across ≥2 interfaces, whose dominant value is a typical
    success value, plus a message- or data-like sibling field."""
    objs = [(k, st, b) for k, st, b in samples if isinstance(b, dict)]
    if len(objs) < 2 or len({k for k, _s, _b in objs}) < 2:
        return None
    best: tuple[float, dict[str, Any]] | None = None
    for key in CODE_KEYS:
        rows = [(k, st, b[key]) for k, st, b in objs if key in b and isinstance(b[key], (int, str, bool)) and b[key] is not None]
        if len(rows) < 0.8 * len(objs) or len({k for k, _s, _v in rows}) < 2:
            continue
        values = Counter(str(v) for _k, _s, v in rows)
        dominant, freq = values.most_common(1)[0]
        typed = next(v for _k, _s, v in rows if str(v) == dominant)
        if str(typed) not in {str(v) for v in SUCCESS_VALUES}:
            continue
        if key in ("status", "ok", "success") and not isinstance(typed, (int, bool)) and str(typed).lower() not in ("success", "ok", "0", "200"):
            continue
        msg_key = next((m for m in MESSAGE_KEYS if sum(1 for _k, _s, b in objs if m in b) >= 0.6 * len(objs)), "")
        data_key = next((d for d in DATA_KEYS if sum(1 for _k, _s, b in objs if d in b) >= 0.6 * len(objs)), "")
        if not msg_key and not data_key:
            continue
        failures = [(st, v) for _k, st, v in rows if str(v) != dominant]
        http_codes = {st for _k, st, _b in objs}
        if failures:
            errors_http_200 = any(st == 200 for st, _v in failures)
        else:
            errors_http_200 = http_codes <= {200}
        score = len(rows) / len(objs) + freq / len(rows) + (0.3 if msg_key else 0) + (0.3 if data_key else 0) \
            + (0.2 if key in ("code", "errcode", "errno", "ret", "resultCode") else 0)
        cfg = {"enabled": True, "code_path": f"$.{key}", "success": [typed], "message_path": f"$.{msg_key}" if msg_key else "",
               "data_path": f"$.{data_key}" if data_key else "", "errors_http_200": errors_http_200, "enforce": True,
               "source": "auto",
               "evidence": {"samples": len(objs), "interfaces": len({k for k, _s, _b in objs}), "with_code": len(rows),
                            "values": dict(values.most_common(5)), "http_status": sorted(http_codes)}}
        if best is None or score > best[0]:
            best = (score, cfg)
    return best[1] if best else None


__all__ = ["apply_to_case", "apply_to_step", "check_step", "describe", "detect", "failure_assertion", "normalize",
           "step_polarity", "success_assertion", "verdict"]
