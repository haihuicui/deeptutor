"""Unit tests for the BrowserSkill connection service (settings, probes,
pairing, revoke, daemon restart) with the bsk CLI layer mocked."""

from __future__ import annotations

import json
import sys

import pytest

from deeptutor.services.webauto import browser_connection as bc


@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "_settings_file", lambda: tmp_path / "browser_connection.json")
    return tmp_path / "browser_connection.json"


class TestSettings:
    def test_defaults(self, settings_file):
        settings = bc.get_browser_settings()
        assert settings["mode"] == "local"
        assert settings["listen"] == "127.0.0.1"

    def test_update_roundtrip(self, settings_file):
        saved = bc.update_browser_settings({"mode": "remote", "public_url": "wss://x/extension"})
        assert saved["mode"] == "remote"
        again = bc.get_browser_settings()
        assert again["public_url"] == "wss://x/extension"
        assert again["listen"] == "127.0.0.1"  # untouched keys keep defaults

    def test_invalid_mode_rejected(self, settings_file):
        with pytest.raises(bc.BrowserConnectionError):
            bc.update_browser_settings({"mode": "satellite"})

    def test_remote_requires_public_url(self, settings_file):
        with pytest.raises(bc.BrowserConnectionError):
            bc.update_browser_settings({"mode": "remote", "public_url": "  "})
        assert bc.get_browser_settings()["mode"] == "local"
        bc.update_browser_settings({"mode": "remote", "public_url": " ws://127.0.0.1:52801/extension "})
        assert bc.get_browser_settings()["public_url"] == "ws://127.0.0.1:52801/extension"
        with pytest.raises(bc.BrowserConnectionError):
            bc.update_browser_settings({"public_url": ""})

    def test_unknown_keys_dropped(self, settings_file):
        saved = bc.update_browser_settings({"evil": True})
        assert "evil" not in saved


class TestProbes:
    @pytest.mark.asyncio
    async def test_status_running(self, settings_file, monkeypatch):
        async def fake_run(argv, *, timeout=20.0):
            if argv[:2] == ["status", "--json"]:
                return 0, json.dumps(
                    {
                        "daemon_version": "0.4.2",
                        "protocol_version": "1.8",
                        "pid": 42,
                        "browsers": [{"label": "Chrome"}],
                    }
                ), ""
            if argv[:3] == ["daemon", "devices", "--json"]:
                return 0, "[]", ""
            raise AssertionError(argv)

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        monkeypatch.setattr(bc, "_bsk_path", lambda: "/usr/bin/bsk")
        status = await bc.get_connection_status()
        assert status["enabled"] is True
        assert status["state"] == "connected"
        assert status["daemon"]["version"] == "0.4.2"
        assert status["daemon"]["browsers_connected"] == 1

    @pytest.mark.asyncio
    async def test_status_offline_when_devices_but_no_browsers(self, settings_file, monkeypatch):
        async def fake_run(argv, *, timeout=20.0):
            if argv[:2] == ["status", "--json"]:
                return 0, json.dumps({"daemon_version": "0.4.2", "browsers": []}), ""
            if argv[:3] == ["daemon", "devices", "--json"]:
                return 0, json.dumps(
                    [
                        {"id": "dev-1", "label": "Office PC", "status": "active"},
                        {"id": "dev-old", "label": "Revoked PC", "status": "revoked"},
                    ]
                ), ""
            raise AssertionError(argv)

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        monkeypatch.setattr(bc, "_bsk_path", lambda: "/usr/bin/bsk")
        status = await bc.get_connection_status()
        assert status["state"] == "offline"
        # bsk ≥0.5 keeps revoked grants in the listing as history — only
        # active grants may surface as devices.
        assert [d["label"] for d in status["devices"]] == ["Office PC"]

    @pytest.mark.asyncio
    async def test_status_disabled_without_bsk(self, settings_file, monkeypatch):
        monkeypatch.setattr(bc, "_bsk_path", lambda: None)
        status = await bc.get_connection_status()
        assert status["enabled"] is False
        assert status["state"] == "not_paired"
        assert status["daemon"]["running"] is False


class TestPairing:
    @pytest.mark.asyncio
    async def test_pair_parses_plain_text_link(self, settings_file, monkeypatch):
        async def fake_run(argv, *, timeout=20.0):
            assert argv[:3] == ["daemon", "pair", "--json"]
            return 0, "ws://127.0.0.1:52801/extension#TOKEN123\n", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        result = await bc.create_pairing_link()
        assert result["pairing_link"].endswith("#TOKEN123")
        assert result["expires_in"] == 300

    @pytest.mark.asyncio
    async def test_pair_maps_structured_error(self, settings_file, monkeypatch):
        async def fake_run(argv, *, timeout=20.0):
            return 2, "", json.dumps(
                {
                    "code": "no_server_mode",
                    "message": "start `bsk daemon start --mode server` first",
                    "hint": "restart in server mode",
                    "exit_code": 2,
                }
            )

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        with pytest.raises(bc.BrowserConnectionError) as excinfo:
            await bc.create_pairing_link()
        assert excinfo.value.code == "no_server_mode"
        assert "server" in excinfo.value.hint

    @pytest.mark.asyncio
    async def test_pair_rejects_link_without_token(self, settings_file, monkeypatch):
        async def fake_run(argv, *, timeout=20.0):
            return 0, "ws://no-token-here", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        with pytest.raises(bc.BrowserConnectionError, match="unexpected pairing output"):
            await bc.create_pairing_link()


