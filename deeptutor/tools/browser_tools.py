"""Per-turn local-browser tools (chat's "本机浏览器" toggle).

When a turn enables the local browser, the loop mounts this tool group; each
tool drives a per-turn browser session (BrowserSkill on the user's real
browser, or headless Playwright when bsk is unavailable) through the shared
:class:`BrowserTurnRuntime`. The session opens lazily on the first call and
is closed unconditionally at turn end by the turn executor.

These are *chat* tools: they return compact text for the model and keep no
exploration record (that is the webauto pipeline's job). The underlying
backend adapters are shared with web automation
(``deeptutor.services.webauto.backends``).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from deeptutor.core.tool_protocol import (
    BaseTool,
    ToolDefinition,
    ToolParameter,
    ToolResult,
)
from deeptutor.services.webauto.backends import BrowserBackend, BrowserSession, resolve_backend

logger = logging.getLogger(__name__)

OBSERVATION_MAX_CHARS = 6000


class BrowserTurnRuntime:
    """Owns the turn's browser session; one per turn, closed at turn end."""

    def __init__(self, turn_id: str) -> None:
        self.turn_id = turn_id
        self._backend: BrowserBackend | None = None
        self._session: BrowserSession | None = None
        self._lock = asyncio.Lock()
        self._shot_count = 0

    @property
    def backend_name(self) -> str:
        return self._backend.name if self._backend is not None else ""

    async def ensure_session(self) -> tuple[BrowserBackend, BrowserSession]:
        async with self._lock:
            if self._backend is None:
                # auto: bsk (real browser, login state) when installed, else
                # headless Playwright — the toggle degrades instead of failing.
                self._backend = await resolve_backend("auto")
            if self._session is None or self._session.closed:
                self._session = await self._backend.open("about:blank")
            return self._backend, self._session

    async def screenshot_path(self) -> Path:
        self._shot_count += 1
        from deeptutor.services.path_service import get_path_service

        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in self.turn_id or "turn")
        directory = get_path_service().get_user_root() / "webauto" / "shots" / f"chat-{safe}"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"shot_{self._shot_count:02d}.png"

    async def close(self) -> None:
        async with self._lock:
            if self._session is not None and self._backend is not None:
                try:
                    await self._backend.close(self._session)
                except Exception as exc:
                    logger.info("browser session close failed (%s): %s", self.turn_id, exc)
            self._session = None
            if self._backend is not None:
                shutdown = getattr(self._backend, "shutdown", None)
                if shutdown is not None:
                    try:
                        await shutdown()
                    except Exception:
                        pass
            self._backend = None


_RUNTIMES: dict[str, BrowserTurnRuntime] = {}


def get_turn_browser_runtime(turn_id: str) -> BrowserTurnRuntime:
    runtime = _RUNTIMES.get(turn_id)
    if runtime is None:
        runtime = BrowserTurnRuntime(turn_id)
        _RUNTIMES[turn_id] = runtime
    return runtime


async def close_turn_browser_runtime(turn_id: str) -> None:
    runtime = _RUNTIMES.pop(turn_id, None)
    if runtime is not None:
        await runtime.close()


def _runtime_from(kwargs: dict[str, Any]) -> BrowserTurnRuntime:
    runtime = kwargs.get("_browser_runtime")
    if not isinstance(runtime, BrowserTurnRuntime):
        raise RuntimeError(
            "The local browser is not enabled for this turn — "
            "the user toggles it on with the browser button in the composer."
        )
    return runtime


def _render_observation(page: Any) -> str:
    lines = [f"URL: {page.url}", f"Title: {page.title}", "Elements:"]
    for index, element in enumerate(page.elements[:40], 1):
        label = element.name or element.text
        candidates = " | ".join(element.selector_candidates[:3])
        lines.append(f"{index}. <{element.tag or element.role or '?'}> {label} → {candidates}")
    if not page.elements:
        lines.append("(no interactive elements detected)")
    return "\n".join(lines)[:OBSERVATION_MAX_CHARS]


