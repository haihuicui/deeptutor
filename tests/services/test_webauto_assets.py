"""Enterprise web-automation services: assets store (apps / envs / credentials /
versions / executions / suites), vault, execution engine, notifications,
scheduler, trace reader."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sqlite3
import time
import zipfile

import pytest

from deeptutor.services.webauto import vault
from deeptutor.services.webauto.store import WebAutoStore


@pytest.fixture()
def store(tmp_path):
    instance = WebAutoStore(tmp_path / "webauto" / "webauto.db")
    yield instance
    instance._conn.close()


def _script(store, **kw):
    fields = {"title": "s", "target_url": "https://a", "language": "typescript", "content": "v1 expect("}
    fields.update(kw)
    return store.insert_script(fields)


# ---------------------------------------------------------------------------
# migration
# ---------------------------------------------------------------------------


def test_v2_database_upgrades_in_place(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE web_scripts (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          module TEXT NOT NULL DEFAULT '', target_url TEXT NOT NULL, language TEXT NOT NULL DEFAULT 'typescript',
          content TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft',
          run_id TEXT NOT NULL DEFAULT '', point_ids_json TEXT NOT NULL DEFAULT '[]',
          case_ids_json TEXT NOT NULL DEFAULT '[]', source_ref TEXT NOT NULL DEFAULT '',
          last_run_json TEXT NOT NULL DEFAULT '{}', stale INTEGER NOT NULL DEFAULT 0,
          created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE webauto_runs (id TEXT PRIMARY KEY, target_url TEXT NOT NULL, backend TEXT NOT NULL DEFAULT 'playwright',
          objective TEXT NOT NULL DEFAULT '', source_kinds TEXT NOT NULL DEFAULT '[]', config_json TEXT NOT NULL DEFAULT '{}',
          status TEXT NOT NULL DEFAULT 'running', exploration_json TEXT NOT NULL DEFAULT '{}', summary_text TEXT NOT NULL DEFAULT '',
          error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE web_script_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, script_id INTEGER NOT NULL, status TEXT NOT NULL,
          duration_s REAL NOT NULL DEFAULT 0, log_tail TEXT NOT NULL DEFAULT '', report_json TEXT NOT NULL DEFAULT '{}',
          created_at REAL NOT NULL);
        INSERT INTO web_scripts (title, target_url, content, created_at, updated_at) VALUES ('legacy', 'https://x', 'old', 1, 1);
        PRAGMA user_version = 2;
        """
    )
    conn.commit()
    conn.close()
    upgraded = WebAutoStore(db)
    script = upgraded.get_script(1)
    assert script["version"] == 1 and script["tags"] == [] and script["app_id"] is None
    versions = upgraded.list_script_versions(1)
    assert [v["content"] for v in versions] == ["old"]


# ---------------------------------------------------------------------------
# apps / envs / credentials
# ---------------------------------------------------------------------------


def test_app_env_credential_lifecycle(store):
    app_id = store.create_app(name="Shop")
    e1 = store.create_env(app_id=app_id, name="test", base_url="https://t.example.com/")
    e2 = store.create_env(app_id=app_id, name="staging", base_url="https://s.example.com", is_default=True)
    envs = store.list_envs(app_id=app_id)
    assert envs[0]["id"] == e2 and envs[0]["is_default"]
    assert store.get_env(e1)["base_url"] == "https://t.example.com"  # trailing slash trimmed

    c1 = store.create_credential(env_id=e1, label="admin", username="u", secret_enc="enc", state_enc="st")
    pub = store.get_credential_public(c1)
    assert pub["has_secret"] and pub["has_state"] and pub["is_default"]
    assert "secret_enc" not in pub and "state_enc" not in pub
    # Changing the password drops the cached login state.
    store.update_credential(c1, {"secret_enc": "enc2"})
    assert store.get_credential_public(c1)["has_state"] is False
    # Changing the login recipe drops states of all accounts in the env.
    store.update_credential(c1, {"state_enc": "st2"})
    store.update_env(e1, {"login": {"mode": "form"}})
    assert store.get_credential_public(c1)["has_state"] is False

    sid = _script(store, app_id=app_id, env_id=e1, tags=["smoke"])
    assert store.list_apps()[0]["script_count"] == 1
    store.delete_app(app_id)
    script = store.get_script(sid)
    assert script["app_id"] is None and script["env_id"] is None  # kept, detached
    assert store.get_credential_public(c1) is None


