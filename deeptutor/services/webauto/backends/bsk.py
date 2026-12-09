"""BrowserSkill (``bsk`` CLI) backend — drives the user's real, logged-in
browser through the BrowserSkill daemon + extension.

Protocol 1.9 (bsk ≥0.5) shared-control flow, verified live:

1. ``session start`` → ``navigate`` (no context needed) →
   ``cooperate sync`` — the sync is both the handshake AND the observation:
   it returns a ``context_id`` (required by DOM actions via ``--context``),
   an ``observation_id`` (required by visual actions), and the VOM page text
   whose ``@eN`` refs are the action targets.
2. DOM actions carry ``--context``; visual/untargeted actions also carry
   ``--observation``. After navigation or human intervention the context is
   stale — actions then fail with ``control_context_invalid`` /
   ``cooperation_sync_required``; the backend re-syncs and retries ONCE, and
   only when the error's ``effect_state`` is ``"none"`` (an ``"unknown"``
   effect must never be replayed — bsk's own guidance).
3. Refs are per-observation: after every re-sync the model must re-read the
   observation, so the fresh page text is returned as the action's tool
   result whenever a re-sync happened.

The exact subcommand surface is pinned in :data:`_CMD` — when a newer/older
bsk build renames a command or flag, this one table is the adaptation point
(verify against ``bsk --help`` of the installed version).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from deeptutor.agents.webauto.models import ElementInfo, PageObservation
from deeptutor.services.webauto.backends import BrowserSession

logger = logging.getLogger(__name__)

# Centralized command table (adapt here when the installed bsk differs).
# Each value is the argv tail; ``{session}``/``{url}``/... placeholders are
# filled by the call sites. ``{context}``/``{observation}`` placeholders are
# only rendered when the session holds a live sync context (see _render_cmd).
_CMD: dict[str, list[str]] = {
    "session_start": ["session", "start", "--no-focus", "--json"],
    "session_stop": ["session", "stop", "{session}", "--json"],
    "navigate": ["navigate", "{url}", "--session", "{session}", "--json"],
    "sync": ["cooperate", "sync", "--session", "{session}", "--json"],
    "tab_list": ["tab", "list", "--session", "{session}", "--json"],
    "click": ["click", "{selector}", "--session", "{session}", "--context", "{context}", "--json"],
    "fill": [
        "fill",
        "{selector}",
        "--value",
        "{value}",
        "--session",
        "{session}",
        "--context",
        "{context}",
        "--json",
    ],
    "select": [
        "select",
        "{selector}",
        "--value",
        "{value}",
        "--session",
        "{session}",
        "--context",
        "{context}",
        "--json",
    ],
    "wait_for": [
        "wait-for-element",
        "{selector}",
        "--session",
        "{session}",
        "--context",
        "{context}",
        "--json",
    ],
    "back": ["navigate-back", "--session", "{session}", "--context", "{context}", "--json"],
    "screenshot": [
        "screenshot",
        "--session",
        "{session}",
        "--out",
        "{out}",
        "--context",
        "{context}",
        "--observation",
        "{observation}",
        "--json",
    ],
    "doctor": ["doctor", "--json"],
    "browsers": ["browsers", "--json"],
}

_DEFAULT_TIMEOUT_S = 30.0
_NAV_TIMEOUT_S = 60.0
# session start opens the Agent Window and — with the extension's default
# "confirm before borrowing a tab" setting — may wait on a human approval.
_SESSION_START_TIMEOUT_S = 120.0

# VOM observation line: `    @e1 link "Learn more" [→ iana.org]`
_VOM_REF_RE = re.compile(r'^\s*@e(\d+)\s+([\w-]+)\s+"([^"]*)"(?:\s+\[→\s*([^\]]+)\])?', re.M)
_VOM_ROOT_RE = re.compile(r'RootWebArea\s+"([^"]*)"')
# bsk error reasons that mean "the control context is stale — sync first".
_SYNC_STALE_REASONS = ("control_context_invalid", "cooperation_sync_required")


class BskError(RuntimeError):
    """One bsk invocation failed. Carries bsk's structured error fields when
    present: ``code`` (top-level) and ``reason`` / ``effect_state`` (data)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        reason: str = "",
        effect_state: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason
        # bsk's replay-safety signal: "none" = nothing happened (safe to
        # retry); "unknown"/"applied" = never replay blindly.
        self.effect_state = effect_state