class _BrowserToolBase(BaseTool):
    """Shared plumbing: resolve the injected per-turn runtime."""

    async def _runtime(self, kwargs: dict[str, Any]) -> BrowserTurnRuntime:
        return _runtime_from(kwargs)


class BrowserNavigateTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_navigate",
            description=(
                "Open a URL in the user's local browser (real browser via "
                "BrowserSkill when available, else headless). Use for reading "
                "pages behind the user's login or interacting with a web app."
            ),
            parameters=[
                ToolParameter(name="url", type="string", description="Absolute http(s) URL."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        url = str(kwargs.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult(content="ERROR: url must start with http:// or https://")
        text = await backend.navigate(session, url)
        return ToolResult(content=f"{text} (backend: {backend.name})")


class BrowserObserveTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_observe",
            description=(
                "Read the current page: URL, title and interactive elements "
                "with stability-ordered selector candidates (data-testid > "
                "role+name > text > css). Call after every navigation or "
                "DOM-changing action before deciding the next step."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        page = await backend.observe(session)
        return ToolResult(content=_render_observation(page))


class BrowserClickTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_click",
            description="Click an element. The selector must come from the latest browser_observe result.",
            parameters=[
                ToolParameter(name="selector", type="string", description="Selector candidate from browser_observe."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        selector = str(kwargs.get("selector") or "").strip()
        if not selector:
            return ToolResult(content="ERROR: selector is required")
        return ToolResult(content=await backend.click(session, selector))


class BrowserFillTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_fill",
            description="Clear and fill a text input or textarea. The selector must come from the latest browser_observe result.",
            parameters=[
                ToolParameter(name="selector", type="string", description="Selector candidate from browser_observe."),
                ToolParameter(name="value", type="string", description="Text to enter."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        selector = str(kwargs.get("selector") or "").strip()
        if not selector:
            return ToolResult(content="ERROR: selector is required")
        return ToolResult(content=await backend.fill(session, selector, str(kwargs.get("value") or "")))


class BrowserSelectTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_select",
            description="Select an option in a <select> element.",
            parameters=[
                ToolParameter(name="selector", type="string", description="Selector candidate from browser_observe."),
                ToolParameter(name="value", type="string", description="Option value or label."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        selector = str(kwargs.get("selector") or "").strip()
        if not selector:
            return ToolResult(content="ERROR: selector is required")
        return ToolResult(content=await backend.select(session, selector, str(kwargs.get("value") or "")))


class BrowserWaitForTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_wait_for",
            description="Wait until an element becomes visible (deterministic wait — never sleep blindly).",
            parameters=[
                ToolParameter(name="selector", type="string", description="Selector candidate from browser_observe."),
                ToolParameter(name="timeout_ms", type="integer", description="Max wait in milliseconds (default 10000)."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        selector = str(kwargs.get("selector") or "").strip()
        if not selector:
            return ToolResult(content="ERROR: selector is required")
        timeout_ms = int(kwargs.get("timeout_ms") or 10_000)
        return ToolResult(content=await backend.wait_for(session, selector, timeout_ms))


class BrowserBackTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_back",
            description="Navigate back in the browser history.",
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        return ToolResult(content=await backend.back(session))


class BrowserScreenshotTool(_BrowserToolBase):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="browser_screenshot",
            description="Capture a PNG screenshot of the current page and return its local path.",
            parameters=[
                ToolParameter(name="full_page", type="boolean", description="Capture the full scrollable page (default false = viewport)."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        runtime = await self._runtime(kwargs)
        backend, session = await runtime.ensure_session()
        out_path = await runtime.screenshot_path()
        await backend.screenshot(session, str(out_path), full_page=bool(kwargs.get("full_page")))
        return ToolResult(content=f"Screenshot saved: {out_path}")


BROWSER_TOOL_NAMES: tuple[str, ...] = (
    "browser_navigate",
    "browser_observe",
    "browser_click",
    "browser_fill",
    "browser_select",
    "browser_wait_for",
    "browser_back",
    "browser_screenshot",
)

__all__ = [
    "BROWSER_TOOL_NAMES",
    "BrowserTurnRuntime",
    "close_turn_browser_runtime",
    "get_turn_browser_runtime",
]