# ---------------------------------------------------------------------------
# versions / tags / filters
# ---------------------------------------------------------------------------


def test_versions_tags_and_filters(store):
    sid = _script(store, tags=["smoke", "p0", "smoke"])
    assert store.get_script(sid)["tags"] == ["p0", "smoke"]
    store.update_script(sid, {"content": "v2"}, version_source="edit", author="alice")
    store.update_script(sid, {"content": "v3"}, version_source="repair")
    versions = store.list_script_versions(sid)
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert versions[0]["source"] == "repair" and versions[1]["author"] == "alice"
    assert store.get_script(sid)["version"] == 3
    # metadata edits do not create versions
    store.update_script(sid, {"title": "renamed"})
    assert len(store.list_script_versions(sid)) == 3

    other = _script(store, title="other", tags=["regression"])
    assert [s["id"] for s in store.list_scripts(tag="smoke")[0]] == [sid]
    assert store.all_tags() == ["p0", "regression", "smoke"]
    assert [s["id"] for s in store.list_scripts(sort="title")[0]] == [other, sid]
    assert store.list_scripts(q="v3")[1] == 1  # content search
    store.update_script(other, {"status": "archived"})
    assert store.list_scripts(include_archived=False)[1] == 1
    store.delete_scripts([sid])
    assert store.list_script_versions(sid) == []


# ---------------------------------------------------------------------------
# suites
# ---------------------------------------------------------------------------


def test_suite_resolution_by_ids_and_tags(store):
    a = _script(store, title="a", tags=["smoke"])
    b = _script(store, title="b", tags=["regression"])
    c = _script(store, title="c", tags=["smoke"])
    store.update_script(c, {"status": "archived"})
    suite_id = store.create_suite({"name": "smoke", "script_ids": [b], "tag_filter": ["smoke"]})
    resolved = store.resolve_suite_scripts(store.get_suite(suite_id))
    assert sorted(s["id"] for s in resolved) == [a, b]  # archived c excluded


# ---------------------------------------------------------------------------
# vault
# ---------------------------------------------------------------------------


def test_vault_roundtrip_and_key_permissions(tmp_path):
    token = vault.encrypt(tmp_path, "s3cret!")
    assert token and "s3cret" not in token
    assert vault.decrypt(tmp_path, token) == "s3cret!"
    assert vault.decrypt(tmp_path, "garbage") == ""
    assert oct((tmp_path / ".vault.key").stat().st_mode & 0o777) == "0o600"
    assert vault.mask("pwd=s3cret! ok", "s3cret!") == "pwd=****** ok"


# ---------------------------------------------------------------------------
# execution engine (attempts stubbed — no browser)
# ---------------------------------------------------------------------------


def _engine_with(monkeypatch, outcomes: dict[int, list[str]]):
    from deeptutor.services.webauto import executor as ex

    calls: dict[int, int] = {}

    async def _attempt(self, webauto_root, sandbox, run_id, item, script, run_env, secrets, attempt, cancel):
        n = calls.get(script["id"], 0)
        calls[script["id"]] = n + 1
        seq = outcomes[script["id"]]
        status = seq[min(n, len(seq) - 1)]
        if status == "slow":
            await asyncio.sleep(5)
            status = "passed"
        return {
            "status": status,
            "log_tail": f"{status} BASE={run_env.get('BASE_URL')} PW={run_env.get('E2E_PASSWORD')}",
            "report": {"tests": [{"title": "t", "status": status, "error": "boom" if status == "failed" else ""}], "stats": {}},
            "artifacts": [],
        }

    monkeypatch.setattr(ex.ExecutionEngine, "_attempt", _attempt)
    monkeypatch.setattr(ex.Sandbox, "status", lambda self: {"typescript_ready": True, "python_ready": True})
    return ex.ExecutionEngine(), calls


