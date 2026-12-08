"""SQLite access layer with the same surface as zhice-api's PostgreSQL layer.

The ported modules keep calling ``db.execute(sql, params).fetchone()`` with ``?``
placeholders. This module translates the handful of PostgreSQL-only constructs
they use into SQLite equivalents:

- ``?::jsonb`` / ``::int`` casts are dropped (JSON is stored as TEXT).
- ``col || ?`` on JSON columns becomes ``jmerge(col, ?)`` (PostgreSQL ``jsonb ||``).
- ``a @> ?`` / ``a <@ ?`` become ``jcontains(...)`` (PostgreSQL containment).
- ``col->>'key'`` becomes ``jtext(col, 'key')`` (text result like PostgreSQL).
- ``FOR UPDATE`` is dropped (writes are serialised by ``BEGIN IMMEDIATE``).
- ``ILIKE`` becomes ``LIKE`` (ASCII case-insensitive in SQLite).

JSON columns (the ones that are ``jsonb`` in the original schema) are decoded
on read; dict / list parameters are encoded on write; bools are written as 0/1.
Each thread has its own connection in autocommit mode; ``with db.tx():`` opens
an immediate transaction on the current thread's connection.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import sqlite3
import threading
from typing import Any, Iterable, Optional

log = logging.getLogger("deeptutor.appauto")

JSON_COLS = {
    "accept_kinds", "args", "capabilities", "changes", "cmds", "detail", "device", "doctor", "evidence", "ext", "external",
    "facets", "flaky_policy", "gate", "info", "labels", "machine", "manifest", "meta", "notify", "options", "origin",
    "result", "scopes", "selector", "stats", "tags", "tool", "totals", "value", "variables",
}
SCHEMA_VERSION = 1


def _conv_json(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")


# Columns declared JSONTEXT (TEXT affinity) are decoded by declared type, which also covers
# aliases such as ``n.info AS n_info``; the name-based fallback covers expressions.
sqlite3.register_converter("JSONTEXT", _conv_json)


class Row(dict):
    """Row addressable by column name or by position."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return dict.__getitem__(self, key)


def _decode(name: str, value: Any) -> Any:
    if name in JSON_COLS and isinstance(value, str) and (value[:1] in ("{", "[", '"') or value in ("null", "true", "false")):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


class Result:
    def __init__(self, rows: list[Row], rowcount: int):
        self._rows, self.rowcount = rows, rowcount

    def fetchone(self) -> Optional[Row]:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Row]:
        return self._rows

    def __iter__(self):
        return iter(self._rows)


_sql_cache: dict[str, str] = {}
_RE_CAST = re.compile(r"::(jsonb|json|int|integer|bigint|text)\b")
_RE_MERGE = re.compile(r"\b([a-z_]+(?:\.[a-z_]+)?)\s*\|\|\s*\?")
_RE_CONTAINS = re.compile(r"\b([a-z_0-9]+(?:\.[a-z_]+)?)\s*@>\s*\?")
_RE_CONTAINED = re.compile(r"\b([a-z_0-9]+(?:\.[a-z_]+)?)\s*<@\s*\?")
_RE_JTEXT = re.compile(r"\b([a-z_0-9]+(?:\.[a-z_]+)?)->>'([A-Za-z0-9_]+)'")


def translate(sql: str) -> str:
    out = _sql_cache.get(sql)
    if out is not None:
        return out
    out = _RE_CAST.sub("", sql)
    out = _RE_JTEXT.sub(lambda m: f"jtext({m.group(1)}, '{m.group(2)}')", out)
    out = _RE_MERGE.sub(lambda m: f"jmerge({m.group(1)}, ?)" if m.group(1).split(".")[-1] in JSON_COLS else m.group(0), out)
    out = _RE_CONTAINS.sub(lambda m: f"jcontains({m.group(1)}, ?)", out)
    out = _RE_CONTAINED.sub(lambda m: f"jcontains(?, {m.group(1)})", out)
    out = re.sub(r"\s+FOR UPDATE( SKIP LOCKED)?", "", out)
    out = re.sub(r"\bILIKE\b", "LIKE", out)
    if len(_sql_cache) < 4000:
        _sql_cache[sql] = out
    return out


def _p(params: Iterable[Any]) -> tuple:
    out = []
    for v in params:
        if isinstance(v, bool):
            v = int(v)
        elif isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        out.append(v)
    return tuple(out)


def _load(v):
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        v = v.decode()
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _jmerge(a, b):
    """PostgreSQL ``jsonb || jsonb``: objects merge shallowly, arrays concatenate."""
    x, y = _load(a), _load(b)
    if isinstance(x, dict) and isinstance(y, dict):
        return json.dumps({**x, **y}, ensure_ascii=False)
    if x is None:
        return json.dumps(y, ensure_ascii=False)
    xs = x if isinstance(x, list) else [x]
    ys = y if isinstance(y, list) else [y]
    return json.dumps(xs + ys, ensure_ascii=False)


def _contains(a, b) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return all(k in a and _contains(a[k], v) for k, v in b.items())
    if isinstance(a, list) and isinstance(b, list):
        return all(any(_contains(x, y) for x in a) for y in b)
    if isinstance(a, list) and not isinstance(b, (list, dict)):
        return b in a
    return a == b


def _jcontains(a, b) -> int:
    return 1 if _contains(_load(a), _load(b)) else 0


def _jtext(a, key):
    x = _load(a)
    if not isinstance(x, dict) or key not in x or x[key] is None:
        return None
    v = x[key]
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False)


class Database:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False, detect_types=sqlite3.PARSE_DECLTYPES)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.create_function("jmerge", 2, _jmerge, deterministic=True)
            conn.create_function("jcontains", 2, _jcontains, deterministic=True)
            conn.create_function("jtext", 2, _jtext, deterministic=True)
            self._local.conn = conn
            self._local.depth = 0
        return conn

    def open(self, wait: float = 0):
        self._connect()

    def close(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
            self._local.conn = None

    def _run(self, sql: str, params: tuple) -> sqlite3.Cursor:
        conn = self._connect()
        q = translate(sql)
        try:
            return conn.execute(q, params)
        except sqlite3.Error as exc:
            log.debug("appauto sql failed: %s | %s", q, exc)
            raise

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Result:
        cur = self._run(sql, _p(params))
        if cur.description:
            names = [c[0] for c in cur.description]
            rows = [Row((n, _decode(n, v)) for n, v in zip(names, r)) for r in cur.fetchall()]
        else:
            rows = []
        return Result(rows, cur.rowcount)

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> None:
        data = [_p(p) for p in seq]
        if data:
            self._connect().executemany(translate(sql), data)

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return list(self.execute(sql, params).fetchall())

    def row(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
        return self.execute(sql, params).fetchone()

    @contextlib.contextmanager
    def tx(self):
        """Immediate transaction on this thread's connection (nested calls join the outer one)."""
        conn = self._connect()
        if self._local.depth:
            self._local.depth += 1
            try:
                yield
            finally:
                self._local.depth -= 1
            return
        self._local.depth = 1
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
        finally:
            self._local.depth = 0

    def migrate(self, schema_file: str) -> list[str]:
        conn = self._connect()
        cur = conn.execute("PRAGMA user_version").fetchone()[0]
        if cur >= SCHEMA_VERSION:
            return []
        with open(schema_file, encoding="utf-8") as fh:
            conn.executescript(fh.read())
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        return ["schema.sql"]

    def schema_version(self) -> str:
        return str(self._connect().execute("PRAGMA user_version").fetchone()[0])