class TestRevoke:
    @pytest.mark.asyncio
    async def test_revoke_all(self, settings_file, monkeypatch):
        seen = {}

        async def fake_run(argv, *, timeout=20.0):
            seen["argv"] = argv
            return 0, "{}", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        result = await bc.revoke_devices(revoke_all=True)
        assert result["revoked"] is True
        assert seen["argv"] == ["daemon", "revoke", "--all", "--json"]

    @pytest.mark.asyncio
    async def test_revoke_one_device(self, settings_file, monkeypatch):
        seen = {}

        async def fake_run(argv, *, timeout=20.0):
            seen["argv"] = argv
            return 0, "{}", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        await bc.revoke_devices("dev-9")
        assert seen["argv"] == ["daemon", "revoke", "dev-9", "--json"]


class TestRestart:
    @pytest.mark.asyncio
    async def test_remote_spawns_server_mode(self, settings_file, monkeypatch):
        bc.update_browser_settings(
            {
                "mode": "remote",
                "public_url": "wss://deeptutor.example.com/bsk/extension",
                "tls_cert": "/etc/ssl/cert.pem",
                "tls_key": "/etc/ssl/key.pem",
            }
        )
        calls: list[list[str]] = []
        spawned: list[list[str]] = []

        async def fake_run(argv, *, timeout=20.0):
            calls.append(argv)
            return 0, "{}", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        monkeypatch.setattr(bc, "_spawn_detached_daemon", lambda argv: spawned.append(argv))
        monkeypatch.setattr(bc.asyncio, "sleep", _instant)

        await bc.restart_daemon()
        assert calls[0] == ["daemon", "stop"]
        assert spawned, "remote mode must spawn a detached server-mode daemon"
        argv = spawned[0]
        assert argv[:3] == ["daemon", "start", "--mode"]
        assert "server" in argv
        assert "wss://deeptutor.example.com/bsk/extension" in argv
        assert "/etc/ssl/cert.pem" in argv and "/etc/ssl/key.pem" in argv

    @pytest.mark.asyncio
    async def test_local_plain_restart(self, settings_file, monkeypatch):
        bc.update_browser_settings({"mode": "local"})
        calls: list[list[str]] = []
        spawned: list[list[str]] = []

        async def fake_run(argv, *, timeout=20.0):
            calls.append(argv)
            return 0, "{}", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        monkeypatch.setattr(bc, "_spawn_detached_daemon", lambda argv: spawned.append(argv))
        monkeypatch.setattr(bc.asyncio, "sleep", _instant)

        await bc.restart_daemon()
        assert calls[0] == ["daemon", "stop"]
        assert calls[1] == ["daemon", "start"]
        assert not spawned


class TestRunBsk:
    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
    @pytest.mark.asyncio
    async def test_background_child_does_not_block(self, settings_file, monkeypatch, tmp_path):
        # Mimics ``bsk daemon start``: prints, then leaves a child holding stdout.
        fake = tmp_path / "bsk"
        fake.write_text("#!/bin/sh\necho started\n(sleep 30) &\nexit 0\n")
        fake.chmod(0o755)
        monkeypatch.setattr(bc, "_bsk_path", lambda: str(fake))
        code, out, _ = await bc._run_bsk(["daemon", "start"], timeout=5)
        assert code == 0 and out == "started"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
    @pytest.mark.asyncio
    async def test_spawn_failure_is_reported(self, settings_file, monkeypatch, tmp_path):
        fake = tmp_path / "bsk"
        fake.write_text("#!/bin/sh\necho 'error: server mode requires --public-url'\nexit 2\n")
        fake.chmod(0o755)
        bc.update_browser_settings({"mode": "remote", "public_url": "ws://127.0.0.1:1/extension"})

        async def fake_run(argv, *, timeout=20.0):
            return 0, "{}", ""

        monkeypatch.setattr(bc, "_run_bsk", fake_run)
        monkeypatch.setattr(bc, "_bsk_path", lambda: str(fake))
        with pytest.raises(bc.BrowserConnectionError, match="requires --public-url"):
            await bc.restart_daemon()


async def _instant(*args, **kwargs):
    return None