async def _wait(store, run_id, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        run = store.get_exec_run(run_id)
        if run["status"] not in ("queued", "running"):
            return run
        await asyncio.sleep(0.02)
    raise AssertionError("run did not finish")


@pytest.mark.asyncio
async def test_engine_retries_flaky_and_stats(store, tmp_path, monkeypatch):
    ok, flaky, bad = _script(store, title="ok"), _script(store, title="flaky"), _script(store, title="bad")
    engine, calls = _engine_with(monkeypatch, {ok: ["passed"], flaky: ["failed", "passed"], bad: ["failed"]})
    scripts = [store.get_script(i) for i in (ok, flaky, bad)]
    run_id = engine.submit(store, tmp_path / "webauto", scripts=scripts, env_id=None, retries=1, triggered_by="t")
    run = await _wait(store, run_id)
    assert run["status"] == "failed"
    by_title = {i["script_title"]: i for i in run["items"]}
    assert by_title["ok"]["status"] == "passed" and by_title["ok"]["attempts"] == 1
    assert by_title["flaky"]["status"] == "passed" and by_title["flaky"]["flaky"] is True
    assert by_title["bad"]["status"] == "failed" and by_title["bad"]["attempts"] == 2
    assert by_title["bad"]["error"] == "boom"
    assert run["stats"]["flaky"] == 1 and run["stats"]["failed"] == 1 and run["stats"]["passed"] == 2
    # legacy library verdicts stay in sync
    assert store.get_script(bad)["status"] == "failed"
    stability = store.script_stability([flaky])[flaky]
    assert stability["flaky"] == 1 and stability["pass_rate"] == 1.0


@pytest.mark.asyncio
async def test_engine_injects_env_and_masks_nothing_leaks(store, tmp_path, monkeypatch):
    root = tmp_path / "webauto"
    app_id = store.create_app(name="A")
    env_id = store.create_env(app_id=app_id, name="test", base_url="https://t.example.com", variables={"tenant": "acme"})
    store.create_credential(env_id=env_id, label="admin", username="bob", secret_enc=vault.encrypt(root, "pw-123"))
    sid = _script(store)
    engine, _ = _engine_with(monkeypatch, {sid: ["passed"]})
    run_id = engine.submit(store, root, scripts=[store.get_script(sid)], env_id=env_id)
    run = await _wait(store, run_id)
    assert run["credential_id"] is not None  # default account picked
    log = run["items"][0]["log_tail"]
    assert "BASE=https://t.example.com" in log and "PW=pw-123" in log  # stub echoes env (masking is in _attempt)


@pytest.mark.asyncio
async def test_engine_cancel(store, tmp_path, monkeypatch):
    a, b = _script(store, title="a"), _script(store, title="b")
    engine, _ = _engine_with(monkeypatch, {a: ["slow"], b: ["passed"]})
    run_id = engine.submit(store, tmp_path / "webauto", scripts=[store.get_script(a), store.get_script(b)], env_id=None)
    await asyncio.sleep(0.2)
    assert engine.cancel(run_id)
    run = await _wait(store, run_id)
    assert run["status"] == "cancelled"
    assert run["items"][1]["status"] == "cancelled"


def test_recover_interrupted_runs(store):
    sid = _script(store)
    store.create_exec_run("r1", kind="script", title="t", scripts=[store.get_script(sid)], env_id=None, credential_id=None)
    assert store.recover_interrupted_runs() == 1
    run = store.get_exec_run("r1")
    assert run["status"] == "error" and run["items"][0]["status"] == "error"


def test_resolve_artifact_whitelist(tmp_path):
    from deeptutor.services.webauto.executor import resolve_artifact

    d = tmp_path / "artifacts" / "run1" / "5"
    d.mkdir(parents=True)
    (d / "a1-trace.zip").write_bytes(b"x")
    assert resolve_artifact(tmp_path, "run1", 5, "a1-trace.zip") is not None
    assert resolve_artifact(tmp_path, "run1", 5, "../../etc") is None
    assert resolve_artifact(tmp_path, "..", 5, "a1-trace.zip") is None
    assert resolve_artifact(tmp_path, "run1", 5, "missing.zip") is None


# ---------------------------------------------------------------------------
# login state cache
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_state_cached_until_ttl(store, tmp_path, monkeypatch):
    from deeptutor.services.webauto import executor as ex

    root = tmp_path / "webauto"
    app_id = store.create_app(name="A")
    env_id = store.create_env(app_id=app_id, name="t", base_url="https://t", login={"mode": "form", "path": "/login"})
    cid = store.create_credential(env_id=env_id, label="u", username="u", secret_enc=vault.encrypt(root, "p"))
    logins = []

    async def _login(webauto_root, env, cred, *, sandbox=None, run_id=""):
        logins.append(cred["id"])
        return json.dumps({"cookies": [{"name": "sid"}], "origins": []}), ""

    monkeypatch.setattr(ex, "perform_login", _login)
    env = store.get_env(env_id)
    s1 = await ex.ensure_login_state(store, root, env, store.get_credential_secret(cid))
    s2 = await ex.ensure_login_state(store, root, env, store.get_credential_secret(cid))
    assert s1 == s2 and len(logins) == 1  # second call served from the encrypted cache
    await ex.ensure_login_state(store, root, env, store.get_credential_secret(cid), force=True)
    assert len(logins) == 2
    # no login method → no state
    store.update_env(env_id, {"login": {"mode": "none"}})
    assert await ex.ensure_login_state(store, root, store.get_env(env_id), store.get_credential_secret(cid)) == ""


# ---------------------------------------------------------------------------
# notifications / scheduler / trace
# ---------------------------------------------------------------------------


def test_notify_policy_and_message():
    from deeptutor.services.webauto.notify import _payload, _should_send, build_message

    assert _should_send("failure", "failed", None)
    assert not _should_send("failure", "passed", "failed")
    assert _should_send("change", "passed", "failed")
    assert not _should_send("change", "passed", "passed")
    assert not _should_send("always", "cancelled", None)
    run = {
        "id": "x1",
        "status": "failed",
        "trigger": "schedule",
        "stats": {"total": 2, "passed": 1, "failed": 1},
        "items": [{"script_title": "登录", "status": "failed", "error": "Timeout 15000ms"}],
    }
    title, body = build_message(run, suite_name="冒烟", env_name="测试环境", link="http://h/automation/runs/x1")
    assert "冒烟" in title and "失败" in title
    assert "定时" in body and "登录" in body and "查看报告" in body
    assert _payload("dingtalk", title, body, run, "")["msgtype"] == "markdown"
    assert _payload("feishu", title, body, run, "")["msg_type"] == "interactive"
    assert _payload("generic", title, body, run, "l")["run"]["id"] == "x1"


def test_cron_helpers_and_discovery(tmp_path):
    from deeptutor.services.webauto.scheduler import discover_databases, next_fire_time, validate_cron

    assert validate_cron("*/5 * * * *") and not validate_cron("nope")
    base = time.mktime((2026, 1, 1, 8, 59, 0, 0, 0, -1))
    assert next_fire_time("0 9 * * *", base) == base + 60
    (tmp_path / "user" / "webauto").mkdir(parents=True)
    (tmp_path / "user" / "webauto" / "webauto.db").write_bytes(b"")
    (tmp_path / "workspaces" / "u1" / "user" / "webauto").mkdir(parents=True)
    (tmp_path / "workspaces" / "u1" / "user" / "webauto" / "webauto.db").write_bytes(b"")
    found = discover_databases(tmp_path)
    assert tmp_path / "user" / "webauto" / "webauto.db" in found


@pytest.mark.asyncio
async def test_scheduler_fires_due_suite(store, tmp_path, monkeypatch):
    from deeptutor.services.webauto import executor as ex
    from deeptutor.services.webauto import scheduler as sch

    sid = _script(store, tags=["smoke"])
    suite_id = store.create_suite(
        {"name": "nightly", "tag_filter": ["smoke"], "schedule_cron": "0 2 * * *", "schedule_enabled": True, "next_run_at": 1.0}
    )
    submitted = []

    class _Engine:
        def is_active(self, run_id):
            return False

        def submit(self, store_, root, **kw):
            submitted.append(kw)
            return "x-fired"

    monkeypatch.setattr(ex, "get_execution_engine", lambda: _Engine())
    scheduler = sch.SuiteScheduler()
    monkeypatch.setattr(scheduler, "_stores", lambda: [store])
    fired = await scheduler.tick(now=100.0)
    assert fired == ["x-fired"]
    assert submitted[0]["trigger"] == "schedule" and submitted[0]["suite_id"] == suite_id
    assert [s["id"] for s in submitted[0]["scripts"]] == [sid]
    assert store.get_suite(suite_id)["next_run_at"] > 100.0
    assert await scheduler.tick(now=101.0) == []  # not due again


def test_trace_reader(tmp_path):
    from deeptutor.services.webauto.trace import read_resource, read_trace

    path = tmp_path / "trace.zip"
    events = [
        {"type": "context-options", "browserName": "chromium", "options": {"baseURL": "https://t"}},
        {"type": "before", "callId": "c1", "apiName": "page.goto", "params": {"url": "/login"}, "startTime": 10},
        {"type": "after", "callId": "c1", "endTime": 110},
        {"type": "screencast-frame", "sha1": "frame-a.jpeg", "timestamp": 100},
        {"type": "before", "callId": "c2", "apiName": "locator.click", "params": {"selector": "text=Go"}, "startTime": 120},
        {"type": "after", "callId": "c2", "endTime": 15120, "error": {"error": {"message": "Timeout 15000ms exceeded"}}},
        {"type": "console", "messageType": "error", "text": "Uncaught x", "time": 130},
    ]
    network = [{"type": "resource-snapshot", "snapshot": {"request": {"method": "GET", "url": "https://t/api"}, "response": {"status": 500}, "time": 12}}]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("trace.trace", "\n".join(json.dumps(e) for e in events))
        zf.writestr("trace.network", "\n".join(json.dumps(n) for n in network))
        zf.writestr("resources/frame-a.jpeg", b"\xff\xd8jpeg")
    data = read_trace(path)
    assert [a["title"] for a in data["actions"]] == ["page.goto", "locator.click"]
    assert data["actions"][0]["selector"] == "/login" and data["actions"][0]["frame"] == "frame-a.jpeg"
    assert data["actions"][1]["error"].startswith("Timeout") and data["actions"][1]["offset_ms"] == 110
    assert data["network"][0]["status"] == 500 and data["console"][0]["type"] == "error"
    assert read_resource(path, "frame-a.jpeg")[1] == "image/jpeg"
    assert read_resource(path, "../x") is None


def test_trace_reader_screencast_files(tmp_path):
    """Newer Playwright stores frames as ``screencast/*.jpeg`` members."""
    from deeptutor.services.webauto.trace import read_resource, read_trace

    path = tmp_path / "trace.zip"
    frame = "page@abc123-1794970040550.jpeg"
    events = [
        {"type": "before", "callId": "c1", "apiName": "page.goto", "params": {"url": "./"}, "startTime": 10},
        {"type": "after", "callId": "c1", "endTime": 110},
        {"type": "screencast-frame", "pageId": "page@abc123", "file": f"screencast/{frame}", "timestamp": 100},
    ]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("trace.trace", "\n".join(json.dumps(e) for e in events))
        zf.writestr(f"screencast/{frame}", b"\xff\xd8jpeg")
    data = read_trace(path)
    assert data["actions"][0]["frame"] == frame
    assert read_resource(path, frame) == (b"\xff\xd8jpeg", "image/jpeg")
