"""Unit tests for the webauto pipeline's pure seams: payload parsing,
blueprint clamping, the exploration recorder, and briefing rendering."""

from __future__ import annotations

import json

import pytest

from deeptutor.agents.webauto.models import (
    ElementInfo,
    ExplorationRecord,
    PageObservation,
    normalize_backend,
    normalize_script_language,
)
from deeptutor.agents.webauto.pipeline import (
    ExplorationRecorder,
    WebAutoPipeline,
    _collect_script_issues,
    _parse_script_payload,
    verify_script_locators,
)


class TestNormalizers:
    def test_script_language(self):
        assert normalize_script_language("TypeScript") == "typescript"
        assert normalize_script_language("python") == "python"
        assert normalize_script_language("ruby") == "typescript"  # default
        assert normalize_script_language(None) == "typescript"

    def test_backend(self):
        assert normalize_backend("BSK") == "bsk"
        assert normalize_backend("playwright") == "playwright"
        assert normalize_backend("other") == "auto"


class TestParseScriptPayload:
    def test_fenced_json(self):
        payload = _parse_script_payload('```json\n{"title": "t", "content": "c"}\n```')
        assert payload == {"title": "t", "content": "c"}

    def test_bare_json(self):
        assert _parse_script_payload('{"title": "t"}') == {"title": "t"}

    def test_json_with_preamble(self):
        payload = _parse_script_payload(
            'Here is the script:\n{"title": "t", "content": "c"} trailing'
        )
        assert payload["title"] == "t"

    def test_garbage_returns_empty(self):
        assert _parse_script_payload("not json at all") == {}
        assert _parse_script_payload("") == {}
        assert _parse_script_payload("[1, 2]") == {}


class TestCollectScriptIssues:
    def test_clean_ts_script(self):
        content = (
            "import { test, expect } from '@playwright/test';\n"
            "test('x', async ({ page }) => { await expect(page).toHaveURL(/x/); });"
        )
        assert _collect_script_issues({"title": "t", "content": content}) == []

    def test_clean_python_script(self):
        content = (
            "from playwright.sync_api import sync_playwright, expect\n"
            "def main():\n    assert True\n"
        )
        assert _collect_script_issues({"title": "t", "content": content}) == []

    def test_missing_fields(self):
        issues = _collect_script_issues({})
        assert "missing_title" in issues
        assert "missing_content" in issues

    def test_forbidden_wait_and_missing_assertion(self):
        content = "import { test } from '@playwright/test'; await page.waitForTimeout(1000);"
        issues = _collect_script_issues({"title": "t", "content": content})
        assert "forbidden_wait_for_timeout" in issues
        assert "missing_assertion" in issues

    def test_python_wait_for_timeout_flagged(self):
        content = (
            "from playwright.sync_api import sync_playwright\npage.wait_for_timeout(500)\nassert 1"
        )
        issues = _collect_script_issues({"title": "t", "content": content})
        assert "forbidden_wait_for_timeout" in issues


class TestParseBlueprints:
    def _points(self):
        return [
            {"id": 3, "title": "p3"},
            {"id": 5, "title": "p5"},
        ]

    def test_valid_blueprints(self):
        raw = """```json
{"blueprints": [
  {"script_key": "sc_1", "title": "Login", "flow_ref": "flow: /login", "point_ids": [3, 5, 99]},
  {"script_key": "sc_2", "title": "Reset password"}
]}
```"""
        blueprints = WebAutoPipeline._parse_blueprints(
            raw, points=self._points(), num_scripts=10, language="typescript"
        )
        assert len(blueprints) == 2
        assert blueprints[0].point_ids == (3, 5)  # unknown id 99 dropped
        assert blueprints[1].language == "typescript"

    def test_count_clamped_and_titles_required(self):
        raw = (
            '{"blueprints": ['
            + ",".join('{"script_key": "sc_%d", "title": "t%d"}' % (i, i) for i in range(6))
            + ', {"script_key": "sc_x", "title": ""}]}'
        )
        blueprints = WebAutoPipeline._parse_blueprints(
            raw, points=[], num_scripts=4, language="python"
        )
        assert len(blueprints) == 4  # clamped; empty-title entry never reached
        assert all(b.title for b in blueprints)
        assert all(b.language == "python" for b in blueprints)

    def test_duplicate_keys_disambiguated(self):
        raw = '{"blueprints": [{"script_key": "a", "title": "one"}, {"script_key": "a", "title": "two"}]}'
        blueprints = WebAutoPipeline._parse_blueprints(
            raw, points=[], num_scripts=10, language="typescript"
        )
        assert len({b.script_key for b in blueprints}) == 2

    def test_garbage_returns_empty(self):
        assert (
            WebAutoPipeline._parse_blueprints(
                "nope", points=[], num_scripts=5, language="typescript"
            )
            == []
        )


