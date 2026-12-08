"""Unit tests for the chat local-browser tool group (per-turn runtime +
tool behavior with a fake backend)."""

from __future__ import annotations

import pytest

from deeptutor.services.webauto.backends import BrowserSession
from deeptutor.tools import browser_tools
from deeptutor.tools.browser_tools import (
    BrowserNavigateTool,
    BrowserObserveTool,
    BrowserTurnRuntime,
    close_turn_browser_runtime,
    get_turn_browser_runtime,
)


class FakeBackend:
    name = "playwright"
    supports_login_state = False

    def __init__(self):
        self.navigated: list[str] = []
        self.closed = 0

    async def open(self, url: str) -> BrowserSession:
        session = BrowserSession(backend=self.name, start_url=url)
        session.state["page"] = object()
        return session

    async def navigate(self, session, url):
        self.navigated.append(url)
        session.current_url = url
        return f"Navigated to {url}"

    async def observe(self, session):
        from deeptutor.agents.webauto.models import ElementInfo, PageObservation

        return PageObservation(
            url=session.current_url,
            title="Fake",
            elements=[ElementInfo(tag="button", name="OK", selector_candidates=["#ok"])],
        )

    async def close(self, session):
        self.closed += 1
        session.closed = True

    async def shutdown(self):
        pass


@pytest.fixture()
def fake_backend(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(browser_tools, "resolve_backend", lambda pref: _return(backend))
    return backend


async def _return(value):
    return value


class TestRuntimeRegistry:
    def test_one_runtime_per_turn(self):
        first = get_turn_browser_runtime("turn-1")
        assert get_turn_browser_runtime("turn-1") is first
        assert get_turn_browser_runtime("turn-2") is not first

    @pytest.mark.asyncio
    async def test_close_pops_and_closes(self, fake_backend):
        runtime = get_turn_browser_runtime("turn-x")
        await runtime.ensure_session()
        await close_turn_browser_runtime("turn-x")
        assert fake_backend.closed == 1
        assert get_turn_browser_runtime("turn-x") is not runtime


class TestToolsWithoutToggle:
    @pytest.mark.asyncio
    async def test_tool_without_injected_runtime_explains(self):
        # The dispatcher converts tool exceptions into error results; the
        # message must tell the model (and user) exactly what to do.
        with pytest.raises(RuntimeError, match="not enabled"):
            await BrowserNavigateTool().execute(url="https://example.com")


class TestToolsWithFakeBackend:
    @pytest.mark.asyncio
    async def test_navigate_then_observe(self, fake_backend):
        runtime = get_turn_browser_runtime("turn-nav")
        navigate = await BrowserNavigateTool().execute(
            url="https://example.com", _browser_runtime=runtime
        )
        assert "Navigated to https://example.com" in navigate.content
        assert fake_backend.navigated[-1] == "https://example.com"

        observe = await BrowserObserveTool().execute(_browser_runtime=runtime)
        assert "Fake" in observe.content
        assert "#ok" in observe.content
        await close_turn_browser_runtime("turn-nav")

    @pytest.mark.asyncio
    async def test_navigate_validates_scheme(self, fake_backend):
        runtime = get_turn_browser_runtime("turn-scheme")
        result = await BrowserNavigateTool().execute(
            url="ftp://nope", _browser_runtime=runtime
        )
        assert result.content.startswith("ERROR")
        await close_turn_browser_runtime("turn-scheme")

    @pytest.mark.asyncio
    async def test_tool_definitions_are_complete(self):
        from deeptutor.tools.browser_tools import BROWSER_TOOL_NAMES

        registry_names = set(BROWSER_TOOL_NAMES)
        assert len(registry_names) == 8
        for name in registry_names:
            assert name.startswith("browser_")


class TestRegistryIntegration:
    def test_specs_resolve(self):
        from deeptutor.runtime.registry.tool_registry import get_tool_registry

        registry = get_tool_registry()
        registry.load_builtins()
        for name in ("browser_navigate", "browser_observe", "browser_screenshot"):
            tool = registry.get(name)
            assert tool is not None and tool.get_definition().name == name
