"""Contract tests for the enterprise web-automation API (apps / envs /
credentials / meta / versions / executions / suites / settings / CI) and the
multi-user isolation guarantees (G3)."""

from __future__ import annotations

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import webauto_ops
from deeptutor.services.webauto.store import WebAutoStore


class _Paths:
    def __init__(self, root):
        self.root = root

    def get_user_root(self):
        return self.root


class _User:
    def __init__(self, name="alice", admin=True):
        self.id = name
        self.username = name
        self.is_admin = admin


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Two users with separate roots; ``env.as_user(name)`` switches."""
    roots = {"alice": tmp_path / "alice", "bob": tmp_path / "bob"}
    stores = {k: WebAutoStore(v / "webauto" / "webauto.db") for k, v in roots.items()}
    current = {"name": "alice"}
    monkeypatch.setattr(webauto_ops, "get_webauto_store", lambda: stores[current["name"]])
    monkeypatch.setattr(webauto_ops, "get_path_service", lambda: _Paths(roots[current["name"]]))
    monkeypatch.setattr(webauto_ops, "_user", lambda: _User(current["name"], admin=current["name"] == "alice"))
    monkeypatch.setattr(webauto_ops, "_tokens_file", lambda: tmp_path / "tokens.json")

    from deeptutor.services.webauto import store as store_mod

    monkeypatch.setattr(store_mod, "get_store_for_path", lambda p: next(s for s in stores.values() if s.db_path == p))

    app = FastAPI()
    app.include_router(webauto_ops.router, prefix="/api/webauto")
    app.include_router(webauto_ops.ci_router, prefix="/api/webauto-ci")

    class Env:
        def as_user(self, name):
            current["name"] = name

    e = Env()
    e.stores = stores
    e.roots = roots
    with TestClient(app) as client:
        e.client = client
        yield e
    for s in stores.values():
        s._conn.close()


def _mk_env(c, base="https://shop.example.com/"):
    app = c.post("/api/webauto/apps", json={"name": "商城"}).json()
    env = c.post(
        f"/api/webauto/apps/{app['id']}/envs",
        json={"name": "测试", "base_url": base, "variables": {"tenant": "acme"}, "login": {"mode": "form", "path": "/login", "bogus": 1}},
    ).json()
    return app, env


def test_app_env_credential_api_never_returns_secrets(env):
    c = env.client
    app, created = _mk_env(c)
    assert created["base_url"] == "https://shop.example.com"
    assert created["login"] == {"mode": "form", "path": "/login"}  # unknown keys dropped
    assert c.post(f"/api/webauto/apps/{app['id']}/envs", json={"name": "x", "base_url": "ftp://x"}).status_code == 422

    cred = c.post(f"/api/webauto/envs/{created['id']}/credentials", json={"label": "管理员", "username": "admin", "password": "Secr3t!"}).json()
    assert cred["has_secret"] and not cred["has_state"]
    listing = c.get("/api/webauto/apps").text
    assert "Secr3t!" not in listing and "secret_enc" not in listing
    # stored encrypted
    raw = env.stores["alice"].get_credential_secret(cred["id"])["secret_enc"]
    assert raw and "Secr3t" not in raw

    bad = c.put(f"/api/webauto/credentials/{cred['id']}/storage-state", json={"storage_state": "{nope"})
    assert bad.status_code == 422
    ok = c.put(
        f"/api/webauto/credentials/{cred['id']}/storage-state",
        json={"storage_state": '{"cookies": [{"name": "sid", "value": "x"}], "origins": []}'},
    )
    assert ok.json()["has_state"] is True
    # login-check requires the form login mode
    c.patch(f"/api/webauto/envs/{created['id']}", json={"login": {"mode": "storage_state"}})
    assert c.post(f"/api/webauto/credentials/{cred['id']}/login-check").status_code == 409


def test_script_meta_versions_restore(env):
    c, store = env.client, env.stores["alice"]
    sid = store.insert_script({"title": "t", "target_url": "https://a", "content": "v1"})
    store.update_script(sid, {"content": "v2"})
    app, _ = _mk_env(c)
    r = c.patch(f"/api/webauto/scripts/{sid}/meta", json={"app_id": app["id"], "tags": ["冒烟", "P0"]})
    assert r.json()["tags"] == ["P0", "冒烟"] and r.json()["app_id"] == app["id"]
    c.post("/api/webauto/scripts/bulk-meta", json={"ids": [sid], "add_tags": ["回归"], "remove_tags": ["P0"]})
    assert c.get("/api/webauto/tags").json()["tags"] == ["冒烟", "回归"]
    versions = c.get(f"/api/webauto/scripts/{sid}/versions").json()["versions"]
    assert [v["version"] for v in versions] == [2, 1]
    restored = c.post(f"/api/webauto/scripts/{sid}/versions/1/restore").json()
    assert restored["content"] == "v1" and restored["version"] == 3 and restored["status"] == "draft"
    assert c.get(f"/api/webauto/scripts/{sid}/versions").json()["versions"][0]["source"] == "restore"


def test_create_script_manual(env):
    """Hand-written scripts enter the library as versioned drafts."""
    c = env.client
    app, created_env = _mk_env(c)
    r = c.post(
        "/api/webauto/scripts",
        json={"title": "登录", "language": "python", "content": "print(1)", "app_id": app["id"], "env_id": created_env["id"], "tags": ["冒烟"]},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "draft" and body["version"] == 1 and body["tags"] == ["冒烟"]
    assert body["app_id"] == app["id"] and body["env_id"] == created_env["id"] and body["language"] == "python"
    versions = c.get(f"/api/webauto/scripts/{body['id']}/versions").json()["versions"]
    assert [(v["version"], v["source"]) for v in versions] == [(1, "manual")]
    assert c.post("/api/webauto/scripts", json={"title": "x", "content": "y", "app_id": 999}).status_code == 404
    assert c.post("/api/webauto/scripts", json={"title": "x", "content": "y", "language": "ruby"}).status_code == 422
    assert c.post("/api/webauto/scripts", json={"title": "", "content": "y"}).status_code == 422


def _stub_engine(monkeypatch):
    from deeptutor.services.webauto import executor as ex

    async def _attempt(self, *args, **kwargs):
        return {"status": "failed", "log_tail": "x", "report": {"tests": [{"title": "t", "status": "failed", "error": "e"}]}, "artifacts": []}

    monkeypatch.setattr(ex.ExecutionEngine, "_attempt", _attempt)
    monkeypatch.setattr(ex.Sandbox, "status", lambda self: {"typescript_ready": True, "python_ready": True})


def _wait(c, run_id):
    for _ in range(200):
        run = c.get(f"/api/webauto/exec/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.03)
    raise AssertionError("not finished")


def test_exec_suite_rerun_and_overview(env, monkeypatch):
    _stub_engine(monkeypatch)
    c, store = env.client, env.stores["alice"]
    a = store.insert_script({"title": "a", "target_url": "https://a", "content": "x", "tags": ["smoke"]})
    run_id = c.post("/api/webauto/exec/runs", json={"script_ids": [a]}).json()["run_id"]
    run = _wait(c, run_id)
    assert run["status"] == "failed" and run["triggered_by"] == "alice" and run["trigger"] == "manual"

    suite = c.post(
        "/api/webauto/suites",
        json={"name": "冒烟", "tag_filter": ["smoke"], "schedule_cron": "0 9 * * 1-5", "schedule_enabled": True, "notify": {"when": "weird"}},
    ).json()
    assert suite["resolved_count"] == 1 and suite["next_run_at"] and suite["notify"]["when"] == "failure"
    assert c.post("/api/webauto/suites", json={"name": "bad", "schedule_cron": "nope"}).status_code == 422
    srun = c.post(f"/api/webauto/suites/{suite['id']}/run", json={}).json()["run_id"]
    assert _wait(c, srun)["suite"]["name"] == "冒烟"
    rerun = c.post(f"/api/webauto/exec/runs/{srun}/rerun", json={"failed_only": True}).json()["run_id"]
    assert _wait(c, rerun)["title"].endswith("重跑失败")
    overview = c.get("/api/webauto/exec/overview").json()
    assert overview["total_runs"] == 3 and overview["top_failing"][0]["script_id"] == a
    # Per-script history carries the script's own verdict in multi-script runs.
    history = c.get("/api/webauto/exec/runs", params={"script_id": a}).json()
    assert history["total"] == 3
    assert all(run["script_item"]["status"] == "failed" for run in history["runs"])
    assert "script_item" not in c.get("/api/webauto/exec/runs").json()["runs"][0]
    assert c.post("/api/webauto/exec/runs/delete", json={"ids": [run_id]}).json()["deleted"] == 1


def test_multi_user_isolation_and_ci_token(env, monkeypatch):
    """G3: data written as alice is invisible to bob, and a CI token runs in
    its creator's database even without a request user."""
    _stub_engine(monkeypatch)
    c = env.client
    _mk_env(c)
    sid = env.stores["alice"].insert_script({"title": "a", "target_url": "https://a", "content": "x"})
    suite = c.post("/api/webauto/suites", json={"name": "S", "script_ids": [sid]}).json()
    token = c.post("/api/webauto/ci/tokens", json={"name": "jenkins"}).json()["token"]
    assert token.startswith("dtwa_")

    env.as_user("bob")
    assert c.get("/api/webauto/apps").json()["apps"] == []
    assert c.get("/api/webauto/suites").json()["suites"] == []
    assert c.get("/api/webauto/ci/tokens").json()["tokens"] == []  # not bob's token
    assert c.put("/api/webauto/settings", json={"max_parallel": 3}).status_code == 403  # non-admin

    assert c.post(f"/api/webauto-ci/suites/{suite['id']}/run").status_code == 401
    bad = c.post(f"/api/webauto-ci/suites/{suite['id']}/run", headers={"Authorization": "Bearer dtwa_wrong"})
    assert bad.status_code == 401
    resp = c.post(f"/api/webauto-ci/suites/{suite['id']}/run", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    for _ in range(200):
        status = c.get(f"/api/webauto-ci/runs/{run_id}", headers={"Authorization": f"Bearer {token}"}).json()
        if status["finished"]:
            break
        time.sleep(0.03)
    assert status["finished"] and status["items"][0]["script_id"] == sid
    assert env.stores["alice"].get_exec_run(run_id)["trigger"] == "api"
    assert env.stores["bob"].get_exec_run(run_id) is None