class TestExplorationRecorder:
    def test_observe_replaces_same_url(self):
        recorder = ExplorationRecorder("https://app.example.com", "playwright")
        first = PageObservation(url="https://app.example.com", title="v1", elements=[])
        second = PageObservation(
            url="https://app.example.com",
            title="v2",
            elements=[ElementInfo(tag="button", name="OK")],
        )
        recorder.observe(first)
        recorder.observe(second)
        record = recorder.build()
        assert len(record.pages) == 1
        assert record.pages[0].title == "v2"
        assert len(record.pages[0].elements) == 1

    def test_screenshot_survives_reobservation(self):
        recorder = ExplorationRecorder("https://x", "playwright")
        recorder.observe(PageObservation(url="https://x", title="a"))
        recorder.attach_screenshot("shot_01.png")
        recorder.observe(PageObservation(url="https://x", title="a2"))
        record = recorder.build()
        assert record.pages[0].screenshot == "shot_01.png"

    def test_flows_split_on_navigation(self):
        recorder = ExplorationRecorder("https://start", "bsk")
        recorder.action("navigate", value="https://start", url_after="https://start")
        recorder.action("click", selector="#login")
        recorder.action("navigate", value="https://start/reset", url_after="https://start/reset")
        recorder.action("fill", selector="#email", value="a@b.c")
        record = recorder.build()
        assert len(record.flows) == 2
        assert record.flows[0].steps[0].action == "navigate"
        assert record.flows[1].steps[-1].selector == "#email"

    def test_caps_enforced(self):
        recorder = ExplorationRecorder("https://x", "playwright")
        for index in range(50):
            recorder.observe(PageObservation(url=f"https://x/{index}", title=str(index)))
        for index in range(200):
            recorder.action("click", selector=f"#el{index}")
        record = recorder.build()
        assert len(record.pages) == 40
        assert sum(len(flow.steps) for flow in record.flows) == 120


class TestBriefingRendering:
    def test_render_briefing_contains_pages_flows_and_selectors(self):
        record = ExplorationRecord(target_url="https://x", backend="bsk")
        record.pages.append(
            PageObservation(
                url="https://x/login",
                title="Login",
                elements=[
                    ElementInfo(
                        tag="button",
                        role="button",
                        name="Sign in",
                        selector_candidates=[
                            '[data-testid="signin"]',
                            'role=button[name="Sign in"]',
                        ],
                    )
                ],
            )
        )
        briefing = record.render_briefing()
        assert "https://x/login" in briefing
        assert "Sign in" in briefing
        assert "data-testid" in briefing

    def test_render_briefing_strips_exploration_refs_and_marks_truncation(self):
        record = ExplorationRecord(target_url="https://x", backend="bsk")
        elements = [
            ElementInfo(
                tag="button",
                role="button",
                name=f"Action {index}",
                selector_candidates=["@e1", "getByRole('button', { name: 'Action 1' })"],
            )
            for index in range(70)
        ]
        record.pages.append(PageObservation(url="https://x/list", title="List", elements=elements))
        record.flows.append(
            type(
                "Flow",
                (),
                {
                    "name": "flow: https://x/list",
                    "start_url": "https://x/list",
                    "end_url": "https://x/list",
                    "steps": [],
                },
            )()
        )
        briefing = record.render_briefing()
        assert "@e1" not in briefing
        assert "getByRole('button'" in briefing
        assert "not captured in the briefing" in briefing  # truncation is explicit
        assert "### Flow:" in briefing  # flows are always rendered

    def test_roundtrip_dict(self):
        record = ExplorationRecord(
            target_url="https://x", backend="playwright", notes="n", evidence_version=2
        )
        record.pages.append(PageObservation(url="https://x", title="t"))
        restored = ExplorationRecord.from_dict(record.to_dict())
        assert restored.target_url == record.target_url
        assert restored.pages[0].title == "t"
        assert restored.notes == "n"
        assert restored.evidence_version == 2


class TestToolCallNameExtraction:
    """Regression: label-mode tool_calls are FLAT dicts ({"id","name","arguments"}).
    The explore host used to read only the nested wire shape
    (call["function"]["name"]), so every browser_* call fell through to the
    registry dispatcher (running the chat tool without a turn runtime) and the
    frozen DispatchOutcome merge then crashed the task (FrozenInstanceError)."""

    def test_flat_and_nested_shapes(self):
        from deeptutor.agents.webauto.pipeline import _tool_call_name

        assert _tool_call_name({"id": "1", "name": "browser_click", "arguments": "{}"}) == "browser_click"
        assert _tool_call_name({"id": "1", "function": {"name": "rag", "arguments": "{}"}}) == "rag"
        assert _tool_call_name({"id": "1"}) == ""


