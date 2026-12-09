"""Unit tests for the BrowserSkill backend: protocol-1.9 sync handshake
(against a fake ``bsk`` CLI), VOM observation parsing, stale-context retry
rules, and backend resolution."""

from __future__ import annotations

import json
import sys

import pytest

from deeptutor.services.webauto.backends import (
    BackendUnavailableError,
    resolve_backend,
)
from deeptutor.services.webauto.backends.bsk import BskBackend, BskError, _page_from_sync


VOM_TEXT = """@vom 1
@view 783x465
@layers 1 focus=L1
L1 page
  RootWebArea "Example Domain"
    paragraph "Some intro text"
    @e1 link "Learn more" [→ iana.org]
    @e2 button "Sign in"
"""

SYNC_PAYLOAD = {
    "context_id": "ctx-1",
    "observation_id": "obs-1",
    "tab_id": 42,
    "observation": {"observation_id": "obs-1", "text": VOM_TEXT, "ref_count": 2},
    "state": {"mode": "ready"},
}


@pytest.fixture()
def fake_bsk(tmp_path):
    """A fake ``bsk`` CLI speaking the protocol-1.9 surface with JSON."""
    log = tmp_path / "calls.jsonl"
    script = tmp_path / "fake_bsk.py"
    script.write_text(
        """import json, sys
argv = sys.argv[1:]
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
if argv[:2] == ["session", "start"]:
    print(json.dumps({{"session_id": "sess-1"}}))
elif argv[:2] == ["cooperate", "sync"]:
    print(json.dumps({sync!r}))
elif argv[:2] == ["tab", "list"]:
    print(json.dumps({{"tabs": [{{"tab_id": 42, "url": "https://app.example.com", "title": "App", "scope": "agent"}}]}}))
elif argv and argv[0] == "navigate":
    print(json.dumps({{"url": argv[1], "final_url": argv[1]}}))
else:
    print(json.dumps({{"ok": True}}))
""".format(log=str(log), sync=SYNC_PAYLOAD),
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def _read_calls(log_path) -> list[list[str]]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]


class TestBskProtocol19:
    @pytest.mark.asyncio
    async def test_open_syncs_and_observe_reads_vom(self, fake_bsk, tmp_path):
        backend = BskBackend(bsk_path=fake_bsk)
        session = await backend.open("https://app.example.com")
        assert session.state["session_id"] == "sess-1"
        # open() navigated, then synced: context + observation captured.
        assert session.state["context_id"] == "ctx-1"
        assert session.state["observation_id"] == "obs-1"

        page = await backend.observe(session)
        assert page.title == "App"  # tab list fills the title
        assert page.url == "https://app.example.com"
        assert len(page.elements) == 2
        link = page.elements[0]
        assert link.role == "link" and link.name == "Learn more"
        assert link.selector_candidates[0] == "@e1"
        # Script-facing candidates are ready-to-use Playwright calls; ``@eN``
        # stays first only for the exploration loop.
        assert any("getByRole('link'" in c for c in link.selector_candidates)

        await backend.click(session, "@e1")
        await backend.close(session)
        assert session.closed

        calls = _read_calls(tmp_path / "calls.jsonl")
        click_call = next(c for c in calls if c and c[0] == "click")
        assert "--context" in click_call
        assert "ctx-1" in click_call
        sync_count = sum(1 for c in calls if c[:2] == ["cooperate", "sync"])
        assert sync_count >= 2  # post-navigation sync + observe sync

    @pytest.mark.asyncio
    async def test_missing_executable_raises_bsk_error(self, tmp_path):
        backend = BskBackend(bsk_path=str(tmp_path / "nope"))
        with pytest.raises(BskError, match="not found"):
            await backend.open("https://x")


