"""API-automation tables (schema v4) mixed into :class:`WebAutoStore`.

All tables live in the same per-user ``webauto.db`` as the web-automation
assets so environments, suites, executions, the scheduler, CI tokens and
notifications are shared. Migrations are additive only.

api_services        — logical services of an app (order-svc, petstore…)
api_defs            — interface assets: METHOD + path + params / body / responses
api_def_versions    — snapshot + diff per change (re-import)
api_import_jobs     — import history with change summaries (= change events)
api_env_config      — per web_env: service map, variables, headers, protection…
api_auth_profiles   — per env: none / basic / bearer / apikey / oauth2 / login flow
api_cases           — DSL (YAML) or Python cases + status / source / traceability
api_case_versions   — every saved content version (rollback / diff)
api_datasets        — data-driven rows per case
api_step_results    — per-step evidence of executions (request / response / asserts)
api_failure_clusters— root-cause groups of a run
api_gen_jobs        — AI / rule generation jobs (progress, tokens, results)
api_gen_cache       — LLM output cache (def fingerprint + config)
api_approvals       — write approvals for production environments
api_perf_baseline   — per api × env latency samples (P50 / P95)
api_snapshots       — response snapshots for ``snapshot`` assertions
api_defects         — defect drafts (push: interface stub, phase 3)
api_audit           — audit log (expectation changes, approvals, prod writes)
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any, Callable

# api_gen_jobs.source_kind of AI usage rows that are not generation jobs
AI_USAGE_KINDS = ("repair", "analyze", "ai_edit", "strengthen")

_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS api_services (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id       INTEGER,
    name         TEXT NOT NULL,
    base_path    TEXT NOT NULL DEFAULT '',
    description  TEXT NOT NULL DEFAULT '',
    owner        TEXT NOT NULL DEFAULT '',
    meta_json    TEXT NOT NULL DEFAULT '{}',
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_services_app ON api_services(app_id);

CREATE TABLE IF NOT EXISTS api_defs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id     INTEGER NOT NULL,
    method         TEXT NOT NULL,
    path           TEXT NOT NULL,
    operation_id   TEXT NOT NULL DEFAULT '',
    summary        TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    tags_json      TEXT NOT NULL DEFAULT '[]',
    params_json    TEXT NOT NULL DEFAULT '[]',
    body_json      TEXT NOT NULL DEFAULT '{}',
    responses_json TEXT NOT NULL DEFAULT '{}',
    security_json  TEXT NOT NULL DEFAULT '[]',
    kind           TEXT NOT NULL DEFAULT 'rest',
    source         TEXT NOT NULL DEFAULT 'manual',
    fingerprint    TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'active',
    version        INTEGER NOT NULL DEFAULT 1,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    UNIQUE(service_id, method, path)
);
CREATE INDEX IF NOT EXISTS idx_api_defs_service ON api_defs(service_id);

CREATE TABLE IF NOT EXISTS api_def_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    api_def_id    INTEGER NOT NULL,
    version       INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL DEFAULT '{}',
    diff_json     TEXT NOT NULL DEFAULT '[]',
    change_level  TEXT NOT NULL DEFAULT 'none',
    import_job_id INTEGER,
    created_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_def_versions_def ON api_def_versions(api_def_id);

CREATE TABLE IF NOT EXISTS api_import_jobs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id              INTEGER,
    service_id          INTEGER,
    kind                TEXT NOT NULL,
    filename            TEXT NOT NULL DEFAULT '',
    stats_json          TEXT NOT NULL DEFAULT '{}',
    change_summary_json TEXT NOT NULL DEFAULT '{}',
    created_by          TEXT NOT NULL DEFAULT '',
    created_at          REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_env_config (
    env_id            INTEGER PRIMARY KEY,
    services_json     TEXT NOT NULL DEFAULT '{}',
    variables_json    TEXT NOT NULL DEFAULT '{}',
    headers_json      TEXT NOT NULL DEFAULT '{}',
    protection        TEXT NOT NULL DEFAULT 'normal',
    egress_allow_json TEXT NOT NULL DEFAULT '[]',
    allow_private     INTEGER NOT NULL DEFAULT 0,
    qps_limit         REAL NOT NULL DEFAULT 5,
    timeout_s         REAL NOT NULL DEFAULT 30,
    verify_tls        INTEGER NOT NULL DEFAULT 1,
    updated_at        REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_auth_profiles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    env_id      INTEGER NOT NULL,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'none',
    config_json TEXT NOT NULL DEFAULT '{}',
    secret_enc  TEXT NOT NULL DEFAULT '',
    ttl_s       INTEGER NOT NULL DEFAULT 1800,
    is_default  INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    UNIQUE(env_id, name)
);

CREATE TABLE IF NOT EXISTS api_cases (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id              INTEGER,
    service_id          INTEGER,
    title               TEXT NOT NULL,
    kind                TEXT NOT NULL DEFAULT 'dsl',
    content             TEXT NOT NULL DEFAULT '',
    tags_json           TEXT NOT NULL DEFAULT '[]',
    priority            TEXT NOT NULL DEFAULT 'P2',
    status              TEXT NOT NULL DEFAULT 'draft',
    source              TEXT NOT NULL DEFAULT 'manual',
    requirement_ref     TEXT NOT NULL DEFAULT '',
    test_point_ids_json TEXT NOT NULL DEFAULT '[]',
    api_def_ids_json    TEXT NOT NULL DEFAULT '[]',
    owner               TEXT NOT NULL DEFAULT '',
    version             INTEGER NOT NULL DEFAULT 1,
    last_status         TEXT NOT NULL DEFAULT '',
    last_run_at         REAL,
    gen_job_id          TEXT NOT NULL DEFAULT '',
    meta_json           TEXT NOT NULL DEFAULT '{}',
    created_at          REAL NOT NULL,
    updated_at          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_cases_app ON api_cases(app_id);

CREATE TABLE IF NOT EXISTS api_case_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    version     INTEGER NOT NULL,
    content     TEXT NOT NULL,
    change_note TEXT NOT NULL DEFAULT '',
    author      TEXT NOT NULL DEFAULT '',
    approved_by TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_case_versions_case ON api_case_versions(case_id);

CREATE TABLE IF NOT EXISTS api_datasets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    rows_json  TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_step_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    item_id         INTEGER NOT NULL,
    iteration       INTEGER NOT NULL DEFAULT 0,
    step_index      INTEGER NOT NULL DEFAULT 0,
    phase           TEXT NOT NULL DEFAULT 'step',
    name            TEXT NOT NULL DEFAULT '',
    api_def_id      INTEGER,
    method          TEXT NOT NULL DEFAULT '',
    url             TEXT NOT NULL DEFAULT '',
    request_json    TEXT NOT NULL DEFAULT '{}',
    response_json   TEXT NOT NULL DEFAULT '{}',
    timings_json    TEXT NOT NULL DEFAULT '{}',
    assertions_json TEXT NOT NULL DEFAULT '[]',
    extracted_json  TEXT NOT NULL DEFAULT '{}',
    curl            TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT '',
    error_kind      TEXT NOT NULL DEFAULT '',
    error           TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_step_results_item ON api_step_results(item_id);
CREATE INDEX IF NOT EXISTS idx_api_step_results_run ON api_step_results(run_id);

CREATE TABLE IF NOT EXISTS api_failure_clusters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    signature       TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    category        TEXT NOT NULL DEFAULT '',
    item_ids_json   TEXT NOT NULL DEFAULT '[]',
    detail_json     TEXT NOT NULL DEFAULT '{}',
    ai_summary      TEXT NOT NULL DEFAULT '',
    suspected_cause TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_failure_clusters_run ON api_failure_clusters(run_id);

CREATE TABLE IF NOT EXISTS api_gen_jobs (
    id            TEXT PRIMARY KEY,
    app_id        INTEGER,
    source_kind   TEXT NOT NULL,
    config_json   TEXT NOT NULL DEFAULT '{}',
    stats_json    TEXT NOT NULL DEFAULT '{}',
    log_json      TEXT NOT NULL DEFAULT '[]',
    case_ids_json TEXT NOT NULL DEFAULT '[]',
    tokens_used   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'queued',
    error         TEXT NOT NULL DEFAULT '',
    created_by    TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    finished_at   REAL
);

CREATE TABLE IF NOT EXISTS api_gen_cache (
    cache_key  TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    env_id      INTEGER NOT NULL,
    requester   TEXT NOT NULL DEFAULT '',
    approver    TEXT NOT NULL DEFAULT '',
    scope_json  TEXT NOT NULL DEFAULT '{}',
    reason      TEXT NOT NULL DEFAULT '',
    expires_at  REAL,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  REAL NOT NULL,
    decided_at  REAL
);

CREATE TABLE IF NOT EXISTS api_perf_baseline (
    api_key      TEXT NOT NULL,
    env_id       INTEGER NOT NULL,
    samples_json TEXT NOT NULL DEFAULT '[]',
    p50          REAL,
    p95          REAL,
    updated_at   REAL NOT NULL,
    PRIMARY KEY (api_key, env_id)
);

CREATE TABLE IF NOT EXISTS api_snapshots (
    case_id    INTEGER NOT NULL,
    step_key   TEXT NOT NULL,
    body_json  TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (case_id, step_key)
);

CREATE TABLE IF NOT EXISTS api_defects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL DEFAULT '',
    item_id     INTEGER,
    case_id     INTEGER,
    title       TEXT NOT NULL,
    body_md     TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL DEFAULT 'normal',
    status      TEXT NOT NULL DEFAULT 'draft',
    push_target TEXT NOT NULL DEFAULT '',
    push_result TEXT NOT NULL DEFAULT '',
    created_by  TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          REAL NOT NULL,
    actor       TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}'
);
"""


