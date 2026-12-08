"""Enterprise asset tables for web automation (schema v3).

Mixed into :class:`~deeptutor.services.webauto.store.WebAutoStore` so every
table lives in the same per-user ``webauto.db`` and shares its connection +
lock. Split out only to keep each file readable.

Tables
------
web_apps            — applications under test (the top-level grouping)
web_envs            — environments of an app: base URL, variables, login recipe
web_credentials     — test accounts per environment (secrets Fernet-encrypted)
web_script_versions — immutable content history of every script
web_exec_runs       — one execution (single script / batch / suite), queued →
                      running → passed / failed / error / cancelled
web_exec_items      — per-script verdicts of an execution, with artefacts
web_suites          — named script sets with default env, retries, schedule,
                      notification policy

Design notes
------------
* Secrets never leave this module in clear text through ``*_public`` helpers;
  the executor asks for them explicitly via :meth:`get_credential_secret`.
* Everything is additive: legacy rows (scripts without an app/env) keep working
  and are surfaced under "unassigned" in the UI.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS web_apps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS web_envs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id         INTEGER NOT NULL,
    name           TEXT NOT NULL,
    base_url       TEXT NOT NULL,
    variables_json TEXT NOT NULL DEFAULT '{}',
    login_json     TEXT NOT NULL DEFAULT '{}',
    is_default     INTEGER NOT NULL DEFAULT 0,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_envs_app ON web_envs(app_id);

CREATE TABLE IF NOT EXISTS web_credentials (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    env_id      INTEGER NOT NULL,
    label       TEXT NOT NULL,
    username    TEXT NOT NULL DEFAULT '',
    secret_enc  TEXT NOT NULL DEFAULT '',
    state_enc   TEXT NOT NULL DEFAULT '',
    state_at    REAL NOT NULL DEFAULT 0,
    is_default  INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_credentials_env ON web_credentials(env_id);

CREATE TABLE IF NOT EXISTS web_script_versions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    script_id  INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    content    TEXT NOT NULL,
    notes      TEXT NOT NULL DEFAULT '',
    source     TEXT NOT NULL DEFAULT 'edit',
    author     TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_script_versions_script ON web_script_versions(script_id);

CREATE TABLE IF NOT EXISTS web_exec_runs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'script',
    title         TEXT NOT NULL DEFAULT '',
    suite_id      INTEGER,
    env_id        INTEGER,
    credential_id INTEGER,
    trigger       TEXT NOT NULL DEFAULT 'manual',
    triggered_by  TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'queued',
    retries       INTEGER NOT NULL DEFAULT 0,
    stats_json    TEXT NOT NULL DEFAULT '{}',
    error         TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    started_at    REAL,
    finished_at   REAL
);
CREATE INDEX IF NOT EXISTS idx_web_exec_runs_created ON web_exec_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_web_exec_runs_suite ON web_exec_runs(suite_id);

CREATE TABLE IF NOT EXISTS web_exec_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         TEXT NOT NULL,
    script_id      INTEGER NOT NULL,
    script_title   TEXT NOT NULL DEFAULT '',
    script_version INTEGER NOT NULL DEFAULT 0,
    language       TEXT NOT NULL DEFAULT 'typescript',
    status         TEXT NOT NULL DEFAULT 'queued',
    attempts       INTEGER NOT NULL DEFAULT 0,
    flaky          INTEGER NOT NULL DEFAULT 0,
    duration_s     REAL NOT NULL DEFAULT 0,
    error          TEXT NOT NULL DEFAULT '',
    log_tail       TEXT NOT NULL DEFAULT '',
    report_json    TEXT NOT NULL DEFAULT '{}',
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    started_at     REAL,
    finished_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_web_exec_items_run ON web_exec_items(run_id);
CREATE INDEX IF NOT EXISTS idx_web_exec_items_script ON web_exec_items(script_id);

CREATE TABLE IF NOT EXISTS web_suites (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    app_id           INTEGER,
    env_id           INTEGER,
    credential_id    INTEGER,
    script_ids_json  TEXT NOT NULL DEFAULT '[]',
    tag_filter_json  TEXT NOT NULL DEFAULT '[]',
    retries          INTEGER NOT NULL DEFAULT 0,
    schedule_cron    TEXT NOT NULL DEFAULT '',
    schedule_enabled INTEGER NOT NULL DEFAULT 0,
    notify_json      TEXT NOT NULL DEFAULT '{}',
    owner_json       TEXT NOT NULL DEFAULT '{}',
    last_run_id      TEXT NOT NULL DEFAULT '',
    next_run_at      REAL,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);
"""

