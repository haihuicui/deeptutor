"""Windows code paths of the webauto sandbox, simulated on any OS."""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.services.webauto import sandbox as sb


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(sb, "_IS_WINDOWS", True)
    monkeypatch.setattr(
        sb,
        "load_settings",
        lambda: {
            "timeout_s": 180,
            "sandbox": {
                "mode": "auto",
                "user": "dtrunner",
                "root": "/var/lib/deeptutor-runner",
                "memory_mb": 1536,
                "cpu_percent": 150,
                "tasks_max": 512,
            },
        },
    )


def test_windows_sandbox_is_in_process(windows, tmp_path: Path) -> None:
    box = sb.get_sandbox(tmp_path)
    assert box.isolated is False
    assert box.root == tmp_path
    assert "Windows" in box.reason
    assert box.python_bin == tmp_path / "pyenv" / "Scripts" / "python.exe"


def test_windows_env_keeps_required_vars(windows, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setenv("SECRET_TOKEN", "must-not-leak")
    box = sb.get_sandbox(tmp_path)
    env = box.base_env(tmp_path / "w")
    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["PATHEXT"] == ".COM;.EXE;.BAT;.CMD"
    assert env["TEMP"] == str(tmp_path / "w")
    assert env["PYTHONUTF8"] == "1"
    assert "SECRET_TOKEN" not in env


def test_windows_kill_uses_taskkill(windows, monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    sb._kill_group(4242)
    assert calls == [["taskkill", "/PID", "4242", "/T", "/F"]]
