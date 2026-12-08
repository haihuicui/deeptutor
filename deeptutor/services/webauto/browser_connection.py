"""BrowserSkill connection service — daemon lifecycle, pairing, devices.

Wraps the stock ``bsk`` daemon commands (verified against bsk 0.4.2):

* ``bsk status --json`` — daemon probe (version, protocol, browsers, sessions)
* ``bsk daemon pair --json`` — one-use pairing link (plain-text stdout,
  ``<public_url>#<token>``, 5-minute TTL; **requires server mode**)
* ``bsk daemon devices --json`` — paired remote browsers
* ``bsk daemon revoke [--all | DEVICE_ID] --json``
* ``bsk daemon start [--mode server ...]`` / ``stop`` — lifecycle

Two connection modes, mirroring the WeKnora toolbox surface:

* **local** — the daemon runs on the DeepTutor host in local mode; the
  user's browser extension connects to it directly (no pairing). This is
  the desktop/personal-mode deployment.
* **remote** — the daemon runs on the DeepTutor server in *server* mode
  (``--mode server``) and browsers connect outbound over (W)WS using a
  one-use pairing link. Non-loopback listen requires TLS; the common
  deployment is loopback listen behind a TLS-terminating reverse proxy
  that forwards the extension WebSocket path.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from deeptutor.services.path_service import get_path_service
from deeptutor.services.settings.interface_settings import atomic_update

logger = logging.getLogger(__name__)

MODE_LOCAL = "local"
MODE_REMOTE = "remote"
CONNECTION_MODES: tuple[str, ...] = (MODE_LOCAL, MODE_REMOTE)

_DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": MODE_LOCAL,
    # Remote mode: the public (W)WS URL browsers use, path included — it is
    # embedded verbatim into pairing links. E.g. wss://deeptutor.example.com/bsk/extension
    "public_url": "",
    "listen": "127.0.0.1",
    "tls_cert": "",
    "tls_key": "",
}

_PAIR_EXPIRES_S = 300  # bsk's default one-use pairing TTL (5m)
_SPAWN_GRACE_S = 1.5  # how long a fresh server-mode daemon must survive
_PROBE_TIMEOUT_S = 8.0
_ACTION_TIMEOUT_S = 20.0


class BrowserConnectionError(RuntimeError):
    """A daemon action failed; ``hint`` carries bsk's own guidance."""

    def __init__(self, message: str, *, hint: str = "", code: str = "") -> None:
        super().__init__(message)
        self.hint = hint
        self.code = code


def _bsk_path() -> str | None:
    return shutil.which("bsk")


def _settings_file() -> Path:
    return get_path_service().get_user_root() / "settings" / "browser_connection.json"


def get_browser_settings() -> dict[str, Any]:
    path = _settings_file()
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                merged = dict(_DEFAULT_SETTINGS)
                merged.update({k: v for k, v in saved.items() if k in _DEFAULT_SETTINGS})
                if merged["mode"] not in CONNECTION_MODES:
                    merged["mode"] = MODE_LOCAL
                return merged
        except Exception:
            pass
    return dict(_DEFAULT_SETTINGS)


def update_browser_settings(patch: dict[str, Any]) -> dict[str, Any]:
    allowed = {k: v for k, v in patch.items() if k in _DEFAULT_SETTINGS}
    if "mode" in allowed and allowed["mode"] not in CONNECTION_MODES:
        raise BrowserConnectionError(f"invalid mode: {allowed['mode']}")
    for key in ("public_url", "listen", "tls_cert", "tls_key"):
        if isinstance(allowed.get(key), str):
            allowed[key] = allowed[key].strip()
    merged = {**get_browser_settings(), **allowed}
    if merged["mode"] == MODE_REMOTE and not merged.get("public_url"):
        # bsk refuses ``--mode server`` without it, which would leave no
        # daemon at all (pairing then fails with a confusing auto-start hint).
        raise BrowserConnectionError(
            "remote mode requires the public WebSocket URL (e.g. wss://host/bsk/extension, "
            "or ws://127.0.0.1:<port>/extension behind an SSH tunnel)"
        )
    saved = atomic_update(
        _settings_file(),
        lambda stored: {**stored, **allowed},
    )
    return get_browser_settings() if isinstance(saved, dict) else dict(_DEFAULT_SETTINGS)