def migrate_v4(conn: sqlite3.Connection, table_columns: Callable[[sqlite3.Connection, str], set[str]]) -> None:
    conn.executescript(_SCHEMA_V4)
    if "case_type" not in table_columns(conn, "web_exec_items"):
        conn.execute("ALTER TABLE web_exec_items ADD COLUMN case_type TEXT NOT NULL DEFAULT 'web_script'")
    suite_cols = table_columns(conn, "web_suites")
    if "api_case_ids_json" not in suite_cols:
        conn.execute("ALTER TABLE web_suites ADD COLUMN api_case_ids_json TEXT NOT NULL DEFAULT '[]'")
    if "api_tag_filter_json" not in suite_cols:
        conn.execute("ALTER TABLE web_suites ADD COLUMN api_tag_filter_json TEXT NOT NULL DEFAULT '[]'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_web_exec_items_case ON web_exec_items(case_type, script_id)")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(raw: Any, fallback: Any) -> Any:
    try:
        value = json.loads(raw) if raw not in (None, "") else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback
    return value if value is not None else fallback


def api_case_member(case: dict[str, Any]) -> dict[str, Any]:
    """Shape an API case like a web script for ``create_exec_run``."""
    return {
        "id": case["id"],
        "title": case["title"],
        "version": case["version"],
        "language": "python" if case.get("kind") == "python" else "yaml",
        "case_type": "api_case",
        "status": case["status"],
        "tags": case.get("tags") or [],
        "app_id": case.get("app_id"),
        "module": "",
    }


CASE_STATUSES = ("draft", "validated", "published", "quarantined", "archived")
PROTECTION_LEVELS = ("normal", "protected", "production")
AUTH_KINDS = ("none", "basic", "bearer", "apikey", "oauth2", "login")


