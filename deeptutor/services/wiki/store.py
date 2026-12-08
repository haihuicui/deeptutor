"""Persistence for the LLM-Wiki subsystem.

Standalone SQLite store under the user's data root (same per-user isolation
pattern as the test-case store — see ``services.testcase.store``).

Tables
------
wiki_spaces     — one row per wiki space (a themed collection of pages)
wiki_documents  — raw documents imported into a space (the digest input)
wiki_pages      — LLM-written (or hand-edited) structured wiki pages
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
import uuid

from deeptutor.services.path_service import get_path_service

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wiki_spaces (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    language    TEXT NOT NULL DEFAULT 'zh',
    status      TEXT NOT NULL DEFAULT 'empty',   -- empty / building / ready / failed
    error       TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS wiki_documents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id     TEXT NOT NULL,
    filename     TEXT NOT NULL,
    mime_type    TEXT NOT NULL DEFAULT '',
    content_text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    char_count   INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wiki_docs_space ON wiki_documents(space_id);

CREATE TABLE IF NOT EXISTS wiki_pages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id     TEXT NOT NULL,
    page_key     TEXT NOT NULL,
    title        TEXT NOT NULL,
    page_kind    TEXT NOT NULL DEFAULT 'module',
    content_md   TEXT NOT NULL DEFAULT '',
    source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    sort         INTEGER NOT NULL DEFAULT 0,
    version      INTEGER NOT NULL DEFAULT 1,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    UNIQUE(space_id, page_key)
);
CREATE INDEX IF NOT EXISTS idx_wiki_pages_space ON wiki_pages(space_id, sort);
"""

SPACE_STATUSES = ("empty", "building", "ready", "failed")
PAGE_KINDS = ("overview", "module", "rule", "glossary", "scenario")


