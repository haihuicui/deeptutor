"""Unit tests for the web-automation store (runs, scripts, validation history,
state transitions, migration)."""

from __future__ import annotations

import sqlite3

import pytest

from deeptutor.services.webauto.store import WebAutoStore


@pytest.fixture()
def store(tmp_path):
    instance = WebAutoStore(tmp_path / "webauto.db")
    yield instance
    instance._conn.close()


class TestExplorationRuns:
    def test_run_lifecycle(self, store):
        store.create_run(
            "r1",
            target_url="https://app.example.com",
            backend="playwright",
            objective="smoke",
            source_kinds=["natural_language"],
            config={"language": "zh"},
        )
        run = store.get_run("r1")
        assert run is not None
        assert run["status"] == "running"
        assert run["source_kinds"] == ["natural_language"]

        store.finish_run(
            "r1",
            status="explored",
            exploration={
                "target_url": "https://app.example.com",
                "pages": [{"url": "https://app.example.com"}],
            },
            summary_text="done",
        )
        run = store.get_run("r1")
        assert run["status"] == "explored"
        assert run["exploration"]["pages"][0]["url"] == "https://app.example.com"
        assert run["summary_text"] == "done"

    def test_mark_consumed_only_from_explored(self, store):
        store.create_run("r1", target_url="https://x", backend="bsk")
        store.mark_run_consumed("r1")
        assert store.get_run("r1")["status"] == "running"  # not explored → no-op
        store.finish_run("r1", status="explored", exploration={})
        store.mark_run_consumed("r1")
        assert store.get_run("r1")["status"] == "consumed"

    def test_failed_run_keeps_error(self, store):
        store.create_run("r1", target_url="https://x", backend="bsk")
        store.finish_run("r1", status="failed", error="bsk not found")
        assert store.get_run("r1")["error"] == "bsk not found"

    def test_list_and_delete(self, store):
        for index in range(3):
            store.create_run(f"r{index}", target_url="https://x", backend="playwright")
        assert len(store.list_runs(limit=10)) == 3
        assert len(store.list_runs(limit=2)) == 2
        assert store.delete_run("r0") is True
        assert store.delete_run("r0") is False
        assert store.get_run("r0") is None


class TestScripts:
    def _insert(self, store, **overrides):
        fields = {
            "title": "Login happy path",
            "target_url": "https://app.example.com",
            "language": "typescript",
            "content": "import { test, expect } from '@playwright/test';",
            "point_ids": [7, 8],
        }
        fields.update(overrides)
        return store.insert_script(fields)

    def test_insert_and_get(self, store):
        script_id = self._insert(store)
        script = store.get_script(script_id)
        assert script["status"] == "draft"
        assert script["point_ids"] == [7, 8]
        assert script["language"] == "typescript"

    def test_content_edit_resets_trust(self, store):
        script_id = self._insert(store)
        store.record_script_run(script_id, status="passed", duration_s=1.0, log_tail="ok")
        assert store.get_script(script_id)["status"] == "validated"
        store.update_script(script_id, {"content": "// edited"})
        script = store.get_script(script_id)
        assert script["status"] == "draft"
        assert script["last_run"] == {}

    def test_record_run_flips_status(self, store):
        script_id = self._insert(store)
        store.record_script_run(script_id, status="failed", duration_s=2.5, log_tail="boom")
        script = store.get_script(script_id)
        assert script["status"] == "failed"
        assert script["last_run"]["status"] == "failed"
        runs = store.list_script_runs(script_id)
        assert len(runs) == 1 and runs[0]["log_tail"] == "boom"

    def test_archived_script_keeps_status_on_run(self, store):
        script_id = self._insert(store)
        store.update_script(script_id, {"status": "archived"})
        store.record_script_run(script_id, status="passed", duration_s=1.0, log_tail="ok")
        assert store.get_script(script_id)["status"] == "archived"

    def test_list_filters(self, store):
        self._insert(store, title="alpha flow", language="typescript")
        second = self._insert(store, title="beta flow", language="python")
        store.record_script_run(second, status="passed", duration_s=1.0, log_tail="ok")
        rows, total = store.list_scripts(language="python")
        assert total == 1 and rows[0]["title"] == "beta flow"
        rows, total = store.list_scripts(status="validated")
        assert total == 1
        rows, total = store.list_scripts(q="alpha")
        assert total == 1

    def test_delete_cascades_runs(self, store):
        script_id = self._insert(store)
        store.record_script_run(script_id, status="passed", duration_s=1.0, log_tail="ok")
        assert store.delete_scripts([script_id]) == 1
        assert store.get_script(script_id) is None
        assert store.list_script_runs(script_id) == []


