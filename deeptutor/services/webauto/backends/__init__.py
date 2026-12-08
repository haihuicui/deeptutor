"""Browser-backend abstraction for web page exploration.

The explore phase never talks to a browser directly — it drives a
``BrowserBackend``. Two implementations ship:

* :class:`~deeptutor.services.webauto.backends.bsk.BskBackend` — drives the
  user's real, logged-in browser through the BrowserSkill CLI (``bsk``).
  Preferred on desktop deployments: login state, real sessions, and the
  user can watch the Agent Window work.
* :class:`~deeptutor.services.webauto.backends.playwright.PlaywrightBackend`
  — drives a headless Chromium via Playwright's async API. The fallback for
  server deployments (no user browser) and for machines without bsk.

Both adapt to the same :class:`BrowserSession` / observation vocabulary, so
the pipeline and its prompts never branch on which backend is active.
"""

from __future__ import annotations

import logging
import shutil
from typing import Any, Protocol

from deeptutor.agents.webauto.models import PageObservation

logger = logging.getLogger(__name__)


class BrowserSession:
    """Opaque per-exploration handle; backends hang their state off ``state``."""

    def __init__(self, backend: str, start_url: str) -> None:
        self.backend = backend
        self.start_url = start_url
        self.current_url = start_url
        self.state: dict[str, Any] = {}
        self.closed = False


class BrowserBackend(Protocol):
    """The exploration surface the pipeline's ``browser_*`` tools call."""

    name: str  # "bsk" | "playwright"
    supports_login_state: bool

    async def open(self, url: str) -> BrowserSession: ...
    async def observe(self, session: BrowserSession) -> PageObservation: ...
    async def navigate(self, session: BrowserSession, url: str) -> str: ...
    async def click(self, session: BrowserSession, selector: str) -> str: ...
    async def fill(self, session: BrowserSession, selector: str, value: str) -> str: ...
    async def select(self, session: BrowserSession, selector: str, value: str) -> str: ...
    async def wait_for(self, session: BrowserSession, selector: str, timeout_ms: int) -> str: ...
    async def back(self, session: BrowserSession) -> str: ...
    async def screenshot(
        self, session: BrowserSession, out_path: str, *, full_page: bool = False
    ) -> str: ...
    async def close(self, session: BrowserSession) -> None: ...


class BackendUnavailableError(RuntimeError):
    """The requested (or auto-resolved) backend cannot run on this host."""


def bsk_available(bsk_path: str = "bsk") -> bool:
    """True when the BrowserSkill CLI is on PATH (or at the given path)."""
    return shutil.which(bsk_path) is not None


def playwright_available() -> bool:
    """True when the Playwright Python package is importable."""
    try:
        import playwright.async_api  # noqa: F401
    except Exception:
        return False
    return True


async def resolve_backend(preference: str = "auto") -> BrowserBackend:
    """Instantiate the requested backend; ``auto`` prefers bsk, then Playwright.

    Raises :class:`BackendUnavailableError` when nothing usable exists, with
    a message the router can surface to the user as setup guidance.
    """
    pref = (preference or "auto").strip().lower()
    if pref in ("auto", "bsk"):
        if bsk_available():
            from deeptutor.services.webauto.backends.bsk import BskBackend

            return BskBackend()
        if pref == "bsk":
            raise BackendUnavailableError(
                "BrowserSkill CLI (bsk) not found on PATH. Install it and the "
                "browser extension, then verify with `bsk doctor`."
            )
    if pref in ("auto", "playwright"):
        if playwright_available():
            from deeptutor.services.webauto.backends.playwright import PlaywrightBackend

            return PlaywrightBackend()
        if pref == "playwright":
            raise BackendUnavailableError(
                "Playwright Python package not installed. Run "
                "`pip install playwright && playwright install chromium`."
            )
    raise BackendUnavailableError(
        "No browser backend available: install BrowserSkill (bsk CLI + "
        "extension) for logged-in exploration, or `pip install playwright && "
        "playwright install chromium` for headless exploration."
    )


__all__ = [
    "BackendUnavailableError",
    "BrowserBackend",
    "BrowserSession",
    "bsk_available",
    "playwright_available",
    "resolve_backend",
]