class ApiStoreMixin:
    """Data access for the ``api_*`` tables (needs ``_conn`` + ``_lock``)."""

    _conn: sqlite3.Connection
    _lock: Any

    # ------------------------------------------------------------------
    # Services
    # ------------------------------------------------------------------
    def api_create_service(self, *, app_id: int | None, name: str, base_path: str = "", description: str = "", meta: dict | None = None) -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO api_services (app_id, name, base_path, description, meta_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (app_id, name.strip()[:120], base_path.strip(), description.strip(), _dumps(meta or {}), now, now),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_find_service(self, app_id: int | None, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM api_services WHERE IFNULL(app_id, 0) = IFNULL(?, 0) AND name = ?",
                (app_id, name.strip()),
            ).fetchone()
        return self._api_service_row(row) if row else None

    def api_update_service(self, service_id: int, fields: dict[str, Any]) -> None:
        sets, params = [], []
        for key in ("name", "base_path", "description", "owner"):
            if key in fields and fields[key] is not None:
                sets.append(f"{key} = ?")
                params.append(str(fields[key]).strip())
        if "app_id" in fields:
            sets.append("app_id = ?")
            params.append(fields["app_id"])
        if fields.get("meta") is not None:
            sets.append("meta_json = ?")
            params.append(_dumps(fields["meta"]))
        if not sets:
            return
        sets.append("updated_at = ?")
        params.extend([time.time(), service_id])
        with self._lock:
            self._conn.execute(f"UPDATE api_services SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def api_get_service(self, service_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_services WHERE id = ?", (service_id,)).fetchone()
        return self._api_service_row(row) if row else None

    def api_list_services(self, app_id: int | None = None) -> list[dict[str, Any]]:
        where, params = "", []
        if app_id is not None:
            where, params = "WHERE s.app_id = ?", [app_id]
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.*, (SELECT COUNT(*) FROM api_defs d WHERE d.service_id = s.id AND d.status != 'removed') AS def_count"
                f" FROM api_services s {where} ORDER BY s.name COLLATE NOCASE",
                params,
            ).fetchall()
        out = []
        for r in rows:
            item = self._api_service_row(r)
            item["def_count"] = int(r["def_count"])
            out.append(item)
        return out

    def api_delete_service(self, service_id: int) -> bool:
        with self._lock:
            def_ids = [r[0] for r in self._conn.execute("SELECT id FROM api_defs WHERE service_id = ?", (service_id,))]
            if def_ids:
                ph = ",".join("?" for _ in def_ids)
                self._conn.execute(f"DELETE FROM api_def_versions WHERE api_def_id IN ({ph})", def_ids)
            self._conn.execute("DELETE FROM api_defs WHERE service_id = ?", (service_id,))
            cur = self._conn.execute("DELETE FROM api_services WHERE id = ?", (service_id,))
            self._conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _api_service_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "app_id": row["app_id"],
            "name": row["name"],
            "base_path": row["base_path"],
            "description": row["description"],
            "owner": row["owner"],
            "meta": _loads(row["meta_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # Interface definitions
    # ------------------------------------------------------------------
    _DEF_JSON = {
        "tags": "tags_json",
        "params": "params_json",
        "body": "body_json",
        "responses": "responses_json",
        "security": "security_json",
    }

    def api_upsert_def(self, service_id: int, data: dict[str, Any], *, import_job_id: int | None = None,
                       diff: list[dict[str, Any]] | None = None, change_level: str = "none") -> tuple[int, str]:
        """Insert or update a def keyed by (service, METHOD, path).
        Returns ``(def_id, action)`` with action ∈ added / changed / unchanged / restored."""
        method = str(data.get("method") or "GET").upper()
        path = str(data.get("path") or "/")
        now = time.time()
        fingerprint = str(data.get("fingerprint") or "")
        values = {
            "operation_id": str(data.get("operation_id") or "")[:200],
            "summary": str(data.get("summary") or "")[:500],
            "description": str(data.get("description") or "")[:8000],
            "kind": str(data.get("kind") or "rest"),
            "source": str(data.get("source") or "manual"),
            "fingerprint": fingerprint,
        }
        json_values = {col: _dumps(data.get(key) if data.get(key) is not None else ([] if key in ("tags", "params", "security") else {}))
                       for key, col in self._DEF_JSON.items()}
        with self._lock:
            row = self._conn.execute(
                "SELECT id, fingerprint, version, status FROM api_defs WHERE service_id = ? AND method = ? AND path = ?",
                (service_id, method, path),
            ).fetchone()
            if row is None:
                cur = self._conn.execute(
                    "INSERT INTO api_defs (service_id, method, path, operation_id, summary, description, tags_json,"
                    " params_json, body_json, responses_json, security_json, kind, source, fingerprint, status, version,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 1, ?, ?)",
                    (service_id, method, path, values["operation_id"], values["summary"], values["description"],
                     json_values["tags_json"], json_values["params_json"], json_values["body_json"],
                     json_values["responses_json"], json_values["security_json"], values["kind"], values["source"],
                     fingerprint, now, now),
                )
                def_id = int(cur.lastrowid)
                self._conn.execute(
                    "INSERT INTO api_def_versions (api_def_id, version, snapshot_json, diff_json, change_level, import_job_id, created_at)"
                    " VALUES (?, 1, ?, '[]', 'added', ?, ?)",
                    (def_id, _dumps(data), import_job_id, now),
                )
                self._conn.commit()
                return def_id, "added"
            def_id = int(row["id"])
            restored = row["status"] == "removed"
            if row["fingerprint"] == fingerprint and not restored:
                # Keep descriptive fields fresh without bumping the version.
                self._conn.execute(
                    "UPDATE api_defs SET summary = ?, description = ?, operation_id = ?, tags_json = ?, updated_at = ? WHERE id = ?",
                    (values["summary"], values["description"], values["operation_id"], json_values["tags_json"], now, def_id),
                )
                self._conn.commit()
                return def_id, "unchanged"
            version = int(row["version"]) + 1
            self._conn.execute(
                "UPDATE api_defs SET operation_id = ?, summary = ?, description = ?, tags_json = ?, params_json = ?,"
                " body_json = ?, responses_json = ?, security_json = ?, kind = ?, source = ?, fingerprint = ?,"
                " status = 'active', version = ?, updated_at = ? WHERE id = ?",
                (values["operation_id"], values["summary"], values["description"], json_values["tags_json"],
                 json_values["params_json"], json_values["body_json"], json_values["responses_json"],
                 json_values["security_json"], values["kind"], values["source"], fingerprint, version, now, def_id),
            )
            self._conn.execute(
                "INSERT INTO api_def_versions (api_def_id, version, snapshot_json, diff_json, change_level, import_job_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (def_id, version, _dumps(data), _dumps(diff or []), "restored" if restored else change_level, import_job_id, now),
            )
            self._conn.commit()
        return def_id, "restored" if restored else "changed"

    def api_mark_removed(self, def_ids: list[int], *, import_job_id: int | None = None) -> None:
        if not def_ids:
            return
        now = time.time()
        with self._lock:
            for def_id in def_ids:
                row = self._conn.execute("SELECT version FROM api_defs WHERE id = ?", (def_id,)).fetchone()
                if not row:
                    continue
                version = int(row[0]) + 1
                self._conn.execute(
                    "UPDATE api_defs SET status = 'removed', version = ?, updated_at = ? WHERE id = ?", (version, now, def_id)
                )
                self._conn.execute(
                    "INSERT INTO api_def_versions (api_def_id, version, snapshot_json, diff_json, change_level, import_job_id, created_at)"
                    " VALUES (?, ?, '{}', ?, 'breaking', ?, ?)",
                    (def_id, version, _dumps([{"kind": "removed", "level": "breaking", "detail": "interface removed"}]), import_job_id, now),
                )
            self._conn.commit()

    def api_get_def(self, def_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_defs WHERE id = ?", (def_id,)).fetchone()
        return self._api_def_row(row) if row else None

    def api_list_defs(self, *, service_id: int | None = None, app_id: int | None = None, q: str = "", tag: str = "",
                      include_removed: bool = False, ids: list[int] | None = None, limit: int = 2000) -> list[dict[str, Any]]:
        where, params = [], []
        if service_id is not None:
            where.append("d.service_id = ?")
            params.append(service_id)
        if app_id is not None:
            where.append("s.app_id = ?")
            params.append(app_id)
        if q:
            where.append("(d.path LIKE ? OR d.summary LIKE ? OR d.operation_id LIKE ?)")
            params.extend([f"%{q}%"] * 3)
        if tag:
            where.append("d.tags_json LIKE ?")
            params.append(f'%"{tag}"%')
        if not include_removed:
            where.append("d.status != 'removed'")
        if ids is not None:
            if not ids:
                return []
            where.append(f"d.id IN ({','.join('?' for _ in ids)})")
            params.extend(int(i) for i in ids)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT d.*, s.name AS service_name, s.app_id AS app_id FROM api_defs d JOIN api_services s ON s.id = d.service_id"
                f" {clause} ORDER BY s.name, d.path, d.method LIMIT ?",
                (*params, limit),
            ).fetchall()
        out = []
        for r in rows:
            item = self._api_def_row(r)
            item["service_name"] = r["service_name"]
            item["app_id"] = r["app_id"]
            out.append(item)
        return out

    def api_find_def(self, service_ids: list[int], method: str, path: str) -> dict[str, Any] | None:
        if not service_ids:
            return None
        ph = ",".join("?" for _ in service_ids)
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM api_defs WHERE service_id IN ({ph}) AND method = ? AND path = ? AND status != 'removed'",
                (*service_ids, method.upper(), path),
            ).fetchone()
        return self._api_def_row(row) if row else None

    def api_list_def_versions(self, def_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM api_def_versions WHERE api_def_id = ? ORDER BY version DESC", (def_id,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "version": r["version"],
                "snapshot": _loads(r["snapshot_json"], {}),
                "diff": _loads(r["diff_json"], []),
                "change_level": r["change_level"],
                "import_job_id": r["import_job_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def api_delete_def(self, def_id: int) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM api_def_versions WHERE api_def_id = ?", (def_id,))
            cur = self._conn.execute("DELETE FROM api_defs WHERE id = ?", (def_id,))
            self._conn.commit()
        return cur.rowcount > 0

    def _api_def_row(self, row: sqlite3.Row) -> dict[str, Any]:
        item = {
            "id": row["id"],
            "service_id": row["service_id"],
            "method": row["method"],
            "path": row["path"],
            "operation_id": row["operation_id"],
            "summary": row["summary"],
            "description": row["description"],
            "kind": row["kind"],
            "source": row["source"],
            "fingerprint": row["fingerprint"],
            "status": row["status"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for key, col in self._DEF_JSON.items():
            item[key] = _loads(row[col], [] if key in ("tags", "params", "security") else {})
        return item

    # ------------------------------------------------------------------
    # Import jobs (= change events)
    # ------------------------------------------------------------------
    def api_create_import_job(self, *, app_id: int | None, service_id: int | None, kind: str, filename: str, created_by: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO api_import_jobs (app_id, service_id, kind, filename, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (app_id, service_id, kind, filename[:300], created_by, time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_finish_import_job(self, job_id: int, *, service_id: int | None, stats: dict[str, Any], changes: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE api_import_jobs SET service_id = ?, stats_json = ?, change_summary_json = ? WHERE id = ?",
                (service_id, _dumps(stats), _dumps(changes), job_id),
            )
            self._conn.commit()

    def api_list_import_jobs(self, *, app_id: int | None = None, service_id: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        where, params = [], []
        if app_id is not None:
            where.append("app_id = ?")
            params.append(app_id)
        if service_id is not None:
            where.append("service_id = ?")
            params.append(service_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM api_import_jobs {clause} ORDER BY id DESC LIMIT ?", (*params, limit)
            ).fetchall()
        return [self._api_import_row(r) for r in rows]

    def api_get_import_job(self, job_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_import_jobs WHERE id = ?", (job_id,)).fetchone()
        return self._api_import_row(row) if row else None

    @staticmethod
    def _api_import_row(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "app_id": r["app_id"],
            "service_id": r["service_id"],
            "kind": r["kind"],
            "filename": r["filename"],
            "stats": _loads(r["stats_json"], {}),
            "changes": _loads(r["change_summary_json"], {}),
            "created_by": r["created_by"],
            "created_at": r["created_at"],
        }

    # ------------------------------------------------------------------
    # Environment config + auth profiles
    # ------------------------------------------------------------------
    def api_get_env_config(self, env_id: int) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_env_config WHERE env_id = ?", (env_id,)).fetchone()
        if not row:
            return {
                "env_id": env_id,
                "services": {},
                "variables": {},
                "headers": {},
                "protection": "normal",
                "egress_allow": [],
                "allow_private": False,
                "qps_limit": 5.0,
                "timeout_s": 30.0,
                "verify_tls": True,
                "updated_at": None,
            }
        return {
            "env_id": env_id,
            "services": _loads(row["services_json"], {}),
            "variables": _loads(row["variables_json"], {}),
            "headers": _loads(row["headers_json"], {}),
            "protection": row["protection"],
            "egress_allow": _loads(row["egress_allow_json"], []),
            "allow_private": bool(row["allow_private"]),
            "qps_limit": float(row["qps_limit"]),
            "timeout_s": float(row["timeout_s"]),
            "verify_tls": bool(row["verify_tls"]),
            "updated_at": row["updated_at"],
        }

    def api_put_env_config(self, env_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        merged = {**self.api_get_env_config(env_id), **{k: v for k, v in fields.items() if v is not None}}
        protection = merged.get("protection") if merged.get("protection") in PROTECTION_LEVELS else "normal"
        with self._lock:
            self._conn.execute(
                "INSERT INTO api_env_config (env_id, services_json, variables_json, headers_json, protection,"
                " egress_allow_json, allow_private, qps_limit, timeout_s, verify_tls, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(env_id) DO UPDATE SET"
                " services_json = excluded.services_json, variables_json = excluded.variables_json,"
                " headers_json = excluded.headers_json, protection = excluded.protection,"
                " egress_allow_json = excluded.egress_allow_json, allow_private = excluded.allow_private,"
                " qps_limit = excluded.qps_limit, timeout_s = excluded.timeout_s, verify_tls = excluded.verify_tls,"
                " updated_at = excluded.updated_at",
                (
                    env_id,
                    _dumps({str(k).strip(): str(v).strip().rstrip("/") for k, v in (merged.get("services") or {}).items() if str(k).strip()}),
                    _dumps({str(k): v for k, v in (merged.get("variables") or {}).items() if str(k).strip()}),
                    _dumps({str(k): str(v) for k, v in (merged.get("headers") or {}).items() if str(k).strip()}),
                    protection,
                    _dumps([str(x).strip() for x in merged.get("egress_allow") or [] if str(x).strip()][:100]),
                    1 if merged.get("allow_private") else 0,
                    max(0.2, min(200.0, float(merged.get("qps_limit") or 5))),
                    max(1.0, min(300.0, float(merged.get("timeout_s") or 30))),
                    1 if merged.get("verify_tls", True) else 0,
                    time.time(),
                ),
            )
            self._conn.commit()
        return self.api_get_env_config(env_id)

    def api_create_auth_profile(self, *, env_id: int, name: str, kind: str, config: dict[str, Any], secret_enc: str,
                                ttl_s: int = 1800, is_default: bool = False) -> int:
        now = time.time()
        with self._lock:
            if is_default:
                self._conn.execute("UPDATE api_auth_profiles SET is_default = 0 WHERE env_id = ?", (env_id,))
            cur = self._conn.execute(
                "INSERT INTO api_auth_profiles (env_id, name, kind, config_json, secret_enc, ttl_s, is_default, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (env_id, name.strip(), kind if kind in AUTH_KINDS else "none", _dumps(config), secret_enc,
                 max(30, min(86400 * 7, int(ttl_s or 1800))), 1 if is_default else 0, now, now),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_update_auth_profile(self, profile_id: int, fields: dict[str, Any]) -> None:
        sets, params = [], []
        if fields.get("name") is not None:
            sets.append("name = ?")
            params.append(str(fields["name"]).strip())
        if fields.get("kind") in AUTH_KINDS:
            sets.append("kind = ?")
            params.append(fields["kind"])
        if fields.get("config") is not None:
            sets.append("config_json = ?")
            params.append(_dumps(fields["config"]))
        if fields.get("secret_enc") is not None:
            sets.append("secret_enc = ?")
            params.append(fields["secret_enc"])
        if fields.get("ttl_s") is not None:
            sets.append("ttl_s = ?")
            params.append(max(30, min(86400 * 7, int(fields["ttl_s"]))))
        with self._lock:
            if fields.get("is_default") is not None:
                if fields["is_default"]:
                    row = self._conn.execute("SELECT env_id FROM api_auth_profiles WHERE id = ?", (profile_id,)).fetchone()
                    if row:
                        self._conn.execute("UPDATE api_auth_profiles SET is_default = 0 WHERE env_id = ?", (row[0],))
                sets.append("is_default = ?")
                params.append(1 if fields["is_default"] else 0)
            if not sets:
                return
            sets.append("updated_at = ?")
            params.extend([time.time(), profile_id])
            self._conn.execute(f"UPDATE api_auth_profiles SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def api_list_auth_profiles(self, env_id: int, *, with_secret: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM api_auth_profiles WHERE env_id = ? ORDER BY is_default DESC, name", (env_id,)
            ).fetchall()
        return [self._api_auth_row(r, with_secret) for r in rows]

    def api_get_auth_profile(self, profile_id: int, *, with_secret: bool = False) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_auth_profiles WHERE id = ?", (profile_id,)).fetchone()
        return self._api_auth_row(row, with_secret) if row else None

    def api_delete_auth_profile(self, profile_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM api_auth_profiles WHERE id = ?", (profile_id,))
            self._conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _api_auth_row(r: sqlite3.Row, with_secret: bool) -> dict[str, Any]:
        item = {
            "id": r["id"],
            "env_id": r["env_id"],
            "name": r["name"],
            "kind": r["kind"],
            "config": _loads(r["config_json"], {}),
            "has_secret": bool(r["secret_enc"]),
            "ttl_s": r["ttl_s"],
            "is_default": bool(r["is_default"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        if with_secret:
            item["secret_enc"] = r["secret_enc"]
        return item

    # ------------------------------------------------------------------
    # Cases + versions + datasets
    # ------------------------------------------------------------------
    def api_create_case(self, fields: dict[str, Any], *, author: str = "", change_note: str = "created") -> int:
        now = time.time()
        content = str(fields.get("content") or "")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO api_cases (app_id, service_id, title, kind, content, tags_json, priority, status, source,"
                " requirement_ref, test_point_ids_json, api_def_ids_json, owner, version, gen_job_id, meta_json,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (
                    fields.get("app_id"),
                    fields.get("service_id"),
                    str(fields.get("title") or "untitled")[:300],
                    "python" if fields.get("kind") == "python" else "dsl",
                    content,
                    _dumps(sorted({str(t).strip() for t in fields.get("tags") or [] if str(t).strip()})),
                    str(fields.get("priority") or "P2")[:4],
                    fields.get("status") if fields.get("status") in CASE_STATUSES else "draft",
                    str(fields.get("source") or "manual"),
                    str(fields.get("requirement_ref") or "")[:200],
                    _dumps([int(i) for i in fields.get("test_point_ids") or []]),
                    _dumps(sorted({int(i) for i in fields.get("api_def_ids") or []})),
                    str(fields.get("owner") or author or ""),
                    str(fields.get("gen_job_id") or ""),
                    _dumps(fields.get("meta") or {}),
                    now,
                    now,
                ),
            )
            case_id = int(cur.lastrowid)
            self._conn.execute(
                "INSERT INTO api_case_versions (case_id, version, content, change_note, author, created_at) VALUES (?, 1, ?, ?, ?, ?)",
                (case_id, content, change_note, author, now),
            )
            self._conn.commit()
        return case_id

    _CASE_SCALARS = ("title", "priority", "requirement_ref", "owner", "app_id", "service_id", "last_status", "last_run_at", "gen_job_id")

    def api_update_case(self, case_id: int, fields: dict[str, Any], *, author: str = "", change_note: str = "",
                        approved_by: str = "") -> bool:
        """Content changes create a new version; metadata changes do not."""
        current = self.api_get_case(case_id)
        if not current:
            return False
        sets, params = [], []
        for key in self._CASE_SCALARS:
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        if fields.get("status") in CASE_STATUSES:
            sets.append("status = ?")
            params.append(fields["status"])
        if fields.get("source"):
            sets.append("source = ?")
            params.append(str(fields["source"]))
        if fields.get("kind") in ("dsl", "python"):
            sets.append("kind = ?")
            params.append(fields["kind"])
        if fields.get("tags") is not None:
            sets.append("tags_json = ?")
            params.append(_dumps(sorted({str(t).strip() for t in fields["tags"] if str(t).strip()})))
        if fields.get("test_point_ids") is not None:
            sets.append("test_point_ids_json = ?")
            params.append(_dumps([int(i) for i in fields["test_point_ids"]]))
        if fields.get("api_def_ids") is not None:
            sets.append("api_def_ids_json = ?")
            params.append(_dumps(sorted({int(i) for i in fields["api_def_ids"]})))
        if fields.get("meta") is not None:
            sets.append("meta_json = ?")
            params.append(_dumps(fields["meta"]))
        new_version = None
        if "content" in fields and str(fields["content"]) != current["content"]:
            new_version = int(current["version"]) + 1
            sets.extend(["content = ?", "version = ?"])
            params.extend([str(fields["content"]), new_version])
        if not sets:
            return True
        sets.append("updated_at = ?")
        params.extend([time.time(), case_id])
        with self._lock:
            self._conn.execute(f"UPDATE api_cases SET {', '.join(sets)} WHERE id = ?", params)
            if new_version is not None:
                self._conn.execute(
                    "INSERT INTO api_case_versions (case_id, version, content, change_note, author, approved_by, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (case_id, new_version, str(fields["content"]), change_note[:500], author, approved_by, time.time()),
                )
            self._conn.commit()
        return True

    def api_get_case(self, case_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_cases WHERE id = ?", (case_id,)).fetchone()
        return self._api_case_row(row) if row else None

    def api_list_cases(self, *, app_id: int | None = None, service_id: int | None = None, status: str = "", source: str = "",
                       tag: str = "", q: str = "", ids: list[int] | None = None, def_id: int | None = None,
                       gen_job_id: str = "", limit: int = 500, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        where, params = [], []
        if app_id is not None:
            where.append("app_id = ?")
            params.append(app_id)
        if service_id is not None:
            where.append("service_id = ?")
            params.append(service_id)
        if status:
            where.append("status = ?")
            params.append(status)
        else:
            where.append("status != 'archived'")
        if source:
            where.append("source = ?")
            params.append(source)
        if tag:
            where.append("tags_json LIKE ?")
            params.append(f'%"{tag}"%')
        if q:
            where.append("(title LIKE ? OR content LIKE ? OR requirement_ref LIKE ?)")
            params.extend([f"%{q}%"] * 3)
        if def_id is not None:
            where.append("(api_def_ids_json LIKE ? OR api_def_ids_json LIKE ? OR api_def_ids_json LIKE ? OR api_def_ids_json = ?)")
            params.extend([f"[{def_id},%", f"%, {def_id},%", f"%, {def_id}]", f"[{def_id}]"])
        if gen_job_id:
            where.append("gen_job_id = ?")
            params.append(gen_job_id)
        if ids is not None:
            if not ids:
                return [], 0
            where.append(f"id IN ({','.join('?' for _ in ids)})")
            params.extend(int(i) for i in ids)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            total = int(self._conn.execute(f"SELECT COUNT(*) FROM api_cases {clause}", params).fetchone()[0])
            rows = self._conn.execute(
                f"SELECT * FROM api_cases {clause} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(limit, 5000)), max(0, offset)),
            ).fetchall()
        return [self._api_case_row(r) for r in rows], total

    def api_resolve_suite_cases(self, suite: dict[str, Any]) -> list[dict[str, Any]]:
        """API members of a suite: explicit case ids (any non-archived status) ∪
        published / quarantined cases carrying one of ``api_tag_filter``."""
        ids = {int(i) for i in suite.get("api_case_ids") or []}
        tags = {str(t) for t in suite.get("api_tag_filter") or [] if str(t).strip()}
        if tags:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id, tags_json, app_id FROM api_cases WHERE status IN ('published', 'quarantined')"
                ).fetchall()
            for r in rows:
                if set(_loads(r["tags_json"], [])) & tags and suite.get("app_id") in (None, r["app_id"]):
                    ids.add(int(r["id"]))
        cases, _ = self.api_list_cases(ids=sorted(ids), limit=5000) if ids else ([], 0)
        return [api_case_member(c) for c in sorted(cases, key=lambda c: c["id"])]

    def api_case_tags(self) -> list[str]:
        tags: set[str] = set()
        with self._lock:
            for (raw,) in self._conn.execute("SELECT tags_json FROM api_cases WHERE status != 'archived'"):
                tags.update(_loads(raw, []))
        return sorted(tags)

    def api_delete_cases(self, ids: list[int]) -> int:
        if not ids:
            return 0
        ph = ",".join("?" for _ in ids)
        with self._lock:
            self._conn.execute(f"DELETE FROM api_case_versions WHERE case_id IN ({ph})", ids)
            self._conn.execute(f"DELETE FROM api_datasets WHERE case_id IN ({ph})", ids)
            self._conn.execute(f"DELETE FROM api_snapshots WHERE case_id IN ({ph})", ids)
            cur = self._conn.execute(f"DELETE FROM api_cases WHERE id IN ({ph})", ids)
            self._conn.commit()
        return cur.rowcount

    def api_list_case_versions(self, case_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM api_case_versions WHERE case_id = ? ORDER BY version DESC", (case_id,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "version": r["version"],
                "content": r["content"],
                "change_note": r["change_note"],
                "author": r["author"],
                "approved_by": r["approved_by"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def api_get_case_version(self, case_id: int, version: int) -> dict[str, Any] | None:
        return next((v for v in self.api_list_case_versions(case_id) if v["version"] == version), None)

    @staticmethod
    def _api_case_row(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "app_id": r["app_id"],
            "service_id": r["service_id"],
            "title": r["title"],
            "kind": r["kind"],
            "content": r["content"],
            "tags": _loads(r["tags_json"], []),
            "priority": r["priority"],
            "status": r["status"],
            "source": r["source"],
            "requirement_ref": r["requirement_ref"],
            "test_point_ids": _loads(r["test_point_ids_json"], []),
            "api_def_ids": _loads(r["api_def_ids_json"], []),
            "owner": r["owner"],
            "version": r["version"],
            "last_status": r["last_status"],
            "last_run_at": r["last_run_at"],
            "gen_job_id": r["gen_job_id"],
            "meta": _loads(r["meta_json"], {}),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def api_list_datasets(self, case_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM api_datasets WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
        return [{"id": r["id"], "case_id": r["case_id"], "name": r["name"], "rows": _loads(r["rows_json"], []),
                 "updated_at": r["updated_at"]} for r in rows]

    def api_get_dataset(self, dataset_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM api_datasets WHERE id = ?", (dataset_id,)).fetchone()
        return {"id": r["id"], "case_id": r["case_id"], "name": r["name"], "rows": _loads(r["rows_json"], [])} if r else None

    def api_save_dataset(self, case_id: int, name: str, rows: list[dict[str, Any]], dataset_id: int | None = None) -> int:
        now = time.time()
        with self._lock:
            if dataset_id:
                self._conn.execute(
                    "UPDATE api_datasets SET name = ?, rows_json = ?, updated_at = ? WHERE id = ? AND case_id = ?",
                    (name, _dumps(rows), now, dataset_id, case_id),
                )
                self._conn.commit()
                return int(dataset_id)
            cur = self._conn.execute(
                "INSERT INTO api_datasets (case_id, name, rows_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (case_id, name, _dumps(rows), now, now),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_delete_dataset(self, dataset_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM api_datasets WHERE id = ?", (dataset_id,))
            self._conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Step results
    # ------------------------------------------------------------------
    def api_save_step_results(self, run_id: str, item_id: int, steps: list[dict[str, Any]]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM api_step_results WHERE item_id = ?", (item_id,))
            for s in steps:
                self._conn.execute(
                    "INSERT INTO api_step_results (run_id, item_id, iteration, step_index, phase, name, api_def_id, method, url,"
                    " request_json, response_json, timings_json, assertions_json, extracted_json, curl, status, error_kind,"
                    " error, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id, item_id, int(s.get("iteration") or 0), int(s.get("index") or 0), str(s.get("phase") or "step"),
                        str(s.get("name") or "")[:300], s.get("api_def_id"), str(s.get("method") or ""),
                        str(s.get("url") or "")[:2000], _dumps(s.get("request") or {}), _dumps(s.get("response") or {}),
                        _dumps(s.get("timings") or {}), _dumps(s.get("assertions") or []), _dumps(s.get("extracted") or {}),
                        str(s.get("curl") or ""), str(s.get("status") or ""), str(s.get("error_kind") or ""),
                        str(s.get("error") or "")[:4000], now,
                    ),
                )
            self._conn.commit()

    def api_response_samples(self, def_ids: list[int], *, limit: int = 80) -> list[tuple[int, int, Any]]:
        """Recent real responses ``(api_def_id, http status, body)`` of these interfaces (envelope detection)."""
        ids = [int(i) for i in def_ids if i is not None][:500]
        if not ids:
            return []
        ph = ",".join("?" * len(ids))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT api_def_id, response_json FROM api_step_results WHERE api_def_id IN ({ph}) AND phase != 'teardown'"
                " ORDER BY id DESC LIMIT ?", (*ids, int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            resp = _loads(r["response_json"], {})
            if isinstance(resp, dict) and resp.get("status"):
                out.append((int(r["api_def_id"]), int(resp["status"]), resp.get("body")))
        return out

    def api_list_step_results(self, item_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM api_step_results WHERE item_id = ? ORDER BY iteration, CASE phase WHEN 'setup' THEN 0"
                " WHEN 'step' THEN 1 ELSE 2 END, step_index, id",
                (item_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "item_id": r["item_id"],
                "iteration": r["iteration"],
                "index": r["step_index"],
                "phase": r["phase"],
                "name": r["name"],
                "api_def_id": r["api_def_id"],
                "method": r["method"],
                "url": r["url"],
                "request": _loads(r["request_json"], {}),
                "response": _loads(r["response_json"], {}),
                "timings": _loads(r["timings_json"], {}),
                "assertions": _loads(r["assertions_json"], []),
                "extracted": _loads(r["extracted_json"], {}),
                "curl": r["curl"],
                "status": r["status"],
                "error_kind": r["error_kind"],
                "error": r["error"],
            }
            for r in rows
        ]

    def api_case_items(self, case_id: int, *, limit: int = 20) -> list[dict[str, Any]]:
        """Recent execution items of a case (newest first) with run meta."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.*, r.env_id AS env_id, r.created_at AS run_created FROM web_exec_items i JOIN web_exec_runs r"
                " ON r.id = i.run_id WHERE i.case_type = 'api_case' AND i.script_id = ? AND i.status IN"
                " ('passed','failed','error') ORDER BY i.id DESC LIMIT ?",
                (case_id, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "status": r["status"],
                "flaky": bool(r["flaky"]),
                "version": r["script_version"],
                "env_id": r["env_id"],
                "error": r["error"],
                "report": _loads(r["report_json"], {}),
                "duration_s": r["duration_s"],
                "started_at": r["started_at"],
            }
            for r in rows
        ]

    def api_list_runs(self, *, status: str = "", limit: int = 30, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        """Executions that contain at least one API case (kind api / mixed / suites)."""
        where = ["r.id IN (SELECT run_id FROM web_exec_items WHERE case_type = 'api_case')"]
        params: list[Any] = []
        if status:
            where.append("r.status = ?")
            params.append(status)
        clause = "WHERE " + " AND ".join(where)
        with self._lock:
            total = int(self._conn.execute(f"SELECT COUNT(*) FROM web_exec_runs r {clause}", params).fetchone()[0])
            rows = self._conn.execute(
                f"SELECT r.* FROM web_exec_runs r {clause} ORDER BY r.created_at DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return [self._row_to_exec_run(r) for r in rows], total  # type: ignore[attr-defined]

    # ------------------------------------------------------------------
    # Failure clusters
    # ------------------------------------------------------------------
    def api_replace_clusters(self, run_id: str, clusters: list[dict[str, Any]]) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM api_failure_clusters WHERE run_id = ?", (run_id,))
            for c in clusters:
                self._conn.execute(
                    "INSERT INTO api_failure_clusters (run_id, signature, title, category, item_ids_json, detail_json,"
                    " ai_summary, suspected_cause, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, c["signature"], c.get("title", ""), c.get("category", ""), _dumps(c.get("item_ids") or []),
                     _dumps(c.get("detail") or {}), c.get("ai_summary", ""), c.get("suspected_cause", ""), now),
                )
            self._conn.commit()

    def api_list_clusters(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM api_failure_clusters WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "signature": r["signature"],
                "title": r["title"],
                "category": r["category"],
                "item_ids": _loads(r["item_ids_json"], []),
                "detail": _loads(r["detail_json"], {}),
                "ai_summary": r["ai_summary"],
                "suspected_cause": r["suspected_cause"],
            }
            for r in rows
        ]

    def api_update_cluster(self, cluster_id: int, *, ai_summary: str, suspected_cause: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE api_failure_clusters SET ai_summary = ?, suspected_cause = ? WHERE id = ?",
                (ai_summary, suspected_cause, cluster_id),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Generation jobs + cache
    # ------------------------------------------------------------------
    def api_create_gen_job(self, job_id: str, *, app_id: int | None, source_kind: str, config: dict[str, Any], created_by: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO api_gen_jobs (id, app_id, source_kind, config_json, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (job_id, app_id, source_kind, _dumps(config), created_by, time.time()),
            )
            self._conn.commit()

    def api_update_gen_job(self, job_id: str, **fields: Any) -> None:
        sets, params = [], []
        for key in ("status", "error", "tokens_used", "finished_at"):
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        for key, col in (("stats", "stats_json"), ("log", "log_json"), ("case_ids", "case_ids_json")):
            if key in fields:
                sets.append(f"{col} = ?")
                params.append(_dumps(fields[key]))
        if not sets:
            return
        params.append(job_id)
        with self._lock:
            self._conn.execute(f"UPDATE api_gen_jobs SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def api_get_gen_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM api_gen_jobs WHERE id = ?", (job_id,)).fetchone()
        return self._api_gen_row(r) if r else None

    def api_list_gen_jobs(self, limit: int = 30, *, include_usage: bool = False) -> list[dict[str, Any]]:
        """Generation jobs; AI repair / analysis / editing rows (budget bookkeeping) are hidden by default."""
        where = "" if include_usage else f" WHERE source_kind NOT IN ({','.join(repr(k) for k in AI_USAGE_KINDS)})"
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM api_gen_jobs{where} ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._api_gen_row(r) for r in rows]

    def api_record_ai_usage(self, kind: str, tokens: int, *, actor: str = "", detail: dict[str, Any] | None = None) -> None:
        """Book tokens of a one-shot AI call (analysis / editing) against the daily budget."""
        if int(tokens or 0) <= 0:
            return
        job_id = f"u{int(time.time() * 1000)}{uuid.uuid4().hex[:4]}"
        self.api_create_gen_job(job_id, app_id=None, source_kind=kind, config=detail or {}, created_by=actor)
        self.api_update_gen_job(job_id, status="done", tokens_used=int(tokens), finished_at=time.time())

    def api_tokens_since(self, since: float) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COALESCE(SUM(tokens_used), 0) FROM api_gen_jobs WHERE created_at >= ?", (since,)).fetchone()
        return int(row[0] or 0)

    @staticmethod
    def _api_gen_row(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "app_id": r["app_id"],
            "source_kind": r["source_kind"],
            "config": _loads(r["config_json"], {}),
            "stats": _loads(r["stats_json"], {}),
            "log": _loads(r["log_json"], []),
            "case_ids": _loads(r["case_ids_json"], []),
            "tokens_used": r["tokens_used"],
            "status": r["status"],
            "error": r["error"],
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "finished_at": r["finished_at"],
        }

    def api_cache_get(self, key: str) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM api_gen_cache WHERE cache_key = ?", (key,)).fetchone()
        return _loads(row[0], None) if row else None

    def api_cache_put(self, key: str, payload: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO api_gen_cache (cache_key, payload, created_at) VALUES (?, ?, ?)",
                (key, _dumps(payload), time.time()),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------
    def api_create_approval(self, *, env_id: int, requester: str, scope: dict[str, Any], reason: str, hours: float) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO api_approvals (env_id, requester, scope_json, reason, expires_at, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (env_id, requester, _dumps(scope), reason[:500], time.time() + max(0.1, min(168.0, hours)) * 3600, time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_decide_approval(self, approval_id: int, *, approver: str, approve: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE api_approvals SET status = ?, approver = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                ("approved" if approve else "rejected", approver, time.time(), approval_id),
            )
            self._conn.commit()

    def api_list_approvals(self, env_id: int | None = None) -> list[dict[str, Any]]:
        where, params = "", []
        if env_id is not None:
            where, params = "WHERE env_id = ?", [env_id]
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM api_approvals {where} ORDER BY id DESC LIMIT 200", params).fetchall()
        now = time.time()
        out = []
        for r in rows:
            status = r["status"]
            if status == "approved" and r["expires_at"] and r["expires_at"] < now:
                status = "expired"
            out.append({
                "id": r["id"], "env_id": r["env_id"], "requester": r["requester"], "approver": r["approver"],
                "scope": _loads(r["scope_json"], {}), "reason": r["reason"], "expires_at": r["expires_at"],
                "status": status, "created_at": r["created_at"], "decided_at": r["decided_at"],
            })
        return out

    def api_active_approvals(self, env_id: int) -> list[dict[str, Any]]:
        return [a for a in self.api_list_approvals(env_id) if a["status"] == "approved"]

    # ------------------------------------------------------------------
    # Perf baseline / snapshots
    # ------------------------------------------------------------------
    def api_record_latency(self, api_key: str, env_id: int, latency_ms: float, *, keep: int = 100) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT samples_json FROM api_perf_baseline WHERE api_key = ? AND env_id = ?", (api_key, env_id)
            ).fetchone()
            samples = _loads(row[0], []) if row else []
            samples = (samples + [round(float(latency_ms), 1)])[-keep:]
            ordered = sorted(samples)
            p50 = ordered[int(0.5 * (len(ordered) - 1))]
            p95 = ordered[int(round(0.95 * (len(ordered) - 1)))]
            self._conn.execute(
                "INSERT OR REPLACE INTO api_perf_baseline (api_key, env_id, samples_json, p50, p95, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (api_key, env_id, _dumps(samples), p50, p95, time.time()),
            )
            self._conn.commit()
        return {"p50": p50, "p95": p95, "samples": len(samples)}

    def api_perf_baselines(self, env_id: int | None = None) -> list[dict[str, Any]]:
        where, params = "", []
        if env_id is not None:
            where, params = "WHERE env_id = ?", [env_id]
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM api_perf_baseline {where} ORDER BY p95 DESC LIMIT 200", params).fetchall()
        return [{"api_key": r["api_key"], "env_id": r["env_id"], "p50": r["p50"], "p95": r["p95"],
                 "samples": len(_loads(r["samples_json"], [])), "updated_at": r["updated_at"]} for r in rows]

    def api_get_snapshot(self, case_id: int, step_key: str) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT body_json FROM api_snapshots WHERE case_id = ? AND step_key = ?", (case_id, step_key)
            ).fetchone()
        return _loads(row[0], None) if row else None

    def api_put_snapshot(self, case_id: int, step_key: str, body: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO api_snapshots (case_id, step_key, body_json, updated_at) VALUES (?, ?, ?, ?)",
                (case_id, step_key, _dumps(body), time.time()),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Defects + audit
    # ------------------------------------------------------------------
    def api_create_defect(self, fields: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO api_defects (run_id, item_id, case_id, title, body_md, severity, status, created_by, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
                (fields.get("run_id") or "", fields.get("item_id"), fields.get("case_id"), str(fields.get("title") or "")[:300],
                 str(fields.get("body_md") or ""), str(fields.get("severity") or "normal"), str(fields.get("created_by") or ""),
                 time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def api_update_defect(self, defect_id: int, **fields: Any) -> None:
        sets, params = [], []
        for key in ("title", "body_md", "severity", "status", "push_target", "push_result"):
            if key in fields:
                sets.append(f"{key} = ?")
                params.append(fields[key])
        if not sets:
            return
        params.append(defect_id)
        with self._lock:
            self._conn.execute(f"UPDATE api_defects SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()

    def api_list_defects(self, *, run_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
        where, params = "", []
        if run_id:
            where, params = "WHERE run_id = ?", [run_id]
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM api_defects {where} ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
        return [dict(r) for r in rows]

    def api_get_defect(self, defect_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM api_defects WHERE id = ?", (defect_id,)).fetchone()
        return dict(row) if row else None

    def api_audit(self, actor: str, action: str, target: str = "", detail: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO api_audit (at, actor, action, target, detail_json) VALUES (?, ?, ?, ?, ?)",
                (time.time(), actor, action, target, _dumps(detail or {})),
            )
            self._conn.commit()

    def api_list_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM api_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "at": r["at"], "actor": r["actor"], "action": r["action"], "target": r["target"],
                 "detail": _loads(r["detail_json"], {})} for r in rows]

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    def api_overview(self, *, days: int = 14) -> dict[str, Any]:
        since = time.time() - days * 86400
        with self._lock:
            defs_total = int(self._conn.execute("SELECT COUNT(*) FROM api_defs WHERE status != 'removed'").fetchone()[0])
            case_rows = self._conn.execute(
                "SELECT status, source, COUNT(*) FROM api_cases WHERE status != 'archived' GROUP BY status, source"
            ).fetchall()
            published_defs: set[int] = set()
            covered_any: set[int] = set()
            for status, raw in self._conn.execute("SELECT status, api_def_ids_json FROM api_cases WHERE status != 'archived'"):
                ids = {int(i) for i in _loads(raw, [])}
                covered_any |= ids
                if status in ("published", "validated"):
                    published_defs |= ids
            live_defs = {int(r[0]) for r in self._conn.execute("SELECT id FROM api_defs WHERE status != 'removed'")}
            trend_rows = self._conn.execute(
                "SELECT date(started_at, 'unixepoch', 'localtime') AS d,"
                " SUM(CASE WHEN status='passed' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN status='error' THEN 1 ELSE 0 END), SUM(flaky)"
                " FROM web_exec_items WHERE case_type = 'api_case' AND started_at >= ? AND status IN ('passed','failed','error')"
                " GROUP BY d ORDER BY d",
                (since,),
            ).fetchall()
            gen = self._conn.execute(
                "SELECT SUM(CASE WHEN source_kind IN ('repair', 'analyze', 'ai_edit') THEN 0 ELSE 1 END),"
                " COALESCE(SUM(tokens_used), 0) FROM api_gen_jobs WHERE created_at >= ?", (since,)
            ).fetchone()
            services = int(self._conn.execute("SELECT COUNT(*) FROM api_services").fetchone()[0])
            defects = int(self._conn.execute("SELECT COUNT(*) FROM api_defects").fetchone()[0])
        by_status: dict[str, int] = {}
        by_source: dict[str, int] = {}
        for status, source, n in case_rows:
            by_status[status] = by_status.get(status, 0) + n
            by_source[source] = by_source.get(source, 0) + n
        flaky = 0
        with self._lock:
            for (raw,) in self._conn.execute("SELECT meta_json FROM api_cases WHERE status != 'archived'"):
                if _loads(raw, {}).get("flaky"):
                    flaky += 1
        return {
            "services": services,
            "defs_total": defs_total,
            "coverage": {
                "covered": len(published_defs & live_defs),
                "covered_any": len(covered_any & live_defs),
                "total": len(live_defs),
                "ratio": round(len(published_defs & live_defs) / len(live_defs), 3) if live_defs else None,
            },
            "cases_by_status": by_status,
            "cases_by_source": by_source,
            "cases_total": sum(by_status.values()),
            "flaky": flaky,
            "defects": defects,
            "trend": [
                {"date": r[0], "passed": r[1] or 0, "failed": r[2] or 0, "error": r[3] or 0, "flaky": r[4] or 0}
                for r in trend_rows
            ],
            "ai": {"jobs": int(gen[0] or 0), "tokens": int(gen[1] or 0)},
        }


__all__ = ["ApiStoreMixin", "AUTH_KINDS", "CASE_STATUSES", "PROTECTION_LEVELS", "migrate_v4"]