class TestMigration:
    def test_fresh_database_gets_schema_version(self, tmp_path):
        db = tmp_path / "fresh.db"
        store = WebAutoStore(db)
        version = store._conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == 4
        tables = {
            row[0]
            for row in store._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"webauto_runs", "web_scripts", "web_script_runs"} <= tables
        store._conn.close()

    def test_reopen_is_idempotent(self, tmp_path):
        db = tmp_path / "reopen.db"
        WebAutoStore(db)._conn.close()
        store = WebAutoStore(db)  # migration runs again — must not fail
        assert store._conn.execute("PRAGMA user_version").fetchone()[0] == 4
        store._conn.close()


class TestReportMigration:
    def test_v2_adds_report_column_and_roundtrips(self, tmp_path):
        db = tmp_path / "v2.db"
        store = WebAutoStore(db)
        version = store._conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == 4
        script_id = store.insert_script(
            {"title": "t", "target_url": "https://x", "language": "typescript", "content": "x"}
        )
        report = {
            "tests": [{"title": "t1", "status": "passed", "duration_ms": 5, "error": ""}],
            "stats": {"passed": 1, "failed": 0},
        }
        store.record_script_run(
            script_id, status="passed", duration_s=1.0, log_tail="ok", report=report
        )
        runs = store.list_script_runs(script_id)
        assert runs[0]["report"]["tests"][0]["title"] == "t1"
        # The script's last_run summary carries the stats for list display.
        assert store.get_script(script_id)["last_run"]["stats"] == {"passed": 1, "failed": 0}
        store._conn.close()

    def test_v1_database_upgrades(self, tmp_path):
        """A v1 database (no report_json) migrates in place, data intact."""
        import sqlite3 as _sqlite3

        db = tmp_path / "v1.db"
        conn = _sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE webauto_runs (id TEXT PRIMARY KEY, target_url TEXT NOT NULL, backend TEXT NOT NULL DEFAULT 'playwright', objective TEXT NOT NULL DEFAULT '', source_kinds TEXT NOT NULL DEFAULT '[]', config_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'running', exploration_json TEXT NOT NULL DEFAULT '{}', summary_text TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE web_scripts (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, module TEXT NOT NULL DEFAULT '', target_url TEXT NOT NULL, language TEXT NOT NULL DEFAULT 'typescript', content TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft', run_id TEXT NOT NULL DEFAULT '', point_ids_json TEXT NOT NULL DEFAULT '[]', case_ids_json TEXT NOT NULL DEFAULT '[]', source_ref TEXT NOT NULL DEFAULT '', last_run_json TEXT NOT NULL DEFAULT '{}', stale INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE web_script_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, script_id INTEGER NOT NULL, status TEXT NOT NULL, duration_s REAL NOT NULL DEFAULT 0, log_tail TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
            PRAGMA user_version = 1;
            """
        )
        conn.execute(
            "INSERT INTO web_script_runs (script_id, status, duration_s, log_tail, created_at) VALUES (1, 'passed', 1.0, 'legacy', 1.0)"
        )
        conn.commit()
        conn.close()

        store = WebAutoStore(db)
        assert store._conn.execute("PRAGMA user_version").fetchone()[0] == 4
        runs = store.list_script_runs(1)
        assert runs[0]["log_tail"] == "legacy"
        assert runs[0]["report"] == {}  # legacy row reads back with empty report
        store._conn.close()