class WikiStore:
    """Thread-safe SQLite store for wiki spaces, documents, and pages."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------
    # Spaces
    # ------------------------------------------------------------------
    def create_space(self, name: str, description: str = "", language: str = "zh") -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("space name is required")
        now = time.time()
        space_id = f"wiki_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._conn.execute(
                "INSERT INTO wiki_spaces (id, name, description, language, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'empty', ?, ?)",
                (space_id, name, description, language, now, now),
            )
            self._conn.commit()
        return self.get_space(space_id)  # type: ignore[return-value]

    def get_space(self, space_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM wiki_spaces WHERE id = ?", (space_id,)
            ).fetchone()
            if not row:
                return None
            space = self._row_to_space(row)
            space["document_count"] = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM wiki_documents WHERE space_id = ?", (space_id,)
                ).fetchone()[0]
            )
            space["page_count"] = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM wiki_pages WHERE space_id = ?", (space_id,)
                ).fetchone()[0]
            )
        return space

    def find_space(self, id_or_name: str) -> dict[str, Any] | None:
        """Look up a space by id first, then by exact name (source payloads
        may carry either)."""
        key = (id_or_name or "").strip()
        if not key:
            return None
        space = self.get_space(key)
        if space:
            return space
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM wiki_spaces WHERE name = ? ORDER BY updated_at DESC LIMIT 1",
                (key,),
            ).fetchone()
        return self.get_space(str(row["id"])) if row else None

    def list_spaces(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM wiki_spaces ORDER BY updated_at DESC"
            ).fetchall()
        spaces = []
        for row in rows:
            space = self._row_to_space(row)
            detail = self.get_space(space["id"])
            spaces.append(detail if detail else space)
        return spaces

    def set_space_status(self, space_id: str, status: str, error: str = "") -> None:
        if status not in SPACE_STATUSES:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE wiki_spaces SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, time.time(), space_id),
            )
            self._conn.commit()

    def delete_space(self, space_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM wiki_pages WHERE space_id = ?", (space_id,))
            self._conn.execute("DELETE FROM wiki_documents WHERE space_id = ?", (space_id,))
            cursor = self._conn.execute("DELETE FROM wiki_spaces WHERE id = ?", (space_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_space(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "language": row["language"],
            "status": row["status"],
            "error": row["error"],
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------
    def add_document(
        self,
        space_id: str,
        *,
        filename: str,
        content_text: str,
        mime_type: str = "",
    ) -> int | None:
        """Insert one source document; identical content (per space) is a
        no-op returning the existing row id."""
        filename = (filename or "").strip() or "untitled"
        text = content_text or ""
        digest = hashlib.sha256(f"{space_id}:{filename}:{text}".encode("utf-8")).hexdigest()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM wiki_documents WHERE content_hash = ?", (digest,)
            ).fetchone()
            if existing:
                return None
            cursor = self._conn.execute(
                "INSERT INTO wiki_documents "
                "(space_id, filename, mime_type, content_text, content_hash, char_count, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (space_id, filename, mime_type, text, digest, len(text), time.time()),
            )
            self._conn.execute(
                "UPDATE wiki_spaces SET updated_at = ? WHERE id = ?",
                (time.time(), space_id),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def list_documents(self, space_id: str, *, include_text: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM wiki_documents WHERE space_id = ? ORDER BY id", (space_id,)
            ).fetchall()
        docs = []
        for r in rows:
            doc = {
                "id": int(r["id"]),
                "space_id": r["space_id"],
                "filename": r["filename"],
                "mime_type": r["mime_type"],
                "char_count": int(r["char_count"]),
                "created_at": float(r["created_at"]),
            }
            if include_text:
                doc["content_text"] = r["content_text"]
            docs.append(doc)
        return docs

    def delete_document(self, document_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM wiki_documents WHERE id = ?", (document_id,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    def upsert_page(
        self,
        space_id: str,
        *,
        page_key: str,
        title: str,
        page_kind: str = "module",
        content_md: str = "",
        source_doc_ids: list[int] | None = None,
        sort: int = 0,
        bump_version: bool = True,
    ) -> int:
        kind = page_kind if page_kind in PAGE_KINDS else "module"
        now = time.time()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, content_md FROM wiki_pages WHERE space_id = ? AND page_key = ?",
                (space_id, page_key),
            ).fetchone()
            if existing:
                changed = existing["content_md"] != content_md
                self._conn.execute(
                    "UPDATE wiki_pages SET title = ?, page_kind = ?, content_md = ?, "
                    "source_doc_ids_json = ?, sort = ?, updated_at = ?"
                    + (", version = version + 1" if (changed and bump_version) else "")
                    + " WHERE id = ?",
                    (
                        title,
                        kind,
                        content_md,
                        json.dumps(source_doc_ids or [], ensure_ascii=False),
                        sort,
                        now,
                        int(existing["id"]),
                    ),
                )
                page_id = int(existing["id"])
            else:
                cursor = self._conn.execute(
                    "INSERT INTO wiki_pages "
                    "(space_id, page_key, title, page_kind, content_md, "
                    " source_doc_ids_json, sort, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        space_id,
                        page_key,
                        title,
                        kind,
                        content_md,
                        json.dumps(source_doc_ids or [], ensure_ascii=False),
                        sort,
                        now,
                        now,
                    ),
                )
                page_id = int(cursor.lastrowid)
            self._conn.commit()
        return page_id

    def list_pages(self, space_id: str, *, include_content: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM wiki_pages WHERE space_id = ? ORDER BY sort, id", (space_id,)
            ).fetchall()
        pages = []
        for r in rows:
            page = self._row_to_page(r)
            if not include_content:
                page.pop("content_md", None)
            pages.append(page)
        return pages

    def get_page(self, page_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM wiki_pages WHERE id = ?", (page_id,)
            ).fetchone()
        return self._row_to_page(row) if row else None

    def delete_page(self, page_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM wiki_pages WHERE id = ?", (page_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_pages_not_in(self, space_id: str, keep_keys: list[str]) -> int:
        """Drop pages the latest digest no longer produces (stale pages from
        an older document set)."""
        with self._lock:
            if not keep_keys:
                cursor = self._conn.execute(
                    "DELETE FROM wiki_pages WHERE space_id = ?", (space_id,)
                )
            else:
                placeholders = ",".join("?" for _ in keep_keys)
                cursor = self._conn.execute(
                    f"DELETE FROM wiki_pages WHERE space_id = ? AND page_key NOT IN ({placeholders})",
                    [space_id, *keep_keys],
                )
            self._conn.commit()
        return cursor.rowcount

    @staticmethod
    def _row_to_page(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "space_id": row["space_id"],
            "page_key": row["page_key"],
            "title": row["title"],
            "page_kind": row["page_kind"],
            "content_md": row["content_md"],
            "source_doc_ids": json.loads(row["source_doc_ids_json"] or "[]"),
            "sort": int(row["sort"]),
            "version": int(row["version"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Briefing rendering (test-design source)
    # ------------------------------------------------------------------
    def render_briefing(self, space_id: str, *, max_chars: int = 24_000) -> str:
        """Render the space's pages as a prompt-ready markdown block — the
        ``llm_wiki`` generation source for the test-design pipeline."""
        space = self.get_space(space_id)
        if not space:
            return ""
        pages = self.list_pages(space_id)
        if not pages:
            return ""
        parts = [f"## LLM Wiki：{space['name']}"]
        if space["description"]:
            parts.append(f"> {space['description']}")
        used = len("\n".join(parts))
        for page in pages:
            block = f"\n\n### [{page['page_kind']}] {page['title']}\n\n{page['content_md']}"
            if used + len(block) > max_chars:
                remaining = max_chars - used
                if remaining > 400:
                    parts.append(block[:remaining] + "\n\n…(截断)")
                break
            parts.append(block)
            used += len(block)
        return "".join(parts)


_store: WikiStore | None = None
_store_lock = threading.Lock()


def get_wiki_store() -> WikiStore:
    """Process-wide singleton, resolved against the *current* PathService
    (same caching contract as the test-case store)."""
    global _store
    db_path = get_path_service().get_user_root() / "wiki" / "wiki.db"
    with _store_lock:
        if _store is None or _store.db_path != db_path:
            _store = WikiStore(db_path)
        return _store


def reset_wiki_store() -> None:
    """Drop the cached singleton (tests / user switch)."""
    global _store
    with _store_lock:
        _store = None