# Columns added to the legacy web_scripts table by v3.
SCRIPT_COLUMNS_V3 = {
    "app_id": "INTEGER",
    "env_id": "INTEGER",
    "tags_json": "TEXT NOT NULL DEFAULT '[]'",
    "version": "INTEGER NOT NULL DEFAULT 1",
}

RUN_TERMINAL = ("passed", "failed", "error", "cancelled")


def _loads(raw: Any, fallback: Any) -> Any:
    try:
        return json.loads(raw) if raw else fallback
    except (json.JSONDecodeError, TypeError):
        return fallback


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def migrate_v3(conn: sqlite3.Connection, table_columns: Any) -> None:
    """Create the v3 tables and extend ``web_scripts`` (idempotent)."""
    conn.executescript(SCHEMA_V3)
    existing = table_columns(conn, "web_scripts")
    for column, ddl in SCRIPT_COLUMNS_V3.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE web_scripts ADD COLUMN {column} {ddl}")
    # Seed version 1 for every legacy script so history starts complete.
    conn.execute(
        "INSERT INTO web_script_versions (script_id, version, content, notes, source, created_at)"
        " SELECT s.id, 1, s.content, s.notes, 'generated', s.created_at FROM web_scripts s"
        " WHERE NOT EXISTS (SELECT 1 FROM web_script_versions v WHERE v.script_id = s.id)"
    )


