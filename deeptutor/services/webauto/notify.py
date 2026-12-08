"""Execution notifications — S4.

Channels are group-robot webhooks configured by an admin in
``/settings/automation`` (``notify_channels``): WeCom (企业微信), DingTalk
(钉钉), Feishu (飞书) and a generic JSON webhook. A suite's ``notify`` policy
picks channels and *when* to send:

* ``always``   — every finished run
* ``failure``  — only failed / errored runs (default)
* ``change``   — failures, plus the first green run after a failure ("恢复")
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from deeptutor.services.webauto.settings import load_settings

logger = logging.getLogger(__name__)

_STATUS_ZH = {
    "passed": "✅ 通过",
    "failed": "❌ 失败",
    "error": "⚠️ 执行异常",
    "cancelled": "⏹ 已取消",
}


def _should_send(policy: str, status: str, previous_status: str | None) -> bool:
    bad = status in ("failed", "error")
    if policy == "always":
        return status != "cancelled"
    if policy == "change":
        return bad or (status == "passed" and previous_status in ("failed", "error"))
    return bad  # failure (default)


def build_message(run: dict[str, Any], *, suite_name: str = "", env_name: str = "", link: str = "") -> tuple[str, str]:
    """(title, markdown body) — shared by all channel types."""
    stats = run.get("stats") or {}
    status = _STATUS_ZH.get(run.get("status") or "", run.get("status") or "")
    types = {i.get("case_type") or "web_script" for i in run.get("items") or []}
    label = "接口自动化" if types == {"api_case"} else ("自动化" if "api_case" in types else "Web 自动化")
    title = f"{label} {status}：{suite_name or run.get('title') or run.get('id')}"
    lines = [
        f"### {title}",
        f"- 执行：{run.get('id')}（{ {'manual': '手动', 'schedule': '定时', 'api': 'API'}.get(run.get('trigger') or '', run.get('trigger') or '') }）",
    ]
    if env_name:
        lines.append(f"- 环境：{env_name}")
    lines.append(
        f"- 结果：共 {stats.get('total', 0)}，通过 {stats.get('passed', 0)}，失败 {stats.get('failed', 0)}，"
        f"异常 {stats.get('error', 0)}，不稳定 {stats.get('flaky', 0)}"
    )
    failed = [i for i in run.get("items") or [] if i.get("status") in ("failed", "error")]
    for item in failed[:5]:
        err = (item.get("error") or "").splitlines()[0][:120] if item.get("error") else ""
        lines.append(f"  - ✗ {item.get('script_title')}：{err}")
    if len(failed) > 5:
        lines.append(f"  - …另有 {len(failed) - 5} 个失败")
    if run.get("error"):
        lines.append(f"- 错误：{run['error'][:300]}")
    if link:
        lines.append(f"- [查看报告]({link})")
    return title, "\n".join(lines)


def _payload(channel_type: str, title: str, body: str, run: dict[str, Any], link: str) -> dict[str, Any]:
    if channel_type == "wecom":
        return {"msgtype": "markdown", "markdown": {"content": body}}
    if channel_type == "dingtalk":
        return {"msgtype": "markdown", "markdown": {"title": title, "text": body}}
    if channel_type == "feishu":
        return {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title}},
                "elements": [{"tag": "markdown", "content": body.replace("### ", "**", 1).replace("\n", "**\n", 1)}],
            },
        }
    return {
        "event": "webauto.run.finished",
        "title": title,
        "text": body,
        "run": {k: run.get(k) for k in ("id", "status", "stats", "trigger", "suite_id", "env_id", "error")},
        "link": link,
    }


async def send_to_channel(channel: dict[str, Any], title: str, body: str, run: dict[str, Any], link: str) -> tuple[bool, str]:
    payload = _payload(channel.get("type") or "generic", title, body, run, link)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(channel["url"], json=payload)
        ok = resp.status_code < 300
        detail = resp.text[:300]
        # DingTalk / WeCom / Feishu answer 200 with an error code in the body.
        try:
            data = resp.json()
            code = data.get("errcode", data.get("code", data.get("StatusCode", 0)))
            if code not in (0, None, "0"):
                ok = False
        except Exception:
            pass
        return ok, detail
    except Exception as exc:
        return False, str(exc)[:300]


async def notify_run_finished(store: Any, run_id: str, policy_override: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    run = store.get_exec_run(run_id)
    if not run:
        return []
    suite = store.get_suite(int(run["suite_id"])) if run.get("suite_id") else None
    policy = dict((suite or {}).get("notify") or {})
    policy.update(policy_override or {})
    channel_ids = [str(c) for c in policy.get("channel_ids") or []]
    if not channel_ids:
        return []
    previous_status = None
    if suite:
        runs, _ = store.list_exec_runs(suite_id=suite["id"], limit=2)
        older = [r for r in runs if r["id"] != run_id]
        previous_status = older[0]["status"] if older else None
    if not _should_send(str(policy.get("when") or "failure"), run["status"], previous_status):
        return []
    settings = load_settings()
    env = store.get_env(int(run["env_id"])) if run.get("env_id") else None
    base = settings.get("public_base_url") or ""
    api_only = bool(run.get("items")) and all(i.get("case_type") == "api_case" for i in run.get("items") or [])
    link = (f"{base}/api-automation/runs/{run_id}" if api_only else f"{base}/automation/runs/{run_id}") if base else ""
    title, body = build_message(
        run, suite_name=(suite or {}).get("name", ""), env_name=(env or {}).get("name", ""), link=link
    )
    results = []
    for channel in settings.get("notify_channels") or []:
        if channel["id"] in channel_ids:
            ok, detail = await send_to_channel(channel, title, body, run, link)
            if not ok:
                logger.warning("[webauto notify] channel %s failed: %s", channel["name"], detail)
            results.append({"channel": channel["id"], "ok": ok, "detail": detail})
    return results


__all__ = ["build_message", "notify_run_finished", "send_to_channel"]