class BskBackend:
    """Drives BrowserSkill. See :class:`BrowserBackend` for the contract.

    ``bsk_path`` is the CLI executable name/path, or a full argv prefix
    (e.g. ``[python, fake_bsk.py]`` in tests).
    """

    name = "bsk"
    supports_login_state = True

    def __init__(self, bsk_path: str | list[str] = "bsk") -> None:
        self._argv_prefix: list[str] = [bsk_path] if isinstance(bsk_path, str) else list(bsk_path)

    # ------------------------------------------------------------------
    # CLI plumbing
    # ------------------------------------------------------------------
    def _render_cmd(
        self, command: str, session: BrowserSession | None = None, **fmt: Any
    ) -> list[str]:
        """Render a command's argv tail. ``{context}``/``{observation}``
        placeholders consume the session's live sync state; when absent the
        flag pair is dropped entirely (a literal "--context" with an empty
        value would be a CLI error)."""
        fmt = dict(fmt)
        if session is not None:
            fmt.setdefault("session", session.state.get("session_id") or "")
            fmt.setdefault("context", session.state.get("context_id") or "")
            fmt.setdefault("observation", session.state.get("observation_id") or "")
        rendered: list[str] = []
        skip_next = False
        parts = _CMD[command]
        for index, part in enumerate(parts):
            if skip_next:
                skip_next = False
                continue
            value = part.format_map(_SafeFormatDict(fmt))
            if part.startswith("--") and index + 1 < len(parts):
                next_value = parts[index + 1].format_map(_SafeFormatDict(fmt))
                if next_value == "":
                    skip_next = True
                    continue
                rendered.extend([part, next_value])
                skip_next = True
                continue
            if value != "":
                rendered.append(value)
        return rendered

    async def _run(
        self,
        argv_tail: list[str],
        *,
        timeout: float = _DEFAULT_TIMEOUT_S,
    ) -> dict[str, Any]:
        argv = [*self._argv_prefix, *argv_tail]
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise BskError(
                f"bsk executable not found: {self._argv_prefix[0]}", code="bsk_missing"
            ) from exc
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise BskError(f"bsk timed out after {timeout:.0f}s") from None
        out = stdout.decode("utf-8", errors="replace").strip()
        err = stderr.decode("utf-8", errors="replace").strip()
        payload = _parse_json(out) or _parse_json(err)
        if proc.returncode != 0:
            code, reason, effect = "", "", ""
            if isinstance(payload, dict):
                code = str(payload.get("code") or "")
                data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                reason = str(data.get("reason") or "")
                effect = str(data.get("effect_state") or "")
                message = str(payload.get("message") or "")
                hint = str(payload.get("hint") or "")
                detail = message + (f" ({hint})" if hint else "")
            else:
                detail = err or out[:400]
            raise BskError(
                detail or f"exit {proc.returncode}", code=code, reason=reason, effect_state=effect
            )
        if isinstance(payload, dict):
            return payload
        if payload is not None:
            return {"value": payload}
        return {"text": out} if out else {}

    async def doctor(self) -> dict[str, Any]:
        """``bsk doctor`` verdict (used by the environment endpoint)."""
        try:
            result = await self._run(["doctor", "--json"])
        except BskError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "report": result}

    async def connected_browsers(self) -> int | None:
        """Count of browsers currently connected to the daemon (``bsk
        browsers``). ``None`` when the probe itself fails — callers should
        render that as "unknown", never as "zero"."""
        try:
            result = await self._run(["browsers", "--json"], timeout=8.0)
        except BskError:
            return None
        browsers = result.get("value")
        return len(browsers) if isinstance(browsers, list) else None

    # ------------------------------------------------------------------
    # Sync handshake (protocol 1.9)
    # ------------------------------------------------------------------
    async def _sync(self, session: BrowserSession) -> dict[str, Any]:
        """``cooperate sync``: refresh the control context + observation."""
        sid = self._session_id(session)
        payload = await self._run(self._render_cmd("sync", session), timeout=_DEFAULT_TIMEOUT_S)
        context_id = str(payload.get("context_id") or "")
        observation = (
            payload.get("observation") if isinstance(payload.get("observation"), dict) else {}
        )
        observation_id = str(
            payload.get("observation_id") or observation.get("observation_id") or ""
        )
        if context_id:
            session.state["context_id"] = context_id
        if observation_id:
            session.state["observation_id"] = observation_id
        if payload.get("tab_id") is not None:
            session.state["tab_id"] = payload.get("tab_id")
        session.state["vom_text"] = str(observation.get("text") or "")
        return payload

    async def _resynced_error_retry(self, session: BrowserSession, exc: BskError) -> bool:
        """True when the action may be retried after a re-sync: the failure
        is a stale-context error AND bsk confirms nothing happened
        (``effect_state == "none"``)."""
        if exc.effect_state and exc.effect_state != "none":
            return False
        text = f"{exc.reason} {exc}"
        return any(marker in text for marker in _SYNC_STALE_REASONS) or "synchronize" in text

    async def _act(
        self,
        session: BrowserSession,
        command: str,
        *,
        timeout: float = _DEFAULT_TIMEOUT_S,
        **fmt: Any,
    ) -> dict[str, Any]:
        """Run a context-gated action; on a stale-context error re-sync once
        and retry (never replaying an action whose effect is unknown)."""
        argv = self._render_cmd(command, session, **fmt)
        try:
            return await self._run(argv, timeout=timeout)
        except BskError as exc:
            if not await self._resynced_error_retry(session, exc):
                raise
            await self._sync(session)
            return await self._run(self._render_cmd(command, session, **fmt), timeout=timeout)

    # ------------------------------------------------------------------
    # BrowserBackend contract
    # ------------------------------------------------------------------
    async def open(self, url: str) -> BrowserSession:
        result = await self._run(
            self._render_cmd("session_start"), timeout=_SESSION_START_TIMEOUT_S
        )
        session_id = str(
            result.get("session_id") or result.get("id") or result.get("session") or ""
        ).strip()
        if not session_id:
            raise BskError(f"bsk session start returned no session id: {result}")
        session = BrowserSession(backend=self.name, start_url=url)
        session.state["session_id"] = session_id
        await self.navigate(session, url)
        return session

    def _session_id(self, session: BrowserSession) -> str:
        session_id = str(session.state.get("session_id") or "")
        if not session_id:
            raise BskError("session is not open")
        return session_id

    async def observe(self, session: BrowserSession) -> PageObservation:
        payload = await self._sync(session)
        page = _page_from_sync(payload, fallback_url=session.current_url)
        url, title = await self._tab_location(session)
        if url:
            page.url = url
            session.current_url = url
        if title:
            page.title = title
        return page

    async def _tab_location(self, session: BrowserSession) -> tuple[str, str]:
        """URL + title of the session's tab via ``tab list`` (sync payloads
        carry neither). Failures degrade to empty strings, never raise."""
        try:
            payload = await self._run(self._render_cmd("tab_list", session), timeout=10.0)
        except BskError:
            return "", ""
        tabs = payload.get("tabs")
        if not isinstance(tabs, list):
            return "", ""
        tab_id = session.state.get("tab_id")
        agent_tabs = [t for t in tabs if isinstance(t, dict) and t.get("scope") == "agent"]
        candidates = agent_tabs or [t for t in tabs if isinstance(t, dict)]
        for tab in candidates:
            if tab_id is not None and tab.get("tab_id") == tab_id:
                return str(tab.get("url") or ""), str(tab.get("title") or "")
        if candidates:
            return str(candidates[0].get("url") or ""), str(candidates[0].get("title") or "")
        return "", ""

    async def navigate(self, session: BrowserSession, url: str) -> str:
        # Navigation itself needs no context; it always re-syncs afterwards
        # because the action invalidates the previous control context.
        payload = await self._run(
            self._render_cmd("navigate", session, url=url), timeout=_NAV_TIMEOUT_S
        )
        final_url = str(payload.get("final_url") or payload.get("url") or url)
        session.current_url = final_url
        try:
            await self._sync(session)
        except BskError as exc:
            logger.info("post-navigation sync failed (%s): %s", url, exc)
        return f"Navigated to {final_url}"

    async def click(self, session: BrowserSession, selector: str) -> str:
        await self._act(session, "click", selector=selector)
        return f"Clicked {selector}"

    async def fill(self, session: BrowserSession, selector: str, value: str) -> str:
        await self._act(session, "fill", selector=selector, value=value)
        return f"Filled {selector}"

    async def select(self, session: BrowserSession, selector: str, value: str) -> str:
        await self._act(session, "select", selector=selector, value=value)
        return f"Selected {value} in {selector}"

    async def wait_for(self, session: BrowserSession, selector: str, timeout_ms: int) -> str:
        await self._act(
            session,
            "wait_for",
            selector=selector,
            timeout=max(_DEFAULT_TIMEOUT_S, timeout_ms / 1000 + 10),
        )
        return f"Element ready: {selector}"

    async def back(self, session: BrowserSession) -> str:
        await self._act(session, "back")
        try:
            await self._sync(session)
        except BskError:
            pass
        return "Navigated back"

    async def screenshot(
        self, session: BrowserSession, out_path: str, *, full_page: bool = False
    ) -> str:
        fmt: dict[str, Any] = {"out": out_path}
        argv = self._render_cmd("screenshot", session, **fmt)
        if full_page:
            argv.append("--full-page")
        try:
            await self._run(argv)
        except BskError as exc:
            if not await self._resynced_error_retry(session, exc):
                raise
            await self._sync(session)
            argv = self._render_cmd("screenshot", session, **fmt)
            if full_page:
                argv.append("--full-page")
            await self._run(argv)
        return out_path

    async def close(self, session: BrowserSession) -> None:
        if session.closed:
            return
        session.closed = True
        sid = str(session.state.get("session_id") or "")
        if not sid:
            return
        try:
            await self._run(self._render_cmd("session_stop", session))
        except BskError as exc:
            logger.warning("bsk session stop failed (%s): %s", sid, exc)