class AssetStoreMixin:
    """Apps / environments / credentials / versions / executions / suites.

    Expects ``self._conn`` (sqlite3.Connection, row_factory=Row) and
    ``self._lock`` (RLock) from the host class.
    """

    _conn: sqlite3.Connection
    _lock: Any

    # ------------------------------------------------------------------
    # Apps
    # ------------------------------------------------------------------
    def create_app(self, *, name: str, description: str = "") -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO web_apps (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (name.strip(), description.strip(), now, now),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def update_app(self, app_id: int, *, name: str | None = None, description: str | None = None) -> bool:
        sets, params = [], []
        if name is not None:
            sets.append("name = ?")
            params.append(name.strip())
        if description is not None:
            sets.append("description = ?")
            params.append(description.strip())
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.extend([time.time(), app_id])
        with self._lock:
            cur = self._conn.execute(f"UPDATE web_apps SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
        return cur.rowcount > 0

    def delete_app(self, app_id: int) -> bool:
        """Delete an app with its environments + credentials. Scripts and
        suites are kept but detached (app_id/env_id → NULL)."""
        with self._lock:
            env_ids = [r[0] for r in self._conn.execute("SELECT id FROM web_envs WHERE app_id = ?", (app_id,))]
            if env_ids:
                ph = ",".join("?" for _ in env_ids)
                self._conn.execute(f"DELETE FROM web_credentials WHERE env_id IN ({ph})", env_ids)
                self._conn.execute(f"UPDATE web_scripts SET env_id = NULL WHERE env_id IN ({ph})", env_ids)
                self._conn.execute(f"UPDATE web_suites SET env_id = NULL, credential_id = NULL WHERE env_id IN ({ph})", env_ids)
            self._conn.execute("DELETE FROM web_envs WHERE app_id = ?", (app_id,))
            self._conn.execute("UPDATE web_scripts SET app_id = NULL WHERE app_id = ?", (app_id,))
            self._conn.execute("UPDATE web_suites SET app_id = NULL WHERE app_id = ?", (app_id,))
            cur = self._conn.execute("DELETE FROM web_apps WHERE id = ?", (app_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def list_apps(self) -> list[dict[str, Any]]:
        """Apps with their environments (credentials masked) and script counts."""
        with self._lock:
            apps = self._conn.execute("SELECT * FROM web_apps ORDER BY name COLLATE NOCASE").fetchall()
            counts = {
                r[0]: r[1]
                for r in self._conn.execute(
                    "SELECT app_id, COUNT(*) FROM web_scripts WHERE app_id IS NOT NULL GROUP BY app_id"
                )
            }
        out = []
        for row in apps:
            out.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "description": row["description"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "script_count": int(counts.get(row["id"], 0)),
                    "envs": self.list_envs(app_id=row["id"]),
                }
            )
        return out

    def get_app(self, app_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_apps WHERE id = ?", (app_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "envs": self.list_envs(app_id=app_id),
        }

    # ------------------------------------------------------------------
    # Environments
    # ------------------------------------------------------------------
    def create_env(
        self,
        *,
        app_id: int,
        name: str,
        base_url: str,
        variables: dict[str, str] | None = None,
        login: dict[str, Any] | None = None,
        is_default: bool = False,
    ) -> int:
        now = time.time()
        with self._lock:
            has_default = self._conn.execute(
                "SELECT 1 FROM web_envs WHERE app_id = ? AND is_default = 1", (app_id,)
            ).fetchone()
            make_default = bool(is_default or not has_default)
            if make_default:
                self._conn.execute("UPDATE web_envs SET is_default = 0 WHERE app_id = ?", (app_id,))
            cur = self._conn.execute(
                "INSERT INTO web_envs (app_id, name, base_url, variables_json, login_json, is_default,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    app_id,
                    name.strip(),
                    base_url.strip().rstrip("/"),
                    _dumps(variables or {}),
                    _dumps(login or {}),
                    1 if make_default else 0,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def update_env(self, env_id: int, fields: dict[str, Any]) -> bool:
        sets, params = [], []
        if fields.get("name") is not None:
            sets.append("name = ?")
            params.append(str(fields["name"]).strip())
        if fields.get("base_url") is not None:
            sets.append("base_url = ?")
            params.append(str(fields["base_url"]).strip().rstrip("/"))
        if fields.get("variables") is not None:
            sets.append("variables_json = ?")
            params.append(_dumps(fields["variables"]))
        if fields.get("login") is not None:
            sets.append("login_json = ?")
            params.append(_dumps(fields["login"]))
        with self._lock:
            if fields.get("is_default"):
                row = self._conn.execute("SELECT app_id FROM web_envs WHERE id = ?", (env_id,)).fetchone()
                if row:
                    self._conn.execute("UPDATE web_envs SET is_default = 0 WHERE app_id = ?", (row[0],))
                    sets.append("is_default = 1")
            if not sets:
                return False
            sets.append("updated_at = ?")
            params.extend([time.time(), env_id])
            cur = self._conn.execute(f"UPDATE web_envs SET {', '.join(sets)} WHERE id = ?", params)
            # A changed login recipe invalidates cached login states.
            if fields.get("login") is not None or fields.get("base_url") is not None:
                self._conn.execute(
                    "UPDATE web_credentials SET state_enc = '', state_at = 0 WHERE env_id = ?", (env_id,)
                )
            self._conn.commit()
        return cur.rowcount > 0

    def delete_env(self, env_id: int) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM web_credentials WHERE env_id = ?", (env_id,))
            self._conn.execute("UPDATE web_scripts SET env_id = NULL WHERE env_id = ?", (env_id,))
            self._conn.execute(
                "UPDATE web_suites SET env_id = NULL, credential_id = NULL WHERE env_id = ?", (env_id,)
            )
            cur = self._conn.execute("DELETE FROM web_envs WHERE id = ?", (env_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def list_envs(self, *, app_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if app_id is None:
                rows = self._conn.execute("SELECT * FROM web_envs ORDER BY app_id, id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM web_envs WHERE app_id = ? ORDER BY is_default DESC, id", (app_id,)
                ).fetchall()
        return [self._row_to_env(r) for r in rows]

    def get_env(self, env_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_envs WHERE id = ?", (env_id,)).fetchone()
        return self._row_to_env(row) if row else None

    def _row_to_env(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "app_id": row["app_id"],
            "name": row["name"],
            "base_url": row["base_url"],
            "variables": _loads(row["variables_json"], {}),
            "login": _loads(row["login_json"], {}),
            "is_default": bool(row["is_default"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "credentials": self.list_credentials(env_id=row["id"]),
        }

    # ------------------------------------------------------------------
    # Credentials (secrets are opaque ciphertext here)
    # ------------------------------------------------------------------
    def create_credential(
        self,
        *,
        env_id: int,
        label: str,
        username: str = "",
        secret_enc: str = "",
        state_enc: str = "",
        is_default: bool = False,
    ) -> int:
        now = time.time()
        with self._lock:
            has_default = self._conn.execute(
                "SELECT 1 FROM web_credentials WHERE env_id = ? AND is_default = 1", (env_id,)
            ).fetchone()
            make_default = bool(is_default or not has_default)
            if make_default:
                self._conn.execute("UPDATE web_credentials SET is_default = 0 WHERE env_id = ?", (env_id,))
            cur = self._conn.execute(
                "INSERT INTO web_credentials (env_id, label, username, secret_enc, state_enc, state_at,"
                " is_default, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    env_id,
                    label.strip(),
                    username.strip(),
                    secret_enc,
                    state_enc,
                    now if state_enc else 0,
                    1 if make_default else 0,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def update_credential(self, cred_id: int, fields: dict[str, Any]) -> bool:
        sets, params = [], []
        for key in ("label", "username"):
            if fields.get(key) is not None:
                sets.append(f"{key} = ?")
                params.append(str(fields[key]).strip())
        if fields.get("secret_enc") is not None:
            sets.append("secret_enc = ?")
            params.append(fields["secret_enc"])
            # New password → old login state is no longer trustworthy.
            sets.append("state_enc = ''")
            sets.append("state_at = 0")
        if fields.get("state_enc") is not None:
            sets.append("state_enc = ?")
            params.append(fields["state_enc"])
            sets.append("state_at = ?")
            params.append(time.time() if fields["state_enc"] else 0)
        with self._lock:
            if fields.get("is_default"):
                row = self._conn.execute("SELECT env_id FROM web_credentials WHERE id = ?", (cred_id,)).fetchone()
                if row:
                    self._conn.execute("UPDATE web_credentials SET is_default = 0 WHERE env_id = ?", (row[0],))
                    sets.append("is_default = 1")
            if not sets:
                return False
            sets.append("updated_at = ?")
            params.extend([time.time(), cred_id])
            cur = self._conn.execute(f"UPDATE web_credentials SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
        return cur.rowcount > 0

    def delete_credential(self, cred_id: int) -> bool:
        with self._lock:
            self._conn.execute("UPDATE web_suites SET credential_id = NULL WHERE credential_id = ?", (cred_id,))
            cur = self._conn.execute("DELETE FROM web_credentials WHERE id = ?", (cred_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def list_credentials(self, *, env_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_credentials WHERE env_id = ? ORDER BY is_default DESC, id", (env_id,)
            ).fetchall()
        return [self._row_to_credential_public(r) for r in rows]

    def get_credential_public(self, cred_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_credentials WHERE id = ?", (cred_id,)).fetchone()
        return self._row_to_credential_public(row) if row else None

    def get_credential_secret(self, cred_id: int) -> dict[str, Any] | None:
        """Ciphertext row for the executor — never return this from an API."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_credentials WHERE id = ?", (cred_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "env_id": row["env_id"],
            "label": row["label"],
            "username": row["username"],
            "secret_enc": row["secret_enc"],
            "state_enc": row["state_enc"],
            "state_at": row["state_at"],
        }

    def default_credential_id(self, env_id: int) -> int | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM web_credentials WHERE env_id = ? ORDER BY is_default DESC, id LIMIT 1",
                (env_id,),
            ).fetchone()
        return int(row[0]) if row else None

    @staticmethod
    def _row_to_credential_public(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "env_id": row["env_id"],
            "label": row["label"],
            "username": row["username"],
            "has_secret": bool(row["secret_enc"]),
            "has_state": bool(row["state_enc"]),
            "state_at": row["state_at"] or None,
            "is_default": bool(row["is_default"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # Script versions
    # ------------------------------------------------------------------
    def add_script_version(
        self, script_id: int, *, content: str, notes: str = "", source: str = "edit", author: str = ""
    ) -> int:
        """Append a version and make it the script's current content."""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM web_script_versions WHERE script_id = ?", (script_id,)
            ).fetchone()
            version = int(row[0]) + 1
            self._conn.execute(
                "INSERT INTO web_script_versions (script_id, version, content, notes, source, author, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (script_id, version, content, notes, source, author, now),
            )
            self._conn.execute("UPDATE web_scripts SET version = ? WHERE id = ?", (version, script_id))
            self._conn.commit()
        return version

    def list_script_versions(self, script_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_script_versions WHERE script_id = ? ORDER BY version DESC", (script_id,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "script_id": r["script_id"],
                "version": r["version"],
                "content": r["content"],
                "notes": r["notes"],
                "source": r["source"],
                "author": r["author"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def get_script_version(self, script_id: int, version: int) -> dict[str, Any] | None:
        for item in self.list_script_versions(script_id):
            if item["version"] == version:
                return item
        return None

    def set_script_meta(self, script_id: int, fields: dict[str, Any]) -> bool:
        """app/env/tags assignment (separate from content edits)."""
        sets, params = [], []
        if "app_id" in fields:
            sets.append("app_id = ?")
            params.append(fields["app_id"])
        if "env_id" in fields:
            sets.append("env_id = ?")
            params.append(fields["env_id"])
        if fields.get("tags") is not None:
            tags = sorted({str(t).strip() for t in fields["tags"] if str(t).strip()})
            sets.append("tags_json = ?")
            params.append(_dumps(tags))
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.extend([time.time(), script_id])
        with self._lock:
            cur = self._conn.execute(f"UPDATE web_scripts SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
        return cur.rowcount > 0

    def all_tags(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute("SELECT tags_json FROM web_scripts").fetchall()
        tags: set[str] = set()
        for r in rows:
            tags.update(_loads(r[0], []))
        return sorted(tags)

    def script_stability(self, script_ids: list[int], *, window: int = 10) -> dict[int, dict[str, Any]]:
        """Recent verdict strip + pass rate + flaky count per script."""
        out: dict[int, dict[str, Any]] = {}
        if not script_ids:
            return out
        with self._lock:
            for sid in script_ids:
                rows = self._conn.execute(
                    "SELECT status, flaky FROM web_exec_items WHERE script_id = ? AND case_type = 'web_script' AND status IN"
                    " ('passed','failed','error') ORDER BY id DESC LIMIT ?",
                    (sid, window),
                ).fetchall()
                statuses = [r[0] for r in rows]
                passed = sum(1 for s in statuses if s == "passed")
                out[sid] = {
                    "recent": statuses[::-1],
                    "pass_rate": round(passed / len(statuses), 3) if statuses else None,
                    "flaky": sum(1 for r in rows if r[1]),
                }
        return out

    # ------------------------------------------------------------------
    # Executions
    # ------------------------------------------------------------------
    def create_exec_run(
        self,
        run_id: str,
        *,
        kind: str,
        title: str,
        scripts: list[dict[str, Any]],
        env_id: int | None,
        credential_id: int | None,
        suite_id: int | None = None,
        trigger: str = "manual",
        triggered_by: str = "",
        retries: int = 0,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO web_exec_runs (id, kind, title, suite_id, env_id, credential_id, trigger,"
                " triggered_by, status, retries, stats_json, created_at) VALUES"
                " (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
                (
                    run_id,
                    kind,
                    title,
                    suite_id,
                    env_id,
                    credential_id,
                    trigger,
                    triggered_by,
                    max(0, int(retries)),
                    _dumps({"total": len(scripts), "passed": 0, "failed": 0, "flaky": 0}),
                    now,
                ),
            )
            for script in scripts:
                self._conn.execute(
                    "INSERT INTO web_exec_items (run_id, script_id, script_title, script_version, language,"
                    " status, case_type) VALUES (?, ?, ?, ?, ?, 'queued', ?)",
                    (
                        run_id,
                        int(script["id"]),
                        str(script.get("title") or ""),
                        int(script.get("version") or 1),
                        str(script.get("language") or "typescript"),
                        str(script.get("case_type") or "web_script"),
                    ),
                )
            self._conn.commit()

    def update_exec_run(self, run_id: str, **fields: Any) -> None:
        sets, params = [], []
        for key in ("status", "error", "started_at", "finished_at"):
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        if "stats" in fields:
            sets.append("stats_json = ?")
            params.append(_dumps(fields["stats"]))
        if not sets:
            return
        params.append(run_id)
        with self._lock:
            self._conn.execute(f"UPDATE web_exec_runs SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def update_exec_item(self, item_id: int, **fields: Any) -> None:
        sets, params = [], []
        for key in ("status", "attempts", "duration_s", "error", "log_tail", "started_at", "finished_at"):
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        if "flaky" in fields:
            sets.append("flaky = ?")
            params.append(1 if fields["flaky"] else 0)
        if "report" in fields:
            sets.append("report_json = ?")
            params.append(_dumps(fields["report"]))
        if "artifacts" in fields:
            sets.append("artifacts_json = ?")
            params.append(_dumps(fields["artifacts"]))
        if not sets:
            return
        params.append(item_id)
        with self._lock:
            self._conn.execute(f"UPDATE web_exec_items SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def get_exec_run(self, run_id: str, *, with_items: bool = True) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_exec_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        run = self._row_to_exec_run(row)
        if with_items:
            run["items"] = self.list_exec_items(run_id)
        return run

    def list_exec_items(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_exec_items WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
        return [self._row_to_exec_item(r) for r in rows]

    def list_exec_runs(
        self,
        *,
        status: str = "",
        suite_id: int | None = None,
        script_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where, params = [], []
        if status:
            where.append("r.status = ?")
            params.append(status)
        if suite_id is not None:
            where.append("r.suite_id = ?")
            params.append(suite_id)
        if script_id is not None:
            where.append("r.id IN (SELECT run_id FROM web_exec_items WHERE script_id = ? AND case_type = 'web_script')")
            params.append(script_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            total = int(self._conn.execute(f"SELECT COUNT(*) FROM web_exec_runs r {clause}", params).fetchone()[0])
            rows = self._conn.execute(
                f"SELECT r.* FROM web_exec_runs r {clause} ORDER BY r.created_at DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [self._row_to_exec_run(r) for r in rows], total

    def delete_exec_runs(self, run_ids: list[str]) -> int:
        if not run_ids:
            return 0
        ph = ",".join("?" for _ in run_ids)
        with self._lock:
            self._conn.execute(f"DELETE FROM web_exec_items WHERE run_id IN ({ph})", run_ids)
            cur = self._conn.execute(
                f"DELETE FROM web_exec_runs WHERE id IN ({ph}) AND status IN ('passed','failed','error','cancelled')",
                run_ids,
            )
            self._conn.commit()
        return cur.rowcount

    def recover_interrupted_runs(self) -> int:
        """Mark runs left queued/running by a crashed process as errored."""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE web_exec_items SET status = 'error', error = 'interrupted (server restarted)',"
                " finished_at = ? WHERE status IN ('queued', 'running')",
                (now,),
            )
            cur = self._conn.execute(
                "UPDATE web_exec_runs SET status = 'error', error = 'interrupted (server restarted)',"
                " finished_at = ? WHERE status IN ('queued', 'running')",
                (now,),
            )
            self._conn.commit()
        return cur.rowcount

    def exec_overview(self, *, days: int = 14) -> dict[str, Any]:
        """Dashboard aggregates: daily pass-rate trend, recent failures, flaky."""
        since = time.time() - days * 86400
        with self._lock:
            trend_rows = self._conn.execute(
                "SELECT date(started_at, 'unixepoch', 'localtime') AS d,"
                " SUM(CASE WHEN status='passed' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN status IN ('failed','error') THEN 1 ELSE 0 END),"
                " SUM(flaky) FROM web_exec_items WHERE started_at >= ? AND case_type = 'web_script'"
                " AND status IN ('passed','failed','error')"
                " GROUP BY d ORDER BY d",
                (since,),
            ).fetchall()
            failing = self._conn.execute(
                "SELECT script_id, script_title, SUM(CASE WHEN status IN ('failed','error') THEN 1 ELSE 0 END) AS f,"
                " COUNT(*) AS n, SUM(flaky) AS fl FROM web_exec_items WHERE started_at >= ? AND case_type = 'web_script'"
                " AND status IN ('passed','failed','error') GROUP BY script_id ORDER BY f DESC, fl DESC LIMIT 8",
                (since,),
            ).fetchall()
            script_counts = self._conn.execute(
                "SELECT status, COUNT(*) FROM web_scripts GROUP BY status"
            ).fetchall()
        return {
            "trend": [
                {"date": r[0], "passed": int(r[1] or 0), "failed": int(r[2] or 0), "flaky": int(r[3] or 0)}
                for r in trend_rows
            ],
            "top_failing": [
                {
                    "script_id": r[0],
                    "title": r[1],
                    "failed": int(r[2] or 0),
                    "total": int(r[3] or 0),
                    "flaky": int(r[4] or 0),
                }
                for r in failing
                if (r[2] or 0) > 0 or (r[4] or 0) > 0
            ],
            "scripts_by_status": {r[0]: int(r[1]) for r in script_counts},
        }

    @staticmethod
    def _row_to_exec_run(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "title": row["title"],
            "suite_id": row["suite_id"],
            "env_id": row["env_id"],
            "credential_id": row["credential_id"],
            "trigger": row["trigger"],
            "triggered_by": row["triggered_by"],
            "status": row["status"],
            "retries": row["retries"],
            "stats": _loads(row["stats_json"], {}),
            "error": row["error"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    @staticmethod
    def _row_to_exec_item(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "script_id": row["script_id"],
            "script_title": row["script_title"],
            "script_version": row["script_version"],
            "language": row["language"],
            "status": row["status"],
            "attempts": row["attempts"],
            "flaky": bool(row["flaky"]),
            "duration_s": row["duration_s"],
            "error": row["error"],
            "log_tail": row["log_tail"],
            "report": _loads(row["report_json"], {}),
            "artifacts": _loads(row["artifacts_json"], []),
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "case_type": row["case_type"] if "case_type" in row.keys() else "web_script",
        }

    # ------------------------------------------------------------------
    # Suites
    # ------------------------------------------------------------------
    _SUITE_FIELDS = {
        "name": ("name", str),
        "description": ("description", str),
        "app_id": ("app_id", None),
        "env_id": ("env_id", None),
        "credential_id": ("credential_id", None),
        "retries": ("retries", int),
        "schedule_cron": ("schedule_cron", str),
    }

    def create_suite(self, fields: dict[str, Any]) -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO web_suites (name, description, app_id, env_id, credential_id, script_ids_json,"
                " tag_filter_json, retries, schedule_cron, schedule_enabled, notify_json, owner_json,"
                " next_run_at, created_at, updated_at, api_case_ids_json, api_tag_filter_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(fields.get("name") or "").strip(),
                    str(fields.get("description") or "").strip(),
                    fields.get("app_id"),
                    fields.get("env_id"),
                    fields.get("credential_id"),
                    _dumps([int(i) for i in fields.get("script_ids") or []]),
                    _dumps(list(fields.get("tag_filter") or [])),
                    max(0, min(3, int(fields.get("retries") or 0))),
                    str(fields.get("schedule_cron") or "").strip(),
                    1 if fields.get("schedule_enabled") else 0,
                    _dumps(fields.get("notify") or {}),
                    _dumps(fields.get("owner") or {}),
                    fields.get("next_run_at"),
                    now,
                    now,
                    _dumps([int(i) for i in fields.get("api_case_ids") or []]),
                    _dumps([str(t) for t in fields.get("api_tag_filter") or [] if str(t).strip()]),
                ),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def update_suite(self, suite_id: int, fields: dict[str, Any]) -> bool:
        sets, params = [], []
        for key, (column, cast) in self._SUITE_FIELDS.items():
            if key in fields:
                value = fields[key]
                if cast is int:
                    value = max(0, min(3, int(value or 0)))
                elif cast is str:
                    value = str(value or "").strip()
                sets.append(f"{column} = ?")
                params.append(value)
        if fields.get("script_ids") is not None:
            sets.append("script_ids_json = ?")
            params.append(_dumps([int(i) for i in fields["script_ids"]]))
        if fields.get("tag_filter") is not None:
            sets.append("tag_filter_json = ?")
            params.append(_dumps(list(fields["tag_filter"])))
        if fields.get("api_case_ids") is not None:
            sets.append("api_case_ids_json = ?")
            params.append(_dumps([int(i) for i in fields["api_case_ids"]]))
        if fields.get("api_tag_filter") is not None:
            sets.append("api_tag_filter_json = ?")
            params.append(_dumps([str(t) for t in fields["api_tag_filter"] if str(t).strip()]))
        if "schedule_enabled" in fields:
            sets.append("schedule_enabled = ?")
            params.append(1 if fields["schedule_enabled"] else 0)
        if fields.get("notify") is not None:
            sets.append("notify_json = ?")
            params.append(_dumps(fields["notify"]))
        if fields.get("owner") is not None:
            sets.append("owner_json = ?")
            params.append(_dumps(fields["owner"]))
        if "next_run_at" in fields:
            sets.append("next_run_at = ?")
            params.append(fields["next_run_at"])
        if "last_run_id" in fields:
            sets.append("last_run_id = ?")
            params.append(fields["last_run_id"])
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.extend([time.time(), suite_id])
        with self._lock:
            cur = self._conn.execute(f"UPDATE web_suites SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
        return cur.rowcount > 0

    def delete_suite(self, suite_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM web_suites WHERE id = ?", (suite_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def get_suite(self, suite_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM web_suites WHERE id = ?", (suite_id,)).fetchone()
        return self._row_to_suite(row) if row else None

    def list_suites(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM web_suites ORDER BY name COLLATE NOCASE").fetchall()
        return [self._row_to_suite(r) for r in rows]

    def due_suites(self, now: float) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM web_suites WHERE schedule_enabled = 1 AND schedule_cron != ''"
                " AND next_run_at IS NOT NULL AND next_run_at <= ?",
                (now,),
            ).fetchall()
        return [self._row_to_suite(r) for r in rows]

    def resolve_suite_scripts(self, suite: dict[str, Any]) -> list[dict[str, Any]]:
        """All members of a (possibly mixed) suite: web scripts first, then API
        cases (``case_type`` tells them apart)."""
        members = self.resolve_suite_web_scripts(suite)
        resolve_api = getattr(self, "api_resolve_suite_cases", None)
        if resolve_api is not None:
            members.extend(resolve_api(suite))
        return members

    def resolve_suite_web_scripts(self, suite: dict[str, Any]) -> list[dict[str, Any]]:
        """Explicit script ids ∪ scripts matching any tag of the filter
        (archived scripts are never run)."""
        ids = {int(i) for i in suite.get("script_ids") or []}
        tags = [str(t) for t in suite.get("tag_filter") or [] if str(t).strip()]
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, tags_json, app_id FROM web_scripts WHERE status != 'archived'"
            ).fetchall()
        for r in rows:
            if tags and set(_loads(r["tags_json"], [])) & set(tags):
                if suite.get("app_id") in (None, r["app_id"]):
                    ids.add(int(r["id"]))
        scripts = []
        for sid in sorted(ids):
            script = self.get_script(sid)  # type: ignore[attr-defined]
            if script and script["status"] != "archived":
                scripts.append({**script, "case_type": "web_script"})
        return scripts

    @staticmethod
    def _row_to_suite(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "app_id": row["app_id"],
            "env_id": row["env_id"],
            "credential_id": row["credential_id"],
            "script_ids": _loads(row["script_ids_json"], []),
            "tag_filter": _loads(row["tag_filter_json"], []),
            "api_case_ids": _loads(row["api_case_ids_json"], []) if "api_case_ids_json" in row.keys() else [],
            "api_tag_filter": _loads(row["api_tag_filter_json"], []) if "api_tag_filter_json" in row.keys() else [],
            "retries": row["retries"],
            "schedule_cron": row["schedule_cron"],
            "schedule_enabled": bool(row["schedule_enabled"]),
            "notify": _loads(row["notify_json"], {}),
            "owner": _loads(row["owner_json"], {}),
            "last_run_id": row["last_run_id"],
            "next_run_at": row["next_run_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


__all__ = ["AssetStoreMixin", "RUN_TERMINAL", "migrate_v3"]