class TestExploreDispatch:
    @pytest.mark.asyncio
    async def test_flat_browser_call_reaches_backend_not_registry(self, tmp_path, monkeypatch):
        import deeptutor.agents.webauto.pipeline as pipeline_module
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.webauto.backends import BrowserSession

        class _FakeBackend:
            name = "playwright"
            supports_login_state = False

            def __init__(self):
                self.clicked: list[str] = []

            async def click(self, session, selector):
                self.clicked.append(selector)
                return f"Clicked {selector}"

        class _LLMStub:
            binding = "openai"
            model = "stub"
            reasoning_effort = None
            api_key = None
            base_url = None
            api_version = None
            extra_headers = None
            wire_api = None
            api_format = None

        monkeypatch.setattr(pipeline_module, "get_llm_config", lambda: _LLMStub())
        pipeline = pipeline_module.WebAutoPipeline(language="en")
        backend = _FakeBackend()
        session = BrowserSession(backend="playwright", start_url="https://x")
        host = pipeline_module._ExploreLoopHost(
            pipeline=pipeline,
            backend=backend,
            session=session,
            recorder=ExplorationRecorder("https://x", "playwright"),
            shots_dir=tmp_path,
            stream=StreamBus(),
            context=UnifiedContext(session_id="t", metadata={"turn_id": "t"}),
            client=None,
        )
        outcome = await host.dispatch_tools(
            iteration=0,
            tool_calls=[{"id": "c1", "name": "browser_click", "arguments": '{"selector": "#ok"}'}],
        )
        assert backend.clicked == ["#ok"]
        assert len(outcome.tool_messages) == 1
        assert outcome.tool_messages[0]["tool_call_id"] == "c1"
        assert "Clicked #ok" in outcome.tool_messages[0]["content"]

    @pytest.mark.asyncio
    async def test_mixed_batch_merges_without_mutating_frozen_outcome(
        self, tmp_path, monkeypatch
    ):
        """browser call + unknown registry call in one batch must not raise
        FrozenInstanceError (DispatchOutcome is frozen)."""
        import deeptutor.agents.webauto.pipeline as pipeline_module
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.webauto.backends import BrowserSession

        class _FakeBackend:
            name = "playwright"
            supports_login_state = False

            async def back(self, session):
                return "Back"

        class _LLMStub:
            binding = "openai"
            model = "stub"
            reasoning_effort = None
            api_key = None
            base_url = None
            api_version = None
            extra_headers = None
            wire_api = None
            api_format = None

        monkeypatch.setattr(pipeline_module, "get_llm_config", lambda: _LLMStub())
        pipeline = pipeline_module.WebAutoPipeline(language="en")
        host = pipeline_module._ExploreLoopHost(
            pipeline=pipeline,
            backend=_FakeBackend(),
            session=BrowserSession(backend="playwright", start_url="https://x"),
            recorder=ExplorationRecorder("https://x", "playwright"),
            shots_dir=tmp_path,
            stream=StreamBus(),
            context=UnifiedContext(session_id="t", metadata={"turn_id": "t"}),
            client=None,
        )
        outcome = await host.dispatch_tools(
            iteration=0,
            tool_calls=[
                {"id": "c1", "name": "browser_back", "arguments": "{}"},
                {"id": "c2", "name": "no_such_tool", "arguments": "{}"},
            ],
        )
        names = [m["name"] for m in outcome.tool_messages]
        assert "browser_back" in names and "no_such_tool" in names

    def test_empty_observation_never_overwrites_richer_one(self):
        """A hollow sync result (0 elements) must not replace a good
        observation for the same URL — the generator grounds selectors on it."""
        recorder = ExplorationRecorder("https://x", "bsk")
        rich = PageObservation(
            url="https://x", title="rich",
            elements=[ElementInfo(tag="button", name="OK")],
        )
        recorder.observe(rich)
        recorder.observe(PageObservation(url="https://x", title="hollow"))
        record = recorder.build()
        assert len(record.pages[0].elements) == 1
        assert record.pages[0].title == "rich"


