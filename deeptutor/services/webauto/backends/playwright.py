"""Playwright headless backend — the always-available exploration fallback.

Drives a headless Chromium via Playwright's async API. No login state (a
fresh anonymous context per session), so flows behind authentication are out
of reach here — that is what the bsk backend is for. One browser process is
shared across sessions of a pipeline run; each session gets its own
browser context + page.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from deeptutor.agents.webauto.models import ElementInfo, PageObservation
from deeptutor.services.webauto.backends import BrowserSession

logger = logging.getLogger(__name__)

_NAV_TIMEOUT_MS = 45_000
_ACTION_TIMEOUT_MS = 15_000

# DOM extraction: interactive elements + their stability-ordered selector
# candidates (data-testid > role+name > text > css). Runs in page context.
_OBSERVE_JS = r"""
() => {
  const cssPath = (el) => {
    if (el.id) return `#${CSS.escape(el.id)}`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 5) {
      let part = node.tagName.toLowerCase();
      if (node.parentElement) {
        const same = [...node.parentElement.children].filter(c => c.tagName === node.tagName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`;
      }
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(' > ');
  };
  const implicitRole = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (['button', 'submit', 'reset'].includes(type)) return 'button';
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      return 'textbox';
    }
    return '';
  };
  // Escape a value for a single-quoted JS string literal in the script the
  // model will emit. Candidates are *ready-to-use Playwright calls*:
  // ``getByTestId('x')`` / ``getByRole('button', { name: 'x' })`` — the model
  // appends them to ``page.`` instead of translating an ad-hoc DSL.
  const esc = (s) => String(s)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/\r?\n/g, ' ')
    .trim();
  const ariaLabelOf = (el) => (el.getAttribute('aria-label') || '').trim();
  const labelTextOf = (el) => {
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const ref = document.getElementById(labelledBy);
      if (ref) return ref.innerText.trim();
    }
    if (el.id) {
      const label = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (label) return label.innerText.trim();
    }
    const wrap = el.closest('label');
    if (wrap) return wrap.innerText.trim();
    return '';
  };
  const labelOf = (el) => {
    const aria = ariaLabelOf(el);
    if (aria) return aria;
    const labelText = labelTextOf(el);
    if (labelText) return labelText;
    return (el.getAttribute('placeholder') || el.getAttribute('title') || '').trim();
  };
  const escAttr = (s) => String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"').trim();
  const candidates = (el, role, name) => {
    const out = [];
    // Only ``data-testid`` is what Playwright's getByTestId() matches by
    // default. ``data-test`` / ``data-cy`` are different attributes — emit a
    // real attribute selector for them, or every generated script breaks.
    const testid = el.getAttribute('data-testid');
    if (testid) out.push(`getByTestId('${esc(testid)}')`);
    const dataTest = el.getAttribute('data-test');
    if (dataTest) out.push(`locator('[data-test="${escAttr(dataTest)}"]')`);
    const dataCy = el.getAttribute('data-cy');
    if (dataCy) out.push(`locator('[data-cy="${escAttr(dataCy)}"]')`);
    const aria = ariaLabelOf(el);
    const labelText = labelTextOf(el);
    if (aria) out.push(`getByLabel('${esc(aria)}')`);
    else if (labelText) out.push(`getByLabel('${esc(labelText)}')`);
    const placeholder = (el.getAttribute('placeholder') || '').trim();
    if (placeholder) out.push(`getByPlaceholder('${esc(placeholder)}')`);
    if (role && name) out.push(`getByRole('${esc(role)}', { name: '${esc(name)}' })`);
    const text = (el.innerText || '').trim();
    const tag = el.tagName.toLowerCase();
    if (text && text.length <= 60 && ['a', 'button'].includes(tag)) {
      out.push(`getByText('${esc(text)}')`);
    }
    if (el.id) out.push(`locator('#${esc(el.id)}')`);
    out.push(`locator('${esc(cssPath(el))}')`);
    return out.filter((value, index) => out.indexOf(value) === index);
  };
  const selector = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [role="tab"], [role="menuitem"], [data-testid], [data-test], [data-cy], [contenteditable="true"], summary';
  const elements = [];
  for (const el of document.querySelectorAll(selector)) {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || rect.width === 0) continue;
    const role = el.getAttribute('role') || implicitRole(el);
    const name = labelOf(el);
    const text = (el.innerText || el.value || '').trim().slice(0, 200);
    elements.push({
      tag: el.tagName.toLowerCase(),
      role,
      name: name.slice(0, 200),
      text,
      selector_candidates: candidates(el, role, name),
    });
    if (elements.length >= 80) break;
  }
  return { url: location.href, title: document.title, elements };
}
"""


class PlaywrightBackend:
    """Drives headless Chromium. See :class:`BrowserBackend` for the contract."""

    name = "playwright"
    # Accepts an injected storageState (cookies + localStorage) so login-
    # protected pages can be explored headlessly (E3).
    supports_login_state = True

    def __init__(self) -> None:
        self._playwright: Any = None
        self._browser: Any = None

    async def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def open(self, url: str) -> BrowserSession:
        browser = await self._ensure_browser()
        options: dict[str, Any] = {"ignore_https_errors": True}
        state = getattr(self, "storage_state", None)
        if state:
            options["storage_state"] = state
        context = await browser.new_context(**options)
        page = await context.new_page()
        page.set_default_timeout(_ACTION_TIMEOUT_MS)
        session = BrowserSession(backend=self.name, start_url=url)
        session.state["context"] = context
        session.state["page"] = page
        await self.navigate(session, url)
        return session

    @staticmethod
    def _page(session: BrowserSession) -> Any:
        page = session.state.get("page")
        if page is None:
            raise RuntimeError("session is not open")
        return page

    async def observe(self, session: BrowserSession) -> PageObservation:
        page = self._page(session)
        try:
            raw = await page.evaluate(_OBSERVE_JS)
        except Exception as exc:
            logger.warning("observe evaluate failed: %s", exc)
            raw = {"url": page.url, "title": "", "elements": []}
        elements = [ElementInfo.from_dict(e) for e in (raw.get("elements") or [])]
        session.current_url = str(raw.get("url") or page.url)
        return PageObservation(
            url=session.current_url,
            title=str(raw.get("title") or ""),
            elements=elements,
            captured_at=time.time(),
        )

    async def navigate(self, session: BrowserSession, url: str) -> str:
        page = self._page(session)
        await page.goto(url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        session.current_url = page.url
        return f"Navigated to {page.url}"

    async def click(self, session: BrowserSession, selector: str) -> str:
        page = self._page(session)
        await page.click(selector, timeout=_ACTION_TIMEOUT_MS)
        return f"Clicked {selector}"

    async def fill(self, session: BrowserSession, selector: str, value: str) -> str:
        page = self._page(session)
        await page.fill(selector, value, timeout=_ACTION_TIMEOUT_MS)
        return f"Filled {selector}"

    async def press(self, session: BrowserSession, selector: str, key: str) -> str:
        page = self._page(session)
        await page.press(selector, key, timeout=_ACTION_TIMEOUT_MS)
        await page.wait_for_load_state("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        session.current_url = page.url
        return f"Pressed {key}"

    async def select(self, session: BrowserSession, selector: str, value: str) -> str:
        page = self._page(session)
        await page.select_option(selector, value, timeout=_ACTION_TIMEOUT_MS)
        return f"Selected {value} in {selector}"

    async def wait_for(self, session: BrowserSession, selector: str, timeout_ms: int) -> str:
        page = self._page(session)
        await page.wait_for_selector(selector, timeout=timeout_ms or _ACTION_TIMEOUT_MS)
        return f"Element ready: {selector}"

    async def back(self, session: BrowserSession) -> str:
        page = self._page(session)
        await page.go_back(wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        session.current_url = page.url
        return f"Back to {page.url}"

    async def screenshot(
        self, session: BrowserSession, out_path: str, *, full_page: bool = False
    ) -> str:
        page = self._page(session)
        await page.screenshot(path=out_path, full_page=full_page)
        return out_path

    async def close(self, session: BrowserSession) -> None:
        if session.closed:
            return
        session.closed = True
        context = session.state.get("context")
        if context is not None:
            try:
                await context.close()
            except Exception as exc:
                logger.warning("context close failed: %s", exc)

    async def shutdown(self) -> None:
        """Release the shared browser process (called when a pipeline run ends)."""
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None


__all__ = ["PlaywrightBackend"]