class _SafeFormatDict(dict):
    """Missing keys render as "" so unpaired placeholders can be dropped."""

    def __missing__(self, key: str) -> str:
        return ""


def _parse_json(text: str) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# VOM observation parsing (protocol 1.9 sync payload → PageObservation)
# ---------------------------------------------------------------------------


def _page_from_sync(payload: dict[str, Any], *, fallback_url: str) -> PageObservation:
    """Parse the sync payload's VOM text into a PageObservation.

    Element selector candidates lead with the ``@eN`` ref (valid against the
    observation they came from), followed by a role+name Playwright-style
    candidate for the generated scripts.
    """
    observation = payload.get("observation") if isinstance(payload.get("observation"), dict) else {}
    text = str(observation.get("text") or "")
    title = ""
    root = _VOM_ROOT_RE.search(text)
    if root:
        title = root.group(1)
    def _js_str(value: str) -> str:
        """Quote a value for a single-quoted JS string in a generated script."""
        cleaned = str(value).replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ")
        return f"'{cleaned.strip()}'"

    elements: list[ElementInfo] = []
    for match in _VOM_REF_RE.finditer(text):
        ref, role, name, href = match.group(1), match.group(2), match.group(3), match.group(4)
        # ``@eN`` stays first: the explore loop clicks with it. Everything
        # after it is a *script* candidate — the briefing filters ``@`` refs
        # out, so what the generator sees is always executable Playwright.
        candidates = [f"@e{ref}"]
        if role and name:
            candidates.append(f"getByRole({_js_str(role)}, {{ name: {_js_str(name)} }})")
        if href:
            href = href.strip()
            if href and not href.startswith("#"):
                candidates.append(f"locator('a[href*={href}]')")
        elements.append(
            ElementInfo(
                tag="",
                role=role,
                name=name[:200],
                text="",
                selector_candidates=candidates[:4],
            )
        )
        if len(elements) >= 80:
            break
    return PageObservation(
        url=fallback_url,
        title=title,
        elements=elements,
        captured_at=time.time(),
    )


__all__ = ["BskBackend", "BskError"]