class TestFillSubmit:
    """browser_fill(submit=true) presses Enter; a trailing newline means the same."""

    def _host(self, tmp_path, monkeypatch, backend):
        import deeptutor.agents.webauto.pipeline as pipeline_module
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.webauto.backends import BrowserSession

        class _LLMStub:
            binding = "openai"
            model = "stub"
            reasoning_effort = None
            api_key = None
            base_url = None
            api_version = None
            extra_headers = None
            wire_api = None
            api_format = None

        monkeypatch.setattr(pipeline_module, "get_llm_config", lambda: _LLMStub())
        recorder = ExplorationRecorder("https://x", "fake")
        host = pipeline_module._ExploreLoopHost(
            pipeline=pipeline_module.WebAutoPipeline(language="en"),
            backend=backend,
            session=BrowserSession(backend="fake", start_url="https://x"),
            recorder=recorder,
            shots_dir=tmp_path,
            stream=StreamBus(),
            context=UnifiedContext(session_id="t", metadata={"turn_id": "t"}),
            client=None,
        )
        return host, recorder

    @pytest.mark.asyncio
    async def test_submit_presses_enter(self, tmp_path, monkeypatch):
        class _Backend:
            name = "fake"
            supports_login_state = False

            def __init__(self):
                self.calls = []

            async def fill(self, session, selector, value):
                self.calls.append(("fill", selector, value))
                return f"Filled {selector}"

            async def press(self, session, selector, key):
                self.calls.append(("press", selector, key))
                return f"Pressed {key}"

        backend = _Backend()
        host, recorder = self._host(tmp_path, monkeypatch, backend)
        out = await host.dispatch_tools(
            iteration=0,
            tool_calls=[
                {"id": "a", "name": "browser_fill", "arguments": json.dumps({"selector": "#q", "value": "milk", "submit": True})},
                {"id": "b", "name": "browser_fill", "arguments": json.dumps({"selector": "#q", "value": "tea\n"})},
                {"id": "c", "name": "browser_fill", "arguments": json.dumps({"selector": "#n", "value": "plain"})},
            ],
        )
        assert backend.calls == [
            ("fill", "#q", "milk"), ("press", "#q", "Enter"),
            ("fill", "#q", "tea"), ("press", "#q", "Enter"),
            ("fill", "#n", "plain"),
        ]
        assert "Pressed Enter" in out.tool_messages[0]["content"]
        actions = [s.action for s in recorder._steps]
        assert actions == ["fill", "press", "fill", "press", "fill"]

    @pytest.mark.asyncio
    async def test_backend_without_press_explains(self, tmp_path, monkeypatch):
        class _Backend:
            name = "fake"
            supports_login_state = False

            async def fill(self, session, selector, value):
                return f"Filled {selector}"

        host, _ = self._host(tmp_path, monkeypatch, _Backend())
        out = await host.dispatch_tools(
            iteration=0,
            tool_calls=[{"id": "a", "name": "browser_fill", "arguments": json.dumps({"selector": "#q", "value": "x", "submit": True})}],
        )
        assert "cannot press keys" in out.tool_messages[0]["content"]


def test_leading_slash_goto_flagged():
    from deeptutor.agents.webauto.pipeline import _collect_script_issues

    base = "import {{ test, expect }} from '@playwright/test';\ntest('t', async ({{ page }}) => {{ await page.goto({}); await expect(page).toHaveTitle(/x/); }});"
    flag = "leading_slash_drops_base_path_use_./_or_path_without_slash"
    assert flag in _collect_script_issues({"title": "t", "content": base.format("'/'")})
    assert flag in _collect_script_issues({"title": "t", "content": base.format('"/orders"')})
    for ok in ("'./'", "'orders'", "'./#/active'"):
        assert flag not in _collect_script_issues({"title": "t", "content": base.format(ok)})


class TestLocatorEvidence:
    """Generation-side gate: every script locator must be observed."""

    def _record(self) -> ExplorationRecord:
        record = ExplorationRecord(target_url="https://x", backend="playwright")
        record.pages.append(
            PageObservation(
                url="https://x/login",
                title="Login",
                elements=[
                    ElementInfo(
                        tag="input",
                        role="textbox",
                        name="Username",
                        selector_candidates=[
                            "getByTestId('username')",
                            "getByLabel('Username')",
                            "getByPlaceholder('Username')",
                            "locator('#user-name')",
                            "locator('input#user-name')",
                        ],
                    ),
                    ElementInfo(
                        tag="button",
                        role="button",
                        name="Login",
                        selector_candidates=["getByRole('button', { name: 'Login' })"],
                    ),
                ],
            )
        )
        return record

    def test_observable_locators_pass(self):
        content = """
        await page.getByTestId('username').fill('u');
        await page.getByRole('button', { name: 'Login' }).click();
        await page.locator('#user-name').fill('u');
        """
        assert verify_script_locators(content, self._record()) == []

    def test_invented_locators_are_reported(self):
        content = """
        await page.getByTestId('email-address').fill('u');
        await page.getByRole('button', { name: 'Sign in now' }).click();
        """
        unverified = verify_script_locators(content, self._record())
        assert any("email-address" in item for item in unverified)
        assert any("Sign in now" in item for item in unverified)

    def test_invented_python_locators_are_reported(self):
        content = """
        page.get_by_test_id("nope").fill("x")
        page.get_by_role("link", name="Docs").click()
        """
        unverified = verify_script_locators(content, self._record())
        assert any("nope" in item for item in unverified)
        assert any("Docs" in item for item in unverified)
