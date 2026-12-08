"""Persistence for the test-case library.

Standalone SQLite store (own database file under the user's data root), so
the test-design feature never touches the session store used by chat and
the question notebook. Per-user isolation comes from PathService, which
already resolves a per-user root in multi-user deployments.

Tables
------
test_cases                 — one row per generated or hand-authored case
testcase_modules           — flat module list cases group under (tree comes later)
testcase_batches           — one row per generation run, for history / auditing
testcase_analysis_batches  — one row per requirement→test-point analysis run
source_snapshots           — the exact source briefing an analysis anchored on
test_scenarios             — scenario-level layer of the two-tier test points
test_points                — extracted test points, with review + traceability
case_test_point            — N:M link between cases and the points they cover

Schema versioning uses ``PRAGMA user_version``; :func:`_migrate` upgrades in
place (additive only — old rows keep working).
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from deeptutor.agents.testcase.models import (
    POINT_REVIEW_STATUSES,
    case_type_to_category,
)
from deeptutor.services.path_service import get_path_service

logger = logging.getLogger(__name__)

_SCHEMA_VERSION = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS test_cases (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    case_key        TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL,
    module          TEXT NOT NULL DEFAULT '',
    case_type       TEXT NOT NULL DEFAULT 'functional',
    priority        TEXT NOT NULL DEFAULT 'P1',
    design_method   TEXT NOT NULL DEFAULT 'scenario',
    preconditions   TEXT NOT NULL DEFAULT '',
    steps_json      TEXT NOT NULL DEFAULT '[]',
    requirement_ref TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL DEFAULT 'generated',
    source_ref      TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'draft',
    batch_id        TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_test_cases_module ON test_cases(module);
CREATE INDEX IF NOT EXISTS idx_test_cases_status ON test_cases(status);
CREATE INDEX IF NOT EXISTS idx_test_cases_batch ON test_cases(batch_id);

CREATE TABLE IF NOT EXISTS testcase_modules (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    parent_id  INTEGER,
    sort       INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE(name, parent_id)
);

CREATE TABLE IF NOT EXISTS testcase_batches (
    id             TEXT PRIMARY KEY,
    objective      TEXT NOT NULL DEFAULT '',
    source_kinds   TEXT NOT NULL DEFAULT '[]',
    config_json    TEXT NOT NULL DEFAULT '{}',
    requested      INTEGER NOT NULL DEFAULT 0,
    completed      INTEGER NOT NULL DEFAULT 0,
    analysis       TEXT NOT NULL DEFAULT '',
    created_at     REAL NOT NULL
);
"""

# v2 — test-point review system (see docs/design/test-point-review-design.md)
_SCHEMA_V2_TABLES = """
CREATE TABLE IF NOT EXISTS testcase_analysis_batches (
    id                 TEXT PRIMARY KEY,
    objective          TEXT NOT NULL DEFAULT '',
    source_kinds       TEXT NOT NULL DEFAULT '[]',
    config_json        TEXT NOT NULL DEFAULT '{}',
    scenario_map_json  TEXT NOT NULL DEFAULT '[]',
    status             TEXT NOT NULL DEFAULT 'running',
    source_snapshot_id INTEGER,
    exploration_trace  TEXT NOT NULL DEFAULT '',
    finish_text        TEXT NOT NULL DEFAULT '',
    error              TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS source_snapshots (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash      TEXT NOT NULL UNIQUE,
    briefing_text     TEXT NOT NULL,
    source_index_json TEXT NOT NULL DEFAULT '[]',
    created_at        REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS test_scenarios (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     TEXT NOT NULL,
    scenario_key TEXT NOT NULL,
    name         TEXT NOT NULL,
    module       TEXT NOT NULL DEFAULT '',
    flow_kind    TEXT NOT NULL DEFAULT 'main',
    actors       TEXT NOT NULL DEFAULT '[]',
    main_flow    TEXT NOT NULL DEFAULT '',
    edge_flows   TEXT NOT NULL DEFAULT '[]',
    sort         INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    UNIQUE(batch_id, scenario_key)
);
CREATE INDEX IF NOT EXISTS idx_scenarios_batch ON test_scenarios(batch_id);

CREATE TABLE IF NOT EXISTS test_points (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id           TEXT NOT NULL,
    scenario_id        INTEGER,
    point_key          TEXT NOT NULL,
    title              TEXT NOT NULL,
    intent             TEXT NOT NULL DEFAULT '',
    module             TEXT NOT NULL DEFAULT '',
    test_category      TEXT NOT NULL DEFAULT 'functional',
    design_methods     TEXT NOT NULL DEFAULT '[]',
    priority_suggested TEXT NOT NULL DEFAULT 'P1',
    type_payload       TEXT NOT NULL DEFAULT '{}',
    automation_candidate TEXT NOT NULL DEFAULT '{}',
    source_quotes      TEXT NOT NULL DEFAULT '[]',
    quote_status       TEXT NOT NULL DEFAULT 'unverified',
    confidence         REAL NOT NULL DEFAULT 0.5,
    needs_attention    INTEGER NOT NULL DEFAULT 0,
    dedup_group        INTEGER,
    review_status      TEXT NOT NULL DEFAULT 'pending',
    review_comment     TEXT NOT NULL DEFAULT '',
    origin_json        TEXT,
    ai_review_json     TEXT,
    stale              INTEGER NOT NULL DEFAULT 0,
    version            INTEGER NOT NULL DEFAULT 1,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    UNIQUE(batch_id, point_key)
);
CREATE INDEX IF NOT EXISTS idx_points_batch ON test_points(batch_id, review_status);
CREATE INDEX IF NOT EXISTS idx_points_scenario ON test_points(scenario_id);

CREATE TABLE IF NOT EXISTS case_test_point (
    case_id  INTEGER NOT NULL,
    point_id INTEGER NOT NULL,
    PRIMARY KEY (case_id, point_id)
);
CREATE INDEX IF NOT EXISTS idx_ctp_point ON case_test_point(point_id);
"""

