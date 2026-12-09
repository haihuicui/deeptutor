"""Persistence for the web-automation agent.

Standalone SQLite store (own database file under the user's data root), so
web automation never touches the session store or the test-case store.
Per-user isolation comes from PathService, which already resolves a per-user
root in multi-user deployments.

Tables
------
webauto_runs    — one row per page-exploration run (the explore phase's
                  persisted artefact, referenced by generation as the
                  ``web_exploration`` source)
web_scripts     — the script library (generated or hand-edited Playwright
                  scripts, with traceability ids back into the testcase store)
web_script_runs — validation-run history (one row per headless execution)

v3 adds the enterprise asset tables (apps / environments / credentials /
script versions / executions / suites) — see :mod:`.store_assets`.

Schema versioning uses ``PRAGMA user_version``; :func:`_migrate` upgrades in
place (additive only — old rows keep working).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from deeptutor.services.path_service import get_path_service
from deeptutor.services.apiauto.store import ApiStoreMixin, migrate_v4
from deeptutor.services.webauto.store_assets import AssetStoreMixin, migrate_v3

logger = logging.getLogger(__name__)

_SCHEMA_VERSION = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS webauto_runs (
    id               TEXT PRIMARY KEY,
    target_url       TEXT NOT NULL,
    backend          TEXT NOT NULL DEFAULT 'playwright',
    objective        TEXT NOT NULL DEFAULT '',
    source_kinds     TEXT NOT NULL DEFAULT '[]',
    config_json      TEXT NOT NULL DEFAULT '{}',
    status           TEXT NOT NULL DEFAULT 'running',
    exploration_json TEXT NOT NULL DEFAULT '{}',
    summary_text     TEXT NOT NULL DEFAULT '',
    error            TEXT NOT NULL DEFAULT '',
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS web_scripts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    title          TEXT NOT NULL,
    module         TEXT NOT NULL DEFAULT '',
    target_url     TEXT NOT NULL,
    language       TEXT NOT NULL DEFAULT 'typescript',
    content        TEXT NOT NULL,
    notes          TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'draft',
    run_id         TEXT NOT NULL DEFAULT '',
    point_ids_json TEXT NOT NULL DEFAULT '[]',
    case_ids_json  TEXT NOT NULL DEFAULT '[]',
    source_ref     TEXT NOT NULL DEFAULT '',
    last_run_json  TEXT NOT NULL DEFAULT '{}',
    stale          INTEGER NOT NULL DEFAULT 0,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_scripts_status ON web_scripts(status);
CREATE INDEX IF NOT EXISTS idx_web_scripts_run ON web_scripts(run_id);

CREATE TABLE IF NOT EXISTS web_script_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    script_id  INTEGER NOT NULL,
    status     TEXT NOT NULL,
    duration_s REAL NOT NULL DEFAULT 0,
    log_tail   TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_script_runs_script ON web_script_runs(script_id);
"""


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection) -> None:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version < 1:
        conn.executescript(_SCHEMA)
    if version < 2:
        # v2: structured validation report (per-test verdicts) on run rows.
        if "report_json" not in _table_columns(conn, "web_script_runs"):
            conn.execute(
                "ALTER TABLE web_script_runs ADD COLUMN report_json TEXT NOT NULL DEFAULT '{}'"
            )
    if version < 3:
        # v3: apps / environments / credentials / versions / executions / suites.
        migrate_v3(conn, _table_columns)
    if version < 4:
        # v4: API automation (api_* tables, exec item case_type, mixed suites).
        migrate_v4(conn, _table_columns)
    if version < 5:
        # v5: generation-time self-test verdict (delivered only when passed).
        script_cols = _table_columns(conn, "web_scripts")
        if "self_test_status" not in script_cols:
            conn.execute(
                "ALTER TABLE web_scripts ADD COLUMN self_test_status TEXT NOT NULL DEFAULT ''"
            )
        if "self_tested_at" not in script_cols:
            conn.execute(
                "ALTER TABLE web_scripts ADD COLUMN self_tested_at REAL NOT NULL DEFAULT 0"
            )
        if "self_test_note" not in script_cols:
            conn.execute(
                "ALTER TABLE web_scripts ADD COLUMN self_test_note TEXT NOT NULL DEFAULT ''"
            )
    # Future migrations: ``if version < 6: ...`` (additive only).
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()