class TestStaleContextRetry:
    @pytest.mark.asyncio
    async def test_stale_context_resyncs_and_retries_when_no_effect(self, tmp_path):
        """First click fails with control_context_invalid + effect_state=none;
        the backend must re-sync and retry once, succeeding."""
        log = tmp_path / "calls.jsonl"
        script = tmp_path / "fake_bsk.py"
        script.write_text(
            """import json, sys, os
argv = sys.argv[1:]
state_file = {state!r}
clicks = 0
if os.path.exists(state_file):
    clicks = int(open(state_file).read() or "0")
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
if argv[:2] == ["session", "start"]:
    print(json.dumps({{"session_id": "s1"}}))
elif argv[:2] == ["cooperate", "sync"]:
    print(json.dumps({sync!r}))
elif argv[:2] == ["tab", "list"]:
    print(json.dumps({{"tabs": []}}))
elif argv and argv[0] == "click":
    if clicks == 0:
        with open(state_file, "w") as fh:
            fh.write("1")
        print(json.dumps({{"code": "permission_denied", "message": "Page interaction coverage changed; wait and synchronize", "exit_code": 1, "data": {{"reason": "control_context_invalid", "effect_state": "none"}}}}))
        sys.exit(1)
    print(json.dumps({{"ok": True}}))
else:
    print(json.dumps({{"ok": True}}))
""".format(log=str(log), sync={**SYNC_PAYLOAD, "context_id": "ctx-1"}, state=str(tmp_path / "clicks.state")),
            encoding="utf-8",
        )
        backend = BskBackend(bsk_path=[sys.executable, str(script)])
        session = await backend.open("https://x")
        # Poison the context: the fake rejects clicks carrying ctx-1...
        session.state["context_id"] = "ctx-1"
        result = await backend.click(session, "@e1")
        assert result.startswith("Clicked")
        # ...but the re-sync installs a fresh context (same id here; the retry
        # path is what matters) — click succeeded after exactly one failure.
        calls = _read_calls(log)
        assert sum(1 for c in calls if c and c[0] == "click") == 2

    @pytest.mark.asyncio
    async def test_unknown_effect_is_never_replayed(self, tmp_path):
        """effect_state=unknown → no blind retry (bsk's own guidance)."""
        script = tmp_path / "fake_bsk.py"
        script.write_text(
            """import json, sys
argv = sys.argv[1:]
if argv[:2] == ["session", "start"]:
    print(json.dumps({{"session_id": "s1"}}))
elif argv[:2] == ["cooperate", "sync"]:
    print(json.dumps({sync!r}))
elif argv[:2] == ["tab", "list"]:
    print(json.dumps({{"tabs": []}}))
elif argv and argv[0] == "click":
    print(json.dumps({{"code": "permission_denied", "message": "wait and synchronize", "exit_code": 1, "data": {{"reason": "control_context_invalid", "effect_state": "unknown"}}}}))
    sys.exit(1)
else:
    print(json.dumps({{"ok": True}}))
""".format(sync=SYNC_PAYLOAD),
            encoding="utf-8",
        )
        backend = BskBackend(bsk_path=[sys.executable, str(script)])
        session = await backend.open("https://x")
        with pytest.raises(BskError, match="synchronize"):
            await backend.click(session, "@e1")


class TestVomParsing:
    def test_page_from_sync_extracts_refs_and_title(self):
        page = _page_from_sync(SYNC_PAYLOAD, fallback_url="https://x")
        assert page.title == "Example Domain"  # RootWebArea title
        assert page.url == "https://x"
        assert len(page.elements) == 2
        assert page.elements[1].role == "button"
        assert page.elements[1].selector_candidates[0] == "@e2"

    def test_empty_payload(self):
        page = _page_from_sync({}, fallback_url="https://f")
        assert page.url == "https://f"
        assert page.elements == []


class TestBackendResolution:
    @pytest.mark.asyncio
    async def test_explicit_bsk_missing_raises(self, monkeypatch):
        monkeypatch.setattr(
            "deeptutor.services.webauto.backends.bsk_available", lambda *a, **k: False
        )
        monkeypatch.setattr(
            "deeptutor.services.webauto.backends.playwright_available", lambda: False
        )
        with pytest.raises(BackendUnavailableError, match="bsk|BrowserSkill"):
            await resolve_backend("bsk")

    @pytest.mark.asyncio
    async def test_auto_without_anything_raises(self, monkeypatch):
        monkeypatch.setattr(
            "deeptutor.services.webauto.backends.bsk_available", lambda *a, **k: False
        )
        monkeypatch.setattr(
            "deeptutor.services.webauto.backends.playwright_available", lambda: False
        )
        with pytest.raises(BackendUnavailableError):
            await resolve_backend("auto")