async def _run_bsk(
    argv: list[str],
    *,
    timeout: float = _ACTION_TIMEOUT_S,
) -> tuple[int, str, str]:
    """Run one bsk command; return (exit code, stdout, stderr)."""
    bsk = _bsk_path()
    if bsk is None:
        raise BrowserConnectionError(
            "BrowserSkill CLI (bsk) not found on PATH",
            hint="install the bsk CLI and re-open this page",
            code="bsk_missing",
        )
    # Capture into temp files, not pipes: ``bsk daemon start`` forks a
    # background daemon that inherits the output handles, so reading a pipe to
    # EOF would block until that daemon exits (→ spurious timeout).
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        try:
            proc = await asyncio.create_subprocess_exec(
                bsk, *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
            )
        except FileNotFoundError as exc:
            raise BrowserConnectionError(f"bsk not executable: {exc}", code="bsk_missing") from exc
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise BrowserConnectionError(f"bsk {' '.join(argv)} timed out") from None
        out_f.seek(0)
        err_f.seek(0)
        stdout, stderr = out_f.read(), err_f.read()
    return (
        proc.returncode or 0,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
    )


def _parse_bsk_json(text: str) -> Any:
    """bsk emits JSON on stdout; on error the payload may ride stderr instead."""
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _raise_for_error(payload: Any, fallback: str) -> None:
    """Map bsk's structured error envelope ({code, message, hint}) to our error."""
    if isinstance(payload, dict) and (payload.get("exit_code") not in (None, 0)):
        raise BrowserConnectionError(
            str(payload.get("message") or fallback),
            hint=str(payload.get("hint") or ""),
            code=str(payload.get("code") or ""),
        )


async def probe_daemon() -> dict[str, Any]:
    """``bsk status --json`` → normalized daemon probe (never raises)."""
    try:
        code, out, err = await _run_bsk(["status", "--json"], timeout=_PROBE_TIMEOUT_S)
    except BrowserConnectionError as exc:
        return {"running": False, "error": str(exc)}
    payload = _parse_bsk_json(out) or _parse_bsk_json(err)
    if code != 0 or not isinstance(payload, dict):
        return {"running": False, "error": out or err or f"exit {code}"}
    browsers = payload.get("browsers")
    return {
        "running": True,
        "version": str(payload.get("daemon_version") or ""),
        "protocol": str(payload.get("protocol_version") or ""),
        "pid": payload.get("pid"),
        "uptime_secs": payload.get("uptime_secs"),
        "browsers_connected": len(browsers) if isinstance(browsers, list) else 0,
        "browsers": browsers if isinstance(browsers, list) else [],
    }


async def list_devices() -> list[dict[str, Any]]:
    """Paired remote browsers (``bsk daemon devices --json``).

    bsk ≥0.5 keeps revoked/expired grants in the listing as history — only
    ``status == "active"`` entries are real devices, the rest are filtered.
    """
    try:
        code, out, err = await _run_bsk(["daemon", "devices", "--json"], timeout=_PROBE_TIMEOUT_S)
    except BrowserConnectionError:
        return []
    payload = _parse_bsk_json(out)
    if isinstance(payload, list):
        return [
            d for d in payload if isinstance(d, dict) and str(d.get("status") or "") == "active"
        ]
    return []


async def get_connection_status() -> dict[str, Any]:
    """Full status for the browser-connection panel."""
    settings = get_browser_settings()
    installed = _bsk_path() is not None
    daemon = await probe_daemon() if installed else {"running": False}
    devices = await list_devices() if installed and daemon.get("running") else []
    connected = bool(daemon.get("running")) and int(daemon.get("browsers_connected") or 0) > 0
    # The panel's three-state pill mirrors WeKnora: connected / offline
    # (paired but not connected) / not paired.
    state = "connected" if connected else ("offline" if devices else "not_paired")
    return {
        "enabled": installed,
        "state": state,
        "daemon": daemon,
        "devices": devices,
        "settings": settings,
        "min_extension_version": "0.4.1",
        "extension_stores": {
            "chrome": "https://chromewebstore.google.com/detail/hhcmgoofomhgciiibhipgmgkgnoenaoi",
            "edge": "https://microsoftedge.microsoft.com/addons/detail/browserskill/emacgiaaaiojkkpkddmmdfhmokgmnikg",
        },
    }


async def create_pairing_link(origin: str = "") -> dict[str, Any]:
    """Generate a one-use pairing link (server mode must be running)."""
    argv = ["daemon", "pair", "--json"]
    code, out, err = await _run_bsk(argv, timeout=_ACTION_TIMEOUT_S)
    payload = _parse_bsk_json(out) or _parse_bsk_json(err)
    _raise_for_error(payload, f"bsk daemon pair exited {code}")
    if code != 0:
        raise BrowserConnectionError(out or err or f"exit {code}")
    # bsk prints the bare link (``<public_url>#<token>``) even under --json.
    link = ""
    if isinstance(payload, dict):
        link = str(payload.get("pairing_link") or payload.get("link") or "")
    if not link:
        link = out.splitlines()[0].strip() if out else ""
    if not link or "#" not in link:
        raise BrowserConnectionError(f"unexpected pairing output: {out[:200]}")
    return {"pairing_link": link, "expires_in": _PAIR_EXPIRES_S}