class WebAutoStore(AssetStoreMixin, ApiStoreMixin):
    """Thread-safe SQLite store for exploration runs + the script library
    (+ the v3 enterprise assets mixed in from :class:`AssetStoreMixin`)."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        # WAL: the execution engine writes progress while the UI polls.
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        with self._lock:
            _migrate(self._conn)

    # ------------------------------------------------------------------
    # Exploration runs
    # ------------------------------------------------------------------
    def create_run(
        self,
        run_id: str,
        *,
        target_url: str,
        backend: str,
        objective: str = "",
        source_kinds: list[str] | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO webauto_runs ("
                "  id, target_url, backend, objective, source_kinds, config_json,"
                "  status, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                (
                    run_id,
                    target_url,
                    backend,
                    objective,
                    json.dumps(source_kinds or [], ensure_ascii=False),
                    json.dumps(config or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            self._conn.commit()

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        exploration: dict[str, Any] | None = None,
        summary_text: str = "",
        error: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE webauto_runs SET status = ?, exploration_json = ?,"
                " summary_text = ?, error = ?, updated_at = ? WHERE id = ?",
                (
                    status,
                    json.dumps(exploration or {}, ensure_ascii=False),
                    summary_text,
                    error,
                    time.time(),
                    run_id,
                ),
            )
            self._conn.commit()

    def mark_run_consumed(self, run_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE webauto_runs SET status = 'consumed', updated_at = ?"
                " WHERE id = ? AND status = 'explored'",
                (time.time(), run_id),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM webauto_runs WHERE id = ?", (run_id,)
            ).fetchone()
        return self._row_to_run(row) if row else None

    def list_runs(self, *, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM webauto_runs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._row_to_run(row) for row in rows]

    def delete_run(self, run_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM webauto_runs WHERE id = ?", (run_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        def _load(name: str, fallback: Any) -> Any:
            try:
                return json.loads(row[name]) if row[name] else fallback
            except (json.JSONDecodeError, TypeError):
                return fallback

        return {
            "id": row["id"],
            "target_url": row["target_url"],
            "backend": row["backend"],
            "objective": row["objective"],
            "source_kinds": _load("source_kinds", []),
            "config": _load("config_json", {}),
            "status": row["status"],
            "exploration": _load("exploration_json", {}),
            "summary_text": row["summary_text"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # Script library
    # ------------------------------------------------------------------
    def insert_script(self, fields: dict[str, Any]) -> int:
        now = time.time()
        tags = sorted({str(t).strip() for t in fields.get("tags") or [] if str(t).strip()})
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO web_scripts ("
                "  title, module, target_url, language, content, notes, status,"
                "  run_id, point_ids_json, case_ids_json, source_ref, app_id, env_id, tags_json,"
                "  self_test_status, self_tested_at, version, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    str(fields.get("title") or ""),
                    str(fields.get("module") or ""),
                    str(fields.get("target_url") or ""),
                    str(fields.get("language") or "typescript"),
                    str(fields.get("content") or ""),
                    str(fields.get("notes") or ""),
                    str(fields.get("status") or "draft"),
                    str(fields.get("run_id") or ""),
                    json.dumps(fields.get("point_ids") or [], ensure_ascii=False),
                    json.dumps(fields.get("case_ids") or [], ensure_ascii=False),
                    str(fields.get("source_ref") or ""),
                    fields.get("app_id"),
                    fields.get("env_id"),
                    json.dumps(tags, ensure_ascii=False),
                    str(fields.get("self_test_status") or ""),
                    float(fields.get("self_tested_at") or 0.0),
                    now,
                    now,
                ),
            )
            script_id = int(cursor.lastrowid)
            self._conn.execute(
                "INSERT INTO web_script_versions (script_id, version, content, notes, source, author, created_at)"
                " VALUES (?, 1, ?, ?, ?, ?, ?)",
                (
                    script_id,
                    str(fields.get("content") or ""),
                    str(fields.get("notes") or ""),
                    str(fields.get("version_source") or "generated"),
                    str(fields.get("author") or ""),
                    now,
                ),
            )
            self._conn.commit()
        return script_id

    _SCRIPT_SORTS = {
        "updated": "updated_at DESC",
        "created": "created_at DESC",
        "title": "title COLLATE NOCASE ASC",
        "status": "status ASC, updated_at DESC",
    }

    def list_scripts(
        self,
        *,
        status: str = "",
        language: str = "",
        run_id: str = "",
        q: str = "",
        app_id: int | None = None,
        env_id: int | None = None,
        tag: str = "",
        sort: str = "updated",
        include_archived: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        elif not include_archived:
            where.append("status != 'archived'")
        if language:
            where.append("language = ?")
            params.append(language)
        if run_id:
            where.append("run_id = ?")
            params.append(run_id)
        if app_id is not None:
            if app_id == 0:
                where.append("app_id IS NULL")
            else:
                where.append("app_id = ?")
                params.append(app_id)
        if env_id is not None:
            where.append("env_id = ?")
            params.append(env_id)
        if tag:
            where.append("tags_json LIKE ?")
            params.append(f'%{json.dumps(tag, ensure_ascii=False)}%')
        if q:
            where.append("(title LIKE ? OR module LIKE ? OR target_url LIKE ? OR content LIKE ?)")
            like = f"%{q}%"
            params.extend([like, like, like, like])
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        order = self._SCRIPT_SORTS.get(sort, self._SCRIPT_SORTS["updated"])
        with self._lock:
            total = int(
                self._conn.execute(f"SELECT COUNT(*) FROM web_scripts {clause}", params).fetchone()[
                    0
                ]
            )
            rows = self._conn.execute(
                f"SELECT * FROM web_scripts {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [self._row_to_script(row) for row in rows], total

    def get_script(self, script_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM web_scripts WHERE id = ?", (script_id,)
            ).fetchone()
        return self._row_to_script(row) if row else None

    def update_script(
        self,
        script_id: int,
        fields: dict[str, Any],
        *,
        version_source: str = "edit",
        author: str = "",
    ) -> bool:
        """Update metadata; a ``content`` change appends a new version
        (``version_source`` = edit / repair / restore) and resets trust."""
        allowed = {"title", "module", "notes", "status", "stale"}
        sets: list[str] = []
        params: list[Any] = []
        for key in allowed:
            if key in fields and fields[key] is not None:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        # Content edits are deliberate (the user reviewed the change): they
        # reset the trust state — a hand-edited script is a draft again and
        # its last validation verdict no longer applies.
        if fields.get("content") is not None:
            sets.append("content = ?")
            params.append(str(fields["content"]))
            sets.append("status = 'draft'")
            sets.append("last_run_json = '{}'")
            # A hand-edited script is no longer the artifact that self-tested.
            sets.append("self_test_status = ''")
            sets.append("self_test_note = ''")
            sets.append("self_tested_at = 0")
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.append(time.time())
        params.append(script_id)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE web_scripts SET {', '.join(sets)} WHERE id = ?", params
            )
            self._conn.commit()
        if cursor.rowcount > 0 and fields.get("content") is not None:
            self.add_script_version(
                script_id,
                content=str(fields["content"]),
                notes=str(fields.get("version_notes") or ""),
                source=version_source,
                author=author,
            )
        return cursor.rowcount > 0

    def mark_self_test(
        self, script_id: int, *, status: str, note: str = "", at: float | None = None
    ) -> bool:
        """Record the generation-time self-test verdict.

        ``status`` is ``passed`` / ``failed`` / ``skipped``; ``note`` carries
        the reason (failure summary, "no environment", …). Never touches
        archived scripts.
        """
        now = float(at if at is not None else time.time())
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE web_scripts SET self_test_status = ?, self_test_note = ?,"
                " self_tested_at = ?, updated_at = ?"
                " WHERE id = ? AND status != 'archived'",
                (str(status), str(note or "")[:1000], now, now, int(script_id)),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_scripts(self, ids: list[int]) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        int_ids = [int(i) for i in ids]
        with self._lock:
            cursor = self._conn.execute(
                f"DELETE FROM web_scripts WHERE id IN ({placeholders})", int_ids
            )
            self._conn.execute(
                f"DELETE FROM web_script_runs WHERE script_id IN ({placeholders})", int_ids
            )
            self._conn.execute(
                f"DELETE FROM web_script_versions WHERE script_id IN ({placeholders})", int_ids
            )
            self._conn.commit()
        return cursor.rowcount

    def record_script_run(
        self,
        script_id: int,
        *,
        status: str,
        duration_s: float,
        log_tail: str,
        report: dict[str, Any] | None = None,
    ) -> int:
        """Persist one validation run and roll its verdict onto the script."""
        now = time.time()
        script_status = "validated" if status == "passed" else "failed"
        summary = {"status": status, "duration_s": duration_s, "at": now}
        if report:
            summary["stats"] = report.get("stats") or {}
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO web_script_runs (script_id, status, duration_s, log_tail, report_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    script_id,
                    status,
                    duration_s,
                    log_tail,
                    json.dumps(report or {}, ensure_ascii=False),
                    now,
                ),
            )
            self._conn.execute(
                "UPDATE web_scripts SET status = ?, last_run_json = ?, updated_at = ?"
                " WHERE id = ? AND status != 'archived'",
                (script_status, json.dumps(summary, ensure_ascii=False), now, script_id),
            )
            self._conn.commit()
        return int(cursor.lastrowid)

    def list_script_runs(self, script_id: int, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_script_runs WHERE script_id = ?"
                " ORDER BY created_at DESC LIMIT ?",
                (script_id, limit),
            ).fetchall()

        def _report(raw: Any) -> dict[str, Any]:
            try:
                return json.loads(raw) if raw else {}
            except (json.JSONDecodeError, TypeError):
                return {}

        return [
            {
                "id": row["id"],
                "script_id": row["script_id"],
                "status": row["status"],
                "duration_s": row["duration_s"],
                "log_tail": row["log_tail"],
                "report": _report(row["report_json"]) if "report_json" in row.keys() else {},
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    @staticmethod
    def _row_to_script(row: sqlite3.Row) -> dict[str, Any]:
        def _load(name: str, fallback: Any) -> Any:
            try:
                return json.loads(row[name]) if row[name] else fallback
            except (json.JSONDecodeError, TypeError):
                return fallback

        return {
            "id": row["id"],
            "title": row["title"],
            "module": row["module"],
            "target_url": row["target_url"],
            "language": row["language"],
            "content": row["content"],
            "notes": row["notes"],
            "status": row["status"],
            "run_id": row["run_id"],
            "point_ids": _load("point_ids_json", []),
            "case_ids": _load("case_ids_json", []),
            "source_ref": _load("source_ref", [])
            if str(row["source_ref"] or "").startswith("[")
            else row["source_ref"],
            "last_run": _load("last_run_json", {}),
            "self_test_status": row["self_test_status"]
            if "self_test_status" in row.keys()
            else "",
            "self_test_note": row["self_test_note"] if "self_test_note" in row.keys() else "",
            "self_tested_at": row["self_tested_at"] if "self_tested_at" in row.keys() else 0.0,
            "stale": bool(row["stale"]),
            "app_id": row["app_id"] if "app_id" in row.keys() else None,
            "env_id": row["env_id"] if "env_id" in row.keys() else None,
            "tags": _load("tags_json", []) if "tags_json" in row.keys() else [],
            "version": row["version"] if "version" in row.keys() else 1,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


_stores: dict[Path, WebAutoStore] = {}
_store_lock = threading.Lock()
_MAX_CACHED_STORES = 32


def get_webauto_store() -> WebAutoStore:
    """Per-user store, resolved against the *current* PathService.

    Multi-user deployments resolve a different user root per request; each
    root keeps its own cached connection (the previous single-slot cache
    reopened — and leaked — a connection on every user switch).
    """
    return get_store_for_path(get_path_service().get_user_root() / "webauto" / "webauto.db")


def get_store_for_path(db_path: Path) -> WebAutoStore:
    """Cached store for an explicit database path (scheduler / CI tokens —
    contexts without a request user)."""
    db_path = Path(db_path)
    with _store_lock:
        store = _stores.get(db_path)
        if store is None:
            if len(_stores) >= _MAX_CACHED_STORES:
                oldest = next(iter(_stores))
                try:
                    _stores.pop(oldest)._conn.close()
                except Exception:
                    pass
            store = WebAutoStore(db_path)
            _stores[db_path] = store
        return store


def reset_webauto_store() -> None:
    """Drop the cached stores (tests / user switch)."""
    with _store_lock:
        for store in _stores.values():
            try:
                store._conn.close()
            except Exception:
                pass
        _stores.clear()


__all__ = ["WebAutoStore", "get_store_for_path", "get_webauto_store", "reset_webauto_store"]
