"""Contract tests for the web-automation REST router (script library,
exploration runs, screenshots, environment probe, validation endpoint)."""

from __future__ import annotations

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import webauto as webauto_router
from deeptutor.services.webauto.store import WebAutoStore


@pytest.fixture()
def store(tmp_path):
    instance = WebAutoStore(tmp_path / "webauto.db")
    yield instance
    instance._conn.close()


@pytest.fixture()
def client(store, monkeypatch, tmp_path):
    monkeypatch.setattr(webauto_router, "get_webauto_store", lambda: store)

    class _Paths:
        def get_user_root(self):
            return tmp_path

    monkeypatch.setattr(webauto_router, "get_path_service", lambda: _Paths())
    app = FastAPI()
    app.include_router(webauto_router.router, prefix="/api/webauto")
    with TestClient(app) as test_client:
        yield test_client


def _insert_script(store, **overrides) -> int:
    fields = {
        "title": "Login happy path",
        "target_url": "https://app.example.com",
        "language": "typescript",
        "content": "import { test, expect } from '@playwright/test';",
    }
    fields.update(overrides)
    return store.insert_script(fields)


class TestScriptLibrary:
    def test_empty_list(self, client):
        resp = client.get("/api/webauto/scripts")
        assert resp.status_code == 200
        assert resp.json() == {"scripts": [], "total": 0}

    def test_crud_roundtrip(self, client, store):
        script_id = _insert_script(store)

        detail = client.get(f"/api/webauto/scripts/{script_id}")
        assert detail.status_code == 200
        assert detail.json()["status"] == "draft"

        patched = client.patch(f"/api/webauto/scripts/{script_id}", json={"title": "Renamed"})
        assert patched.status_code == 200
        assert patched.json()["script"]["title"] == "Renamed"

        listed = client.get("/api/webauto/scripts", params={"q": "Renamed"})
        assert listed.json()["total"] == 1

        deleted = client.post("/api/webauto/scripts/delete", json={"ids": [script_id]})
        assert deleted.json()["deleted"] == 1
        assert client.get(f"/api/webauto/scripts/{script_id}").status_code == 404

    def test_content_edit_resets_status(self, client, store):
        script_id = _insert_script(store)
        store.record_script_run(script_id, status="passed", duration_s=1.0, log_tail="ok")
        resp = client.patch(f"/api/webauto/scripts/{script_id}", json={"content": "// changed"})
        assert resp.json()["script"]["status"] == "draft"

    def test_status_update_whitelist(self, client, store):
        script_id = _insert_script(store)
        resp = client.patch(f"/api/webauto/scripts/{script_id}", json={"status": "validated"})
        assert resp.status_code == 422  # only draft|archived are user-settable

    def test_export_single(self, client, store):
        script_id = _insert_script(store)
        resp = client.get(f"/api/webauto/scripts/{script_id}/export")
        assert resp.status_code == 200
        assert "attachment" in resp.headers["content-disposition"]
        assert ".spec.ts" in resp.headers["content-disposition"]
        assert "playwright" in resp.text

    def test_export_zip(self, client, store):
        first = _insert_script(store, title="Flow A")
        second = _insert_script(store, title="Flow B", language="python")
        resp = client.post("/api/webauto/scripts/export", json={"ids": [first, second]})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert len(resp.content) > 100

        empty = client.post("/api/webauto/scripts/export", json={"ids": [9999]})
        assert empty.status_code == 404