# Columns added to pre-existing tables in v2 (name, ddl).
_V2_CASE_COLUMNS = (
    ("test_category", "ALTER TABLE test_cases ADD COLUMN test_category TEXT NOT NULL DEFAULT 'functional'"),
    ("type_payload", "ALTER TABLE test_cases ADD COLUMN type_payload TEXT NOT NULL DEFAULT '{}'"),
    ("requirement_refs_json", "ALTER TABLE test_cases ADD COLUMN requirement_refs_json TEXT NOT NULL DEFAULT '[]'"),
    ("stale", "ALTER TABLE test_cases ADD COLUMN stale INTEGER NOT NULL DEFAULT 0"),
)
_V2_BATCH_COLUMNS = (
    ("analysis_batch_id", "ALTER TABLE testcase_batches ADD COLUMN analysis_batch_id TEXT NOT NULL DEFAULT ''"),
    ("point_ids_json", "ALTER TABLE testcase_batches ADD COLUMN point_ids_json TEXT NOT NULL DEFAULT '[]'"),
    ("mode", "ALTER TABLE testcase_batches ADD COLUMN mode TEXT NOT NULL DEFAULT 'direct'"),
)

_VALID_STATUS = ("draft", "adopted", "archived")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection) -> None:
    """Upgrade the schema in place to ``_SCHEMA_VERSION`` (additive only)."""
    conn.executescript(_SCHEMA)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version < 2:
        conn.executescript(_SCHEMA_V2_TABLES)
        case_cols = _table_columns(conn, "test_cases")
        for name, ddl in _V2_CASE_COLUMNS:
            if name not in case_cols:
                conn.execute(ddl)
        batch_cols = _table_columns(conn, "testcase_batches")
        for name, ddl in _V2_BATCH_COLUMNS:
            if name not in batch_cols:
                conn.execute(ddl)
        # Fold legacy 8-value case types into the execution channel so the
        # new filters/exports work on old rows.
        for row in conn.execute("SELECT id, case_type FROM test_cases").fetchall():
            conn.execute(
                "UPDATE test_cases SET test_category = ? WHERE id = ?",
                (case_type_to_category(row[1]), row[0]),
            )
    if version < 3:
        point_cols = _table_columns(conn, "test_points")
        if "attention_reasons" not in point_cols:
            conn.execute(
                "ALTER TABLE test_points ADD COLUMN attention_reasons TEXT NOT NULL DEFAULT '[]'"
            )
    if version < 4:
        point_cols = _table_columns(conn, "test_points")
        if "ai_review_json" not in point_cols:
            conn.execute(
                "ALTER TABLE test_points ADD COLUMN ai_review_json TEXT"
            )
    if version < 5:
        # The explore phase's user-facing summary — replayed when a re-run
        # reuses the cached exploration, so the "research" stage still has
        # something to show.
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "testcase_analysis_batches" in tables:
            batch_cols = _table_columns(conn, "testcase_analysis_batches")
            if "finish_text" not in batch_cols:
                conn.execute(
                    "ALTER TABLE testcase_analysis_batches ADD COLUMN finish_text TEXT NOT NULL DEFAULT ''"
                )
    if version != _SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()