async def revoke_devices(device_id: str = "", *, revoke_all: bool = False) -> dict[str, Any]:
    """Revoke one device grant, or every grant + outstanding pairing links."""
    if revoke_all or not device_id:
        argv = ["daemon", "revoke", "--all", "--json"]
    else:
        argv = ["daemon", "revoke", device_id, "--json"]
    code, out, err = await _run_bsk(argv, timeout=_ACTION_TIMEOUT_S)
    payload = _parse_bsk_json(out) or _parse_bsk_json(err)
    _raise_for_error(payload, f"bsk daemon revoke exited {code}")
    if code != 0:
        raise BrowserConnectionError(out or err or f"exit {code}")
    return {"revoked": True}


async def restart_daemon() -> dict[str, Any]:
    """Apply the stored settings: restart the daemon in the configured mode.

    Local mode → plain restart (bsk's default managed daemon). Remote mode →
    stop, then spawn a detached ``--mode server`` process with the configured
    listen/TLS/public-url flags. Returns the post-restart probe.
    """
    settings = get_browser_settings()
    # Stop is idempotent; bsk no-ops when nothing is running.
    await _run_bsk(["daemon", "stop"], timeout=_ACTION_TIMEOUT_S)
    if settings["mode"] == MODE_LOCAL:
        code, out, err = await _run_bsk(["daemon", "start"], timeout=_ACTION_TIMEOUT_S)
        if code != 0 and "already" not in (out + err).lower():
            raise BrowserConnectionError(out or err or f"daemon start exited {code}")
    else:
        if not settings.get("public_url"):
            raise BrowserConnectionError(
                "remote mode requires the public WebSocket URL — set it and apply again"
            )
        argv = ["daemon", "start", "--mode", "server", "--listen", settings["listen"]]
        if settings.get("public_url"):
            argv += ["--public-url", settings["public_url"]]
        if settings.get("tls_cert") and settings.get("tls_key"):
            argv += ["--tls-cert", settings["tls_cert"], "--tls-key", settings["tls_key"]]
        proc = _spawn_detached_daemon(argv)
        # A config error (bad URL, TLS files, port in use) makes bsk exit at
        # once; surface its message instead of "daemon not running" later.
        await asyncio.sleep(_SPAWN_GRACE_S)
        if proc is not None and proc.poll() is not None:
            raise BrowserConnectionError(
                f"bsk server-mode daemon exited ({proc.returncode}): {_daemon_log_tail()}"
            )
    # The server-mode process needs a moment before it answers status.
    await asyncio.sleep(2)
    return await probe_daemon()


def _daemon_log_file() -> Path:
    return _settings_file().with_name("bsk-server-daemon.log")


def _daemon_log_tail(limit: int = 600) -> str:
    try:
        text = _daemon_log_file().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no output)"
    import re

    text = re.sub(r"\x1b\[[0-9;]*m", "", text).strip()
    return text[-limit:] or "(no output)"


def _spawn_detached_daemon(argv: list[str]) -> subprocess.Popen | None:
    """Spawn ``bsk daemon start --mode server`` detached from the app process
    (it stays in the foreground by design, so it must not block us)."""
    bsk = _bsk_path()
    if bsk is None:
        raise BrowserConnectionError("BrowserSkill CLI (bsk) not found on PATH", code="bsk_missing")
    log_path = _daemon_log_file()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_f = open(log_path, "wb")  # noqa: SIM115 - handed to the child process
    kwargs: dict[str, Any] = {
        "stdout": log_f,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        )
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen([bsk, *argv], **kwargs)
    except OSError as exc:
        raise BrowserConnectionError(f"failed to launch daemon: {exc}") from exc
    finally:
        log_f.close()
    _SPAWNED.append(proc)
    # Reap earlier children that have exited so they don't linger as zombies.
    _SPAWNED[:] = [p for p in _SPAWNED if p.poll() is None]
    return proc


_SPAWNED: list[subprocess.Popen] = []


__all__ = [
    "BrowserConnectionError",
    "CONNECTION_MODES",
    "MODE_LOCAL",
    "MODE_REMOTE",
    "create_pairing_link",
    "get_browser_settings",
    "get_connection_status",
    "list_devices",
    "probe_daemon",
    "restart_daemon",
    "revoke_devices",
    "update_browser_settings",
]