class TestValidationEndpoint:
    def test_missing_script_404(self, client):
        assert client.post("/api/webauto/scripts/999/validate").status_code == 404

    def test_empty_content_422(self, client, store):
        script_id = _insert_script(store, content="")
        assert client.post(f"/api/webauto/scripts/{script_id}/validate").status_code == 422

    def test_setup_missing_409(self, client, store, monkeypatch):
        from deeptutor.services.webauto import sandbox as sandbox_mod

        real = sandbox_mod.get_sandbox

        def _not_ready(root):
            sb = real(root)
            monkeypatch.setattr(
                type(sb), "status", lambda self: {"typescript_ready": False, "python_ready": False}
            )
            return sb

        monkeypatch.setattr(sandbox_mod, "get_sandbox", _not_ready)
        script_id = _insert_script(store)
        resp = client.post(f"/api/webauto/scripts/{script_id}/validate")
        assert resp.status_code == 409
        assert "not initialised" in resp.json()["detail"]

    def test_validation_is_queued_and_recorded(self, client, store, monkeypatch):
        """R1: validate returns a run id at once; the verdict lands on the
        execution record and on the script (legacy library status)."""
        from deeptutor.services.webauto import executor as executor_mod
        from deeptutor.services.webauto.sandbox import Sandbox

        monkeypatch.setattr(
            Sandbox,
            "status",
            lambda self: {"typescript_ready": True, "python_ready": True, "chromium_installed": True},
        )

        async def _attempt(self, *args, **kwargs):
            return {"status": "passed", "log_tail": "1 passed", "report": {"tests": [], "stats": {}}, "artifacts": []}

        monkeypatch.setattr(executor_mod.ExecutionEngine, "_attempt", _attempt)
        script_id = _insert_script(store)
        resp = client.post(f"/api/webauto/scripts/{script_id}/validate")
        assert resp.status_code == 202
        run_id = resp.json()["run_id"]
        for _ in range(100):
            run = store.get_exec_run(run_id)
            if run and run["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        assert run["status"] == "passed"
        assert run["items"][0]["status"] == "passed"
        assert store.get_script(script_id)["status"] == "validated"
        runs = client.get(f"/api/webauto/scripts/{script_id}/runs").json()["runs"]
        assert len(runs) == 1 and runs[0]["log_tail"] == "1 passed"


class TestExplorationRuns:
    def test_run_crud(self, client, store):
        store.create_run("run-1", target_url="https://x", backend="playwright")
        store.finish_run("run-1", status="explored", exploration={"pages": []})
        listed = client.get("/api/webauto/runs").json()["runs"]
        assert len(listed) == 1
        assert client.get("/api/webauto/runs/run-1").json()["status"] == "explored"
        assert client.delete("/api/webauto/runs/run-1").json()["deleted"] is True
        assert client.get("/api/webauto/runs/run-1").status_code == 404

    def test_shot_served_and_traversal_blocked(self, client, tmp_path):
        shots = tmp_path / "webauto" / "shots" / "run-1"
        shots.mkdir(parents=True)
        (shots / "shot_01.png").write_bytes(b"\x89PNG fake")
        resp = client.get("/api/webauto/runs/run-1/shots/shot_01.png")
        assert resp.status_code == 200

        assert client.get("/api/webauto/runs/run-1/shots/..%2Fsecret.png").status_code in (
            400,
            404,
            422,
        )
        assert client.get("/api/webauto/runs/run-1/shots/missing.png").status_code == 404


class TestBrowserConnectionEndpoints:
    def test_connection_status_shape(self, client, monkeypatch):
        import deeptutor.services.webauto.browser_connection as bc

        async def _status():
            return {
                "enabled": True,
                "state": "not_paired",
                "daemon": {"running": False},
                "devices": [],
                "settings": bc.get_browser_settings(),
                "min_extension_version": "0.4.1",
                "extension_stores": {"chrome": "https://x", "edge": "https://y"},
            }

        monkeypatch.setattr(bc, "get_connection_status", _status)
        resp = client.get("/api/webauto/browser/connection")
        assert resp.status_code == 200
        assert resp.json()["state"] == "not_paired"

    def test_settings_update_rejects_bad_mode(self, client):
        resp = client.put("/api/webauto/browser/settings", json={"mode": "satellite"})
        assert resp.status_code == 422

    def test_pair_error_maps_to_409(self, client, monkeypatch):
        import deeptutor.services.webauto.browser_connection as bc

        async def _pair(origin=""):
            raise bc.BrowserConnectionError("not in server mode", hint="restart")

        monkeypatch.setattr(bc, "create_pairing_link", _pair)
        resp = client.post("/api/webauto/browser/pair", json={})
        assert resp.status_code == 409
        assert "restart" in resp.json()["detail"]

    def test_revoke_ok(self, client, monkeypatch):
        import deeptutor.services.webauto.browser_connection as bc

        async def _revoke(device_id="", *, revoke_all=False):
            return {"revoked": True}

        monkeypatch.setattr(bc, "revoke_devices", _revoke)
        resp = client.post("/api/webauto/browser/revoke", json={"all": True})
        assert resp.status_code == 200
        assert resp.json()["revoked"] is True


class TestEnvironment:
    def test_environment_shape(self, client, monkeypatch):
        import deeptutor.services.webauto.backends as backends

        monkeypatch.setattr(backends, "bsk_available", lambda *a, **k: True)
        monkeypatch.setattr(backends, "playwright_available", lambda: True)
        resp = client.get("/api/webauto/environment")
        assert resp.status_code == 200
        body = resp.json()
        assert body["bsk"]["installed"] is True
        assert body["active_backend"] == "bsk"
        assert "typescript_ready" in body["validation"]

    def test_setup_returns_task(self, client, monkeypatch):
        from deeptutor.services.webauto.runner import ValidationRunner

        async def _fake_setup(self, progress=None):
            return {"steps": [], "ok": True, "environment": {}}

        # Never touch the real toolchain (npm install / Chromium download).
        monkeypatch.setattr(ValidationRunner, "setup_environment", _fake_setup)
        resp = client.post("/api/webauto/environment/setup", json={})
        assert resp.status_code == 202
        assert resp.json()["task_id"].startswith("webauto_setup")


class TestRepairEndpoint:
    def _failed_script(self, store) -> int:
        script_id = _insert_script(store)
        store.record_script_run(
            script_id,
            status="failed",
            duration_s=1.0,
            log_tail="boom",
            report={"tests": [{"title": "t1", "status": "failed", "duration_ms": 5, "error": "x"}], "stats": {"passed": 0, "failed": 1}},
        )
        return script_id

    def test_missing_script_404(self, client):
        assert client.post("/api/webauto/scripts/999/repair").status_code == 404

    def test_no_runs_409(self, client, store):
        script_id = _insert_script(store)
        assert client.post(f"/api/webauto/scripts/{script_id}/repair").status_code == 409

    def test_passed_run_409(self, client, store):
        script_id = _insert_script(store)
        store.record_script_run(script_id, status="passed", duration_s=1.0, log_tail="ok")
        assert client.post(f"/api/webauto/scripts/{script_id}/repair").status_code == 409

    def test_suggestion_returned_not_applied(self, client, store, monkeypatch):
        from deeptutor.agents.webauto.pipeline import WebAutoPipeline

        async def _repair(self, **kwargs):
            return {"content": "// fixed", "notes": "wrong selector", "issues": []}

        monkeypatch.setattr(WebAutoPipeline, "repair_script", _repair)
        # The pipeline constructor reads the LLM config — stub it light.
        monkeypatch.setattr(
            "deeptutor.agents.webauto.pipeline.get_llm_config",
            lambda: type("C", (), {"binding": "openai", "model": "stub", "reasoning_effort": None, "api_key": None, "base_url": None, "api_version": None, "extra_headers": None, "wire_api": None, "api_format": None})(),
        )
        monkeypatch.setattr(
            "deeptutor.runtime.agentic.build_openai_client", lambda config: None
        )
        script_id = self._failed_script(store)
        resp = client.post(f"/api/webauto/scripts/{script_id}/repair")
        assert resp.status_code == 200
        assert resp.json()["suggestion"]["content"] == "// fixed"
        # Not applied until the user confirms.
        assert store.get_script(script_id)["content"] != "// fixed"