class TestCaseStore:
    """Thread-safe SQLite store for the test-case library."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            _migrate(self._conn)

    # ------------------------------------------------------------------
    # Cases
    # ------------------------------------------------------------------
    def insert_cases(
        self,
        cases: list[dict[str, Any]],
        *,
        batch_id: str = "",
        status: str = "draft",
        source_ref: str = "",
    ) -> list[int]:
        """Persist a generated batch; returns the inserted row ids.

        Each case dict may carry ``point_ids`` (test points it covers) — the
        N:M links land in ``case_test_point`` alongside the rows.
        """
        now = time.time()
        ids: list[int] = []
        with self._lock:
            for case in cases:
                requirement_refs = case.get("requirement_refs")
                cursor = self._conn.execute(
                    """
                    INSERT INTO test_cases (
                        case_key, title, module, case_type, priority,
                        design_method, preconditions, steps_json,
                        requirement_ref, source, source_ref, status,
                        batch_id, test_category, type_payload,
                        requirement_refs_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(case.get("case_id") or ""),
                        str(case.get("title") or "").strip() or "(untitled)",
                        str(case.get("module") or ""),
                        str(case.get("case_type") or "functional"),
                        str(case.get("priority") or "P1"),
                        str(case.get("design_method") or "scenario"),
                        str(case.get("preconditions") or ""),
                        json.dumps(case.get("steps") or [], ensure_ascii=False),
                        str(case.get("requirement_ref") or ""),
                        str(case.get("source") or "generated"),
                        # 逐条用例的引用优先,缺省回落到批次级 source_ref
                        str(case.get("source_ref") or "") or source_ref,
                        status if status in _VALID_STATUS else "draft",
                        batch_id,
                        case_type_to_category(
                            str(case.get("test_category") or case.get("case_type") or "")
                        ),
                        json.dumps(case.get("type_payload") or {}, ensure_ascii=False),
                        json.dumps(
                            requirement_refs if isinstance(requirement_refs, list) else [],
                            ensure_ascii=False,
                        ),
                        now,
                        now,
                    ),
                )
                case_id = int(cursor.lastrowid)
                ids.append(case_id)
                for point_id in case.get("point_ids") or []:
                    try:
                        self._conn.execute(
                            "INSERT OR IGNORE INTO case_test_point (case_id, point_id) "
                            "VALUES (?, ?)",
                            (case_id, int(point_id)),
                        )
                    except (TypeError, ValueError):
                        continue
            if batch_id:
                self._conn.execute(
                    "UPDATE testcase_batches SET completed = ? WHERE id = ?",
                    (len(ids), batch_id),
                )
            self._conn.commit()
        return ids

    def list_cases(
        self,
        *,
        module: str = "",
        case_type: str = "",
        priority: str = "",
        status: str = "",
        query: str = "",
        batch_id: str = "",
        test_category: str = "",
        stale: bool = False,
        point_id: int | None = None,
        analysis_batch_id: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Filtered listing; returns ``(rows, total)``."""
        where: list[str] = []
        params: list[Any] = []
        if module:
            where.append("module = ?")
            params.append(module)
        if case_type:
            where.append("case_type = ?")
            params.append(case_type)
        if test_category:
            where.append("test_category = ?")
            params.append(test_category)
        if priority:
            where.append("priority = ?")
            params.append(priority)
        if status:
            where.append("status = ?")
            params.append(status)
        if batch_id:
            where.append("batch_id = ?")
            params.append(batch_id)
        if stale:
            where.append("stale = 1")
        if analysis_batch_id:
            where.append(
                "batch_id IN (SELECT id FROM testcase_batches WHERE analysis_batch_id = ?)"
            )
            params.append(analysis_batch_id)
        if point_id is not None:
            where.append("id IN (SELECT case_id FROM case_test_point WHERE point_id = ?)")
            params.append(int(point_id))
        if query:
            where.append("(title LIKE ? OR preconditions LIKE ? OR requirement_ref LIKE ?)")
            like = f"%{query}%"
            params.extend([like, like, like])
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            total = int(
                self._conn.execute(
                    f"SELECT COUNT(*) FROM test_cases {clause}", params
                ).fetchone()[0]
            )
            rows = self._conn.execute(
                f"SELECT * FROM test_cases {clause} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, max(1, min(limit, 1000)), max(0, offset)],
            ).fetchall()
        return [self._row_to_case(r) for r in rows], total

    def get_case(self, case_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM test_cases WHERE id = ?", (case_id,)
            ).fetchone()
            if row is None:
                return None
            case = self._row_to_case(row)
            point_rows = self._conn.execute(
                "SELECT p.* FROM test_points p "
                "JOIN case_test_point ctp ON ctp.point_id = p.id "
                "WHERE ctp.case_id = ? ORDER BY p.id",
                (case_id,),
            ).fetchall()
        case["test_points"] = [self._row_to_point(r) for r in point_rows]
        return case

    def update_case(self, case_id: int, fields: dict[str, Any]) -> bool:
        allowed = {
            "title",
            "module",
            "case_type",
            "test_category",
            "priority",
            "design_method",
            "preconditions",
            "requirement_ref",
            "status",
        }
        assignments: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "status" and value not in _VALID_STATUS:
                continue
            assignments.append(f"{key} = ?")
            params.append(str(value))
        if "steps" in fields:
            assignments.append("steps_json = ?")
            params.append(json.dumps(fields["steps"] or [], ensure_ascii=False))
        if "type_payload" in fields:
            assignments.append("type_payload = ?")
            params.append(json.dumps(fields["type_payload"] or {}, ensure_ascii=False))
        if not assignments:
            return False
        assignments.append("updated_at = ?")
        params.append(time.time())
        params.append(case_id)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE test_cases SET {', '.join(assignments)} WHERE id = ?", params
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def set_status(self, ids: list[int], status: str) -> int:
        if status not in _VALID_STATUS or not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE test_cases SET status = ?, updated_at = ? WHERE id IN ({placeholders})",
                [status, time.time(), *ids],
            )
            self._conn.commit()
        return cursor.rowcount

    def delete_cases(self, ids: list[int]) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            cursor = self._conn.execute(
                f"DELETE FROM test_cases WHERE id IN ({placeholders})", ids
            )
            self._conn.commit()
        return cursor.rowcount

    # ------------------------------------------------------------------
    # Modules
    # ------------------------------------------------------------------
    def list_modules(self) -> list[dict[str, Any]]:
        """Modules = explicitly created ones ∪ distinct modules on cases."""
        with self._lock:
            explicit = self._conn.execute(
                "SELECT id, name, parent_id, sort FROM testcase_modules ORDER BY sort, name"
            ).fetchall()
            from_cases = self._conn.execute(
                "SELECT module, COUNT(*) AS n FROM test_cases WHERE module != '' "
                "GROUP BY module ORDER BY n DESC"
            ).fetchall()
        counts = {r["module"]: int(r["n"]) for r in from_cases}
        modules = [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "parent_id": r["parent_id"],
                "case_count": counts.get(str(r["name"]), 0),
            }
            for r in explicit
        ]
        known = {m["name"] for m in modules}
        for name, count in counts.items():
            if name not in known:
                modules.append(
                    {"id": None, "name": name, "parent_id": None, "case_count": count}
                )
        return modules

    def create_module(self, name: str, parent_id: int | None = None) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("module name is required")
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO testcase_modules (name, parent_id, created_at) "
                "VALUES (?, ?, ?)",
                (name, parent_id, time.time()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id, name, parent_id FROM testcase_modules WHERE name = ? "
                "AND parent_id IS ?",
                (name, parent_id),
            ).fetchone()
        return {"id": int(row["id"]), "name": row["name"], "parent_id": row["parent_id"]}

    def delete_module(self, module_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT name FROM testcase_modules WHERE id = ?", (module_id,)
            ).fetchone()
            if not row:
                return False
            # Cases keep their module label — deleting the module only
            # removes the organizational entry, never the cases.
            cursor = self._conn.execute(
                "DELETE FROM testcase_modules WHERE id = ?", (module_id,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Batches + stats
    # ------------------------------------------------------------------
    def create_batch(
        self,
        batch_id: str,
        *,
        objective: str,
        source_kinds: list[str],
        config: dict[str, Any],
        requested: int,
        analysis_batch_id: str = "",
        point_ids: list[int] | None = None,
        mode: str = "direct",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO testcase_batches "
                "(id, objective, source_kinds, config_json, requested, "
                " analysis_batch_id, point_ids_json, mode, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    objective,
                    json.dumps(source_kinds, ensure_ascii=False),
                    json.dumps(config, ensure_ascii=False),
                    requested,
                    analysis_batch_id,
                    json.dumps(point_ids or [], ensure_ascii=False),
                    mode if mode in ("direct", "review") else "direct",
                    time.time(),
                ),
            )
            self._conn.commit()

    def finish_batch(self, batch_id: str, *, completed: int, analysis: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE testcase_batches SET completed = ?, analysis = ? WHERE id = ?",
                (completed, analysis, batch_id),
            )
            self._conn.commit()

    def list_batches(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM testcase_batches ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "objective": r["objective"],
                "source_kinds": json.loads(r["source_kinds"] or "[]"),
                "requested": int(r["requested"]),
                "completed": int(r["completed"]),
                "analysis": r["analysis"],
                "analysis_batch_id": r["analysis_batch_id"] if "analysis_batch_id" in r.keys() else "",
                "point_ids": json.loads(r["point_ids_json"] or "[]") if "point_ids_json" in r.keys() else [],
                "mode": r["mode"] if "mode" in r.keys() else "direct",
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = int(self._conn.execute("SELECT COUNT(*) FROM test_cases").fetchone()[0])
            by_type = {
                r["case_type"]: int(r["n"])
                for r in self._conn.execute(
                    "SELECT case_type, COUNT(*) AS n FROM test_cases GROUP BY case_type"
                )
            }
            by_category = {
                r["test_category"]: int(r["n"])
                for r in self._conn.execute(
                    "SELECT test_category, COUNT(*) AS n FROM test_cases GROUP BY test_category"
                )
            }
            by_priority = {
                r["priority"]: int(r["n"])
                for r in self._conn.execute(
                    "SELECT priority, COUNT(*) AS n FROM test_cases GROUP BY priority"
                )
            }
            by_status = {
                r["status"]: int(r["n"])
                for r in self._conn.execute(
                    "SELECT status, COUNT(*) AS n FROM test_cases GROUP BY status"
                )
            }
            stale_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM test_cases WHERE stale = 1"
                ).fetchone()[0]
            )
            modules = int(
                self._conn.execute(
                    "SELECT COUNT(DISTINCT module) FROM test_cases WHERE module != ''"
                ).fetchone()[0]
            )
        return {
            "total": total,
            "by_type": by_type,
            "by_category": by_category,
            "by_priority": by_priority,
            "by_status": by_status,
            "stale_count": stale_count,
            "module_count": modules,
        }

    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_case(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        try:
            steps = json.loads(row["steps_json"] or "[]")
        except (json.JSONDecodeError, TypeError):
            steps = []
        try:
            requirement_refs = (
                json.loads(row["requirement_refs_json"] or "[]")
                if "requirement_refs_json" in keys
                else []
            )
        except (json.JSONDecodeError, TypeError):
            requirement_refs = []
        try:
            type_payload = (
                json.loads(row["type_payload"] or "{}") if "type_payload" in keys else {}
            )
        except (json.JSONDecodeError, TypeError):
            type_payload = {}
        return {
            "id": int(row["id"]),
            "case_key": row["case_key"],
            "title": row["title"],
            "module": row["module"],
            "case_type": row["case_type"],
            "test_category": row["test_category"] if "test_category" in keys else "functional",
            "priority": row["priority"],
            "design_method": row["design_method"],
            "preconditions": row["preconditions"],
            "steps": steps,
            "requirement_ref": row["requirement_ref"],
            "requirement_refs": requirement_refs,
            "type_payload": type_payload,
            "stale": bool(row["stale"]) if "stale" in keys else False,
            "source": row["source"],
            "source_ref": row["source_ref"],
            "status": row["status"],
            "batch_id": row["batch_id"],
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Source snapshots
    # ------------------------------------------------------------------
    @staticmethod
    def snapshot_hash(briefing_text: str) -> str:
        return hashlib.sha256(briefing_text.encode("utf-8")).hexdigest()

    def get_or_create_snapshot(
        self,
        briefing_text: str,
        *,
        source_index: list[dict[str, Any]] | None = None,
    ) -> int:
        """Deduplicated insert — the same source material reuses one snapshot
        (that's what makes "same requirement, re-extract" cheap)."""
        digest = self.snapshot_hash(briefing_text)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM source_snapshots WHERE content_hash = ?", (digest,)
            ).fetchone()
            if row:
                return int(row["id"])
            cursor = self._conn.execute(
                "INSERT INTO source_snapshots "
                "(content_hash, briefing_text, source_index_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    digest,
                    briefing_text,
                    json.dumps(source_index or [], ensure_ascii=False),
                    time.time(),
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_snapshot(self, snapshot_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM source_snapshots WHERE id = ?", (snapshot_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "id": int(row["id"]),
            "content_hash": row["content_hash"],
            "briefing_text": row["briefing_text"],
            "source_index": json.loads(row["source_index_json"] or "[]"),
            "created_at": float(row["created_at"]),
        }

    # ------------------------------------------------------------------
    # Analysis batches
    # ------------------------------------------------------------------
    def create_analysis_batch(
        self,
        batch_id: str,
        *,
        objective: str,
        source_kinds: list[str],
        config: dict[str, Any],
        source_snapshot_id: int | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO testcase_analysis_batches "
                "(id, objective, source_kinds, config_json, status, "
                " source_snapshot_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'running', ?, ?, ?)",
                (
                    batch_id,
                    objective,
                    json.dumps(source_kinds, ensure_ascii=False),
                    json.dumps(config, ensure_ascii=False),
                    source_snapshot_id,
                    now,
                    now,
                ),
            )
            self._conn.commit()

    def finish_analysis_batch(
        self,
        batch_id: str,
        *,
        status: str,
        scenario_map: list[dict[str, Any]] | None = None,
        exploration_trace: str = "",
        error: str = "",
        finish_text: str | None = None,
    ) -> None:
        if status not in ("points_ready", "consumed", "failed"):
            raise ValueError(f"invalid analysis batch status: {status}")
        # ``finish_text=None`` leaves the stored summary untouched — the
        # "consumed" flip after generation must not wipe it.
        set_clause = (
            "status = ?, scenario_map_json = ?, exploration_trace = ?, error = ?, updated_at = ?"
        )
        params: list[Any] = [
            status,
            json.dumps(scenario_map or [], ensure_ascii=False),
            exploration_trace,
            error,
            time.time(),
        ]
        if finish_text is not None:
            set_clause += ", finish_text = ?"
            params.append(finish_text)
        params.append(batch_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE testcase_analysis_batches SET {set_clause} WHERE id = ?",
                params,
            )
            self._conn.commit()

    def get_analysis_batch(self, batch_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM testcase_analysis_batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if not row:
                return None
            batch = self._row_to_analysis_batch(row)
            counts = self._conn.execute(
                "SELECT review_status, COUNT(*) AS n FROM test_points "
                "WHERE batch_id = ? GROUP BY review_status",
                (batch_id,),
            ).fetchall()
            attention = self._conn.execute(
                "SELECT COUNT(*) FROM test_points WHERE batch_id = ? AND needs_attention = 1",
                (batch_id,),
            ).fetchone()[0]
            stale = self._conn.execute(
                "SELECT COUNT(*) FROM test_points WHERE batch_id = ? AND stale = 1",
                (batch_id,),
            ).fetchone()[0]
            scenario_rows = self._conn.execute(
                "SELECT COALESCE(CAST(scenario_id AS TEXT), 'none') AS sid, COUNT(*) AS n "
                "FROM test_points WHERE batch_id = ? GROUP BY scenario_id",
                (batch_id,),
            ).fetchall()
        by_status = {r["review_status"]: int(r["n"]) for r in counts}
        batch["point_count"] = sum(by_status.values())
        batch["pending_count"] = by_status.get("pending", 0)
        batch["review_counts"] = by_status
        batch["needs_attention_count"] = int(attention)
        batch["stale_count"] = int(stale)
        batch["scenario_counts"] = {str(r["sid"]): int(r["n"]) for r in scenario_rows}
        return batch

    def list_analysis_batches(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM testcase_analysis_batches ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        batches = [self._row_to_analysis_batch(r) for r in rows]
        for batch in batches:
            summary = self.points_summary(batch["id"])
            batch.update(summary)
        return batches

    def points_summary(self, batch_id: str) -> dict[str, Any]:
        """Aggregate counts for one analysis batch (header chips)."""
        with self._lock:
            counts = self._conn.execute(
                "SELECT review_status, COUNT(*) AS n FROM test_points "
                "WHERE batch_id = ? GROUP BY review_status",
                (batch_id,),
            ).fetchall()
            attention = self._conn.execute(
                "SELECT COUNT(*) FROM test_points WHERE batch_id = ? AND needs_attention = 1",
                (batch_id,),
            ).fetchone()[0]
        by_status = {r["review_status"]: int(r["n"]) for r in counts}
        return {
            "point_count": sum(by_status.values()),
            "pending_count": by_status.get("pending", 0),
            "review_counts": by_status,
            "needs_attention_count": int(attention),
        }

    @staticmethod
    def _row_to_analysis_batch(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "objective": row["objective"],
            "source_kinds": json.loads(row["source_kinds"] or "[]"),
            "config": json.loads(row["config_json"] or "{}"),
            "scenario_map": json.loads(row["scenario_map_json"] or "[]"),
            "status": row["status"],
            "source_snapshot_id": row["source_snapshot_id"],
            "exploration_trace": row["exploration_trace"],
            "finish_text": row["finish_text"],
            "error": row["error"],
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Scenarios
    # ------------------------------------------------------------------
    def insert_scenarios(
        self, batch_id: str, scenarios: list[dict[str, Any]]
    ) -> dict[str, int]:
        """Insert the scenario map for one batch; returns ``{scenario_key: id}``."""
        now = time.time()
        key_to_id: dict[str, int] = {}
        with self._lock:
            for sort, scenario in enumerate(scenarios):
                key = str(scenario.get("scenario_key") or f"sc_{sort + 1}")
                cursor = self._conn.execute(
                    "INSERT OR REPLACE INTO test_scenarios "
                    "(batch_id, scenario_key, name, module, flow_kind, actors, "
                    " main_flow, edge_flows, sort, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        batch_id,
                        key,
                        str(scenario.get("name") or "").strip() or key,
                        str(scenario.get("module") or ""),
                        str(scenario.get("flow_kind") or "main"),
                        json.dumps(scenario.get("actors") or [], ensure_ascii=False),
                        str(scenario.get("main_flow") or ""),
                        json.dumps(scenario.get("edge_flows") or [], ensure_ascii=False),
                        sort,
                        now,
                    ),
                )
                row = self._conn.execute(
                    "SELECT id FROM test_scenarios WHERE batch_id = ? AND scenario_key = ?",
                    (batch_id, key),
                ).fetchone()
                key_to_id[key] = int(row["id"]) if row else int(cursor.lastrowid or 0)
            self._conn.commit()
        return key_to_id

    def list_scenarios(self, batch_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM test_scenarios WHERE batch_id = ? ORDER BY sort, id",
                (batch_id,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "batch_id": r["batch_id"],
                "scenario_key": r["scenario_key"],
                "name": r["name"],
                "module": r["module"],
                "flow_kind": r["flow_kind"],
                "actors": json.loads(r["actors"] or "[]"),
                "main_flow": r["main_flow"],
                "edge_flows": json.loads(r["edge_flows"] or "[]"),
                "sort": int(r["sort"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Test points
    # ------------------------------------------------------------------
    def insert_points(
        self,
        batch_id: str,
        points: list[dict[str, Any]],
        *,
        scenario_key_to_id: dict[str, int] | None = None,
        review_status: str = "pending",
    ) -> list[int]:
        """Persist extracted (and validated) test points for one batch."""
        if review_status not in POINT_REVIEW_STATUSES:
            review_status = "pending"
        now = time.time()
        ids: list[int] = []
        key_to_id = scenario_key_to_id or {}
        with self._lock:
            for index, point in enumerate(points):
                cursor = self._conn.execute(
                    """
                    INSERT INTO test_points (
                        batch_id, scenario_id, point_key, title, intent, module,
                        test_category, design_methods, priority_suggested,
                        type_payload, automation_candidate, source_quotes,
                        quote_status, confidence, needs_attention, attention_reasons,
                        dedup_group, review_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        key_to_id.get(str(point.get("scenario_key") or "")),
                        str(point.get("point_key") or f"tp_{index + 1}"),
                        str(point.get("title") or "").strip() or "(untitled)",
                        str(point.get("intent") or ""),
                        str(point.get("module") or ""),
                        str(point.get("test_category") or "functional"),
                        json.dumps(point.get("design_methods") or [], ensure_ascii=False),
                        str(point.get("priority_suggested") or "P1"),
                        json.dumps(point.get("type_payload") or {}, ensure_ascii=False),
                        json.dumps(
                            point.get("automation_candidate") or {}, ensure_ascii=False
                        ),
                        json.dumps(point.get("source_quotes") or [], ensure_ascii=False),
                        str(point.get("quote_status") or "unverified"),
                        float(point.get("confidence") or 0.5),
                        1 if point.get("needs_attention") else 0,
                        json.dumps(point.get("attention_reasons") or [], ensure_ascii=False),
                        point.get("dedup_group"),
                        review_status,
                        now,
                        now,
                    ),
                )
                ids.append(int(cursor.lastrowid))
            self._conn.commit()
        return ids

    def list_points(
        self,
        *,
        batch_id: str,
        review_status: str = "",
        test_category: str = "",
        needs_attention: bool = False,
        attention_reason: str = "",
        scenario_id: int | None = None,
        query: str = "",
        expert_verdict: str = "",
        expert_disagrees: bool = False,
        limit: int = 500,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["batch_id = ?"]
        params: list[Any] = [batch_id]
        if review_status:
            where.append("review_status = ?")
            params.append(review_status)
        if test_category:
            where.append("test_category = ?")
            params.append(test_category)
        if needs_attention:
            where.append("needs_attention = 1")
        if attention_reason:
            where.append("attention_reasons LIKE ?")
            params.append(f'%"{attention_reason}"%')
        if scenario_id is not None:
            where.append("scenario_id = ?")
            params.append(int(scenario_id))
        if query:
            where.append("(title LIKE ? OR intent LIKE ?)")
            like = f"%{query}%"
            params.extend([like, like])
        # Expert-verdict filters match substrings of our own json.dumps output
        # (single writer, default separators) — deterministic, but brittle if
        # the serialization ever changes.
        if expert_verdict in ("approve", "reject", "uncertain"):
            where.append("ai_review_json LIKE ?")
            params.append(f'%"verdict": "{expert_verdict}"%')
        elif expert_verdict == "none":
            where.append("ai_review_json IS NULL")
        if expert_disagrees:
            where.append(
                "((ai_review_json LIKE '%\"verdict\": \"reject\"%' AND review_status IN "
                "('approved','edited','added_manual','auto_approved')) OR "
                "(ai_review_json LIKE '%\"verdict\": \"approve\"%' AND review_status = 'rejected'))"
            )
        clause = f"WHERE {' AND '.join(where)}"
        with self._lock:
            total = int(
                self._conn.execute(
                    f"SELECT COUNT(*) FROM test_points {clause}", params
                ).fetchone()[0]
            )
            rows = self._conn.execute(
                f"SELECT * FROM test_points {clause} "
                "ORDER BY needs_attention DESC, id ASC LIMIT ? OFFSET ?",
                [*params, max(1, min(limit, 1000)), max(0, offset)],
            ).fetchall()
        return [self._row_to_point(r) for r in rows], total

    def get_point(self, point_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM test_points WHERE id = ?", (point_id,)
            ).fetchone()
        return self._row_to_point(row) if row else None

    def get_points(self, point_ids: list[int]) -> list[dict[str, Any]]:
        if not point_ids:
            return []
        placeholders = ",".join("?" for _ in point_ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM test_points WHERE id IN ({placeholders}) ORDER BY id",
                [int(i) for i in point_ids],
            ).fetchall()
        return [self._row_to_point(r) for r in rows]

    def update_point(
        self,
        point_id: int,
        fields: dict[str, Any],
        *,
        mark_edited: bool = True,
    ) -> bool:
        """Edit a point's content fields. Content edits flip the review state
        to ``edited`` and snapshot the agent's original into ``origin_json``
        (first edit only) so the UI can diff human vs. agent."""
        allowed = {
            "title",
            "intent",
            "module",
            "test_category",
            "priority_suggested",
            "scenario_id",
            "review_comment",
        }
        json_fields = {"design_methods", "type_payload", "source_quotes"}
        assignments: list[str] = []
        params: list[Any] = []
        content_changed = False
        for key, value in fields.items():
            if key in allowed:
                assignments.append(f"{key} = ?")
                params.append(str(value) if value is not None else None)
                if key != "review_comment":
                    content_changed = True
            elif key in json_fields:
                assignments.append(f"{key} = ?")
                params.append(json.dumps(value or ([] if key != "type_payload" else {}), ensure_ascii=False))
                content_changed = True
        if not assignments:
            return False
        with self._lock:
            if content_changed and mark_edited:
                row = self._conn.execute(
                    "SELECT origin_json FROM test_points WHERE id = ?", (point_id,)
                ).fetchone()
                if row and not row["origin_json"]:
                    original = self.get_point(point_id)
                    if original:
                        original.pop("origin", None)
                        assignments.append("origin_json = ?")
                        params.append(json.dumps(original, ensure_ascii=False))
                assignments.append("review_status = 'edited'")
                # 人工补录的引文视为人工确认,不再标记"未验证"
                if "source_quotes" in fields:
                    assignments.append("quote_status = 'manual'")
                    assignments.append("needs_attention = 0")
            assignments.append("version = version + 1")
            assignments.append("updated_at = ?")
            params.append(time.time())
            params.append(point_id)
            cursor = self._conn.execute(
                f"UPDATE test_points SET {', '.join(assignments)} WHERE id = ?", params
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def review_points(self, ids: list[int], action: str, comment: str = "") -> int:
        """Bulk approve / reject. ``approved`` also releases ``edited`` and
        ``auto_approved`` points into the target state."""
        target = {"approve": "approved", "reject": "rejected"}.get(action)
        if target is None or not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE test_points SET review_status = ?, review_comment = ?, "
                f"updated_at = ?, version = version + 1 WHERE id IN ({placeholders})",
                [target, comment, time.time(), *[int(i) for i in ids]],
            )
            self._conn.commit()
        return cursor.rowcount

    def set_ai_review(self, point_id: int, review: dict[str, Any] | None) -> bool:
        """Write or clear the expert suggestion on one point.

        Expert verdicts are advisory only: this never touches
        ``review_status``, so the human gate (``POINT_GENERATABLE_STATUSES``)
        stays authoritative. Pass ``None`` to clear.
        """
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE test_points SET ai_review_json = ?, updated_at = ?, "
                "version = version + 1 WHERE id = ?",
                (
                    json.dumps(review, ensure_ascii=False) if review else None,
                    time.time(),
                    int(point_id),
                ),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def create_manual_point(self, batch_id: str, fields: dict[str, Any]) -> int:
        """Human-authored point; born approved-equivalent (``added_manual``)."""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM test_points WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            point_key = f"tp_m{int(row['n']) + 1}"
            quotes = fields.get("source_quotes") or []
            cursor = self._conn.execute(
                """
                INSERT INTO test_points (
                    batch_id, scenario_id, point_key, title, intent, module,
                    test_category, design_methods, priority_suggested,
                    type_payload, source_quotes, quote_status, confidence,
                    review_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'added_manual', ?, ?)
                """,
                (
                    batch_id,
                    fields.get("scenario_id"),
                    point_key,
                    str(fields.get("title") or "").strip() or "(untitled)",
                    str(fields.get("intent") or ""),
                    str(fields.get("module") or ""),
                    str(fields.get("test_category") or "functional"),
                    json.dumps(fields.get("design_methods") or [], ensure_ascii=False),
                    str(fields.get("priority_suggested") or "P1"),
                    json.dumps(fields.get("type_payload") or {}, ensure_ascii=False),
                    json.dumps(quotes, ensure_ascii=False),
                    "manual" if quotes else "unverified",
                    1.0,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def move_points(self, ids: list[int], scenario_id: int | None) -> int:
        # Bulk-assign points to a scenario; None moves them to the
        # cross-cutting bucket.
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE test_points SET scenario_id = ?, updated_at = ?, "
                f"version = version + 1 WHERE id IN ({placeholders})",
                [scenario_id, time.time(), *[int(i) for i in ids]],
            )
            self._conn.commit()
        return cursor.rowcount

    def delete_points(self, ids: list[int]) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        int_ids = [int(i) for i in ids]
        with self._lock:
            self._conn.execute(
                f"DELETE FROM case_test_point WHERE point_id IN ({placeholders})", int_ids
            )
            cursor = self._conn.execute(
                f"DELETE FROM test_points WHERE id IN ({placeholders})", int_ids
            )
            self._conn.commit()
        return cursor.rowcount

    def clear_points(self, batch_id: str) -> int:
        """Delete every test point of one analysis batch (links included;
        cases keep their content and lose only the point linkage)."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM case_test_point WHERE point_id IN "
                "(SELECT id FROM test_points WHERE batch_id = ?)",
                (batch_id,),
            )
            cursor = self._conn.execute(
                "DELETE FROM test_points WHERE batch_id = ?", (batch_id,)
            )
            self._conn.commit()
        return cursor.rowcount

    def delete_analysis_batch(self, batch_id: str) -> bool:
        """Delete an analysis batch together with its scenarios, test
        points and point↔case links. Generated cases are kept (their
        requirement_refs were already copied onto the case rows); source
        snapshots are shared across batches and left untouched."""
        with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM testcase_analysis_batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if not exists:
                return False
            self._conn.execute(
                "DELETE FROM case_test_point WHERE point_id IN "
                "(SELECT id FROM test_points WHERE batch_id = ?)",
                (batch_id,),
            )
            self._conn.execute(
                "DELETE FROM test_points WHERE batch_id = ?", (batch_id,)
            )
            self._conn.execute(
                "DELETE FROM test_scenarios WHERE batch_id = ?", (batch_id,)
            )
            self._conn.execute(
                "DELETE FROM testcase_analysis_batches WHERE id = ?", (batch_id,)
            )
            self._conn.commit()
        return True

    def delete_scenario(self, scenario_id: int) -> bool:
        """Delete a scenario; its test points are unlinked (scenario_id →
        NULL, they show under 跨场景/整体) rather than deleted — removing a
        grouping must never destroy reviewed content."""
        with self._lock:
            self._conn.execute(
                "UPDATE test_points SET scenario_id = NULL, updated_at = ? "
                "WHERE scenario_id = ?",
                (time.time(), scenario_id),
            )
            cursor = self._conn.execute(
                "DELETE FROM test_scenarios WHERE id = ?", (scenario_id,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_point(row: sqlite3.Row) -> dict[str, Any]:
        def _load(name: str, fallback: Any) -> Any:
            try:
                return json.loads(row[name] or json.dumps(fallback))
            except (json.JSONDecodeError, TypeError):
                return fallback

        point = {
            "id": int(row["id"]),
            "batch_id": row["batch_id"],
            "scenario_id": row["scenario_id"],
            "point_key": row["point_key"],
            "title": row["title"],
            "intent": row["intent"],
            "module": row["module"],
            "test_category": row["test_category"],
            "design_methods": _load("design_methods", []),
            "priority_suggested": row["priority_suggested"],
            "type_payload": _load("type_payload", {}),
            "automation_candidate": _load("automation_candidate", {}),
            "source_quotes": _load("source_quotes", []),
            "quote_status": row["quote_status"],
            "confidence": float(row["confidence"]),
            "needs_attention": bool(row["needs_attention"]),
            "attention_reasons": _load("attention_reasons", []),
            "dedup_group": row["dedup_group"],
            "review_status": row["review_status"],
            "review_comment": row["review_comment"],
            "stale": bool(row["stale"]),
            "version": int(row["version"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        origin_raw = row["origin_json"]
        if origin_raw:
            try:
                point["origin"] = json.loads(origin_raw)
            except (json.JSONDecodeError, TypeError):
                point["origin"] = None
        ai_review_raw = row["ai_review_json"] if "ai_review_json" in row.keys() else None
        if ai_review_raw:
            try:
                point["ai_review"] = json.loads(ai_review_raw)
            except (json.JSONDecodeError, TypeError):
                point["ai_review"] = None
        else:
            point["ai_review"] = None
        return point

    # ------------------------------------------------------------------
    # Case ↔ point links
    # ------------------------------------------------------------------
    def list_cases_for_point(self, point_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.* FROM test_cases c "
                "JOIN case_test_point ctp ON ctp.case_id = c.id "
                "WHERE ctp.point_id = ? ORDER BY c.id",
                (point_id,),
            ).fetchall()
        return [self._row_to_case(r) for r in rows]

    def point_ids_for_cases(self, case_ids: list[int]) -> dict[int, list[int]]:
        if not case_ids:
            return {}
        placeholders = ",".join("?" for _ in case_ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT case_id, point_id FROM case_test_point "
                f"WHERE case_id IN ({placeholders})",
                [int(i) for i in case_ids],
            ).fetchall()
        mapping: dict[int, list[int]] = {}
        for r in rows:
            mapping.setdefault(int(r["case_id"]), []).append(int(r["point_id"]))
        return mapping

    # ------------------------------------------------------------------
    # Coverage matrix + automation export
    # ------------------------------------------------------------------
    def coverage_matrix(self, batch_id: str) -> dict[str, Any]:
        """Scenario × test_category counts for one analysis batch."""
        with self._lock:
            scenario_rows = self._conn.execute(
                "SELECT id, name, module FROM test_scenarios WHERE batch_id = ? "
                "ORDER BY sort, id",
                (batch_id,),
            ).fetchall()
            point_rows = self._conn.execute(
                "SELECT scenario_id, test_category, COUNT(*) AS n FROM test_points "
                "WHERE batch_id = ? AND review_status != 'rejected' "
                "GROUP BY scenario_id, test_category",
                (batch_id,),
            ).fetchall()
        cells: dict[str, dict[str, int]] = {}
        for r in point_rows:
            key = str(r["scenario_id"] if r["scenario_id"] is not None else "none")
            cells.setdefault(key, {})[r["test_category"]] = int(r["n"])
        from deeptutor.agents.testcase.models import VALID_TEST_CATEGORIES

        # A category counts as "in scope" only when the batch has at least
        # one non-rejected point in it — flagging 性能/安全/界面 gaps for a
        # login-only functional analysis is noise, not signal.
        in_scope: set[str] = set()
        for row_cells in cells.values():
            in_scope.update(row_cells.keys())
        categories_in_scope = [c for c in sorted(VALID_TEST_CATEGORIES) if c in in_scope]

        gaps: list[dict[str, Any]] = []
        matrix: list[dict[str, Any]] = []
        for s in scenario_rows:
            row_cells = cells.get(str(int(s["id"])), {})
            matrix.append(
                {
                    "scenario_id": int(s["id"]),
                    "scenario_name": s["name"],
                    "module": s["module"],
                    "cells": row_cells,
                }
            )
            for category in categories_in_scope:
                if row_cells.get(category, 0) == 0:
                    gaps.append(
                        {
                            "scenario_id": int(s["id"]),
                            "scenario_name": s["name"],
                            "test_category": category,
                        }
                    )
        unscoped = cells.get("none")
        return {
            "matrix": matrix,
            "unscoped": unscoped or {},
            "gaps": gaps,
            "categories_in_scope": categories_in_scope,
        }

    def export_automation(
        self,
        *,
        test_category: str = "",
        status: str = "adopted",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Channel-grouped case export for downstream automation consumers
        (Playwright specs, API suites, perf/security harnesses)."""
        rows, _ = self.list_cases(
            test_category=test_category, status=status, limit=limit
        )
        point_map = self.point_ids_for_cases(
            [int(c["id"]) for c in rows if c.get("id") is not None]
        )
        export: list[dict[str, Any]] = []
        for case in rows:
            export.append(
                {
                    "id": case["id"],
                    "title": case["title"],
                    "module": case["module"],
                    "test_category": case["test_category"],
                    "priority": case["priority"],
                    "preconditions": case["preconditions"],
                    "steps": case["steps"],
                    "type_payload": case["type_payload"],
                    "requirement_refs": case["requirement_refs"],
                    "point_ids": point_map.get(int(case["id"]), []),
                }
            )
        return export

    # ------------------------------------------------------------------
    # Stale propagation (requirement changed → quotes no longer match)
    # ------------------------------------------------------------------
    def mark_points_stale(self, point_ids: list[int], stale: bool = True) -> int:
        if not point_ids:
            return 0
        placeholders = ",".join("?" for _ in point_ids)
        int_ids = [int(i) for i in point_ids]
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE test_points SET stale = ?, updated_at = ? "
                f"WHERE id IN ({placeholders})",
                [1 if stale else 0, time.time(), *int_ids],
            )
            self._conn.execute(
                f"UPDATE test_cases SET stale = ?, updated_at = ? WHERE id IN ("
                f"SELECT case_id FROM case_test_point WHERE point_id IN ({placeholders}))",
                [1 if stale else 0, time.time(), *int_ids],
            )
            self._conn.commit()
        return cursor.rowcount


_store: TestCaseStore | None = None
_store_lock = threading.Lock()


def get_testcase_store() -> TestCaseStore:
    """Process-wide singleton, resolved against the *current* PathService.

    Multi-user deployments swap the PathService per request, so the singleton
    only caches the instance when the backing path has not changed.
    """
    global _store
    db_path = get_path_service().get_user_root() / "testcase" / "test_cases.db"
    with _store_lock:
        if _store is None or _store.db_path != db_path:
            _store = TestCaseStore(db_path)
        return _store


def reset_testcase_store() -> None:
    """Drop the cached singleton (tests / user switch)."""
    global _store
    with _store_lock:
        _store = None
