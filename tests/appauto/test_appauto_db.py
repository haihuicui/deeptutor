"""SQLite 访问层：把移植过来的 PostgreSQL 写法翻译成 SQLite（jsonb 合并、包含、->>、类型转换、事务）。"""
import threading

import pytest

from deeptutor.services.appauto import db as dbm

SCHEMA = """
CREATE TABLE t(id TEXT PRIMARY KEY, info JSONTEXT NOT NULL DEFAULT '{}', labels JSONTEXT NOT NULL DEFAULT '[]', name TEXT NOT NULL DEFAULT '', n INTEGER NOT NULL DEFAULT 0);
"""


@pytest.fixture()
def db(tmp_path):
    d = dbm.Database(str(tmp_path / "x.db"))
    (tmp_path / "s.sql").write_text(SCHEMA)
    assert d.migrate(str(tmp_path / "s.sql")) == ["schema.sql"]
    assert d.migrate(str(tmp_path / "s.sql")) == []                         # 已经是最新版本：不再执行
    yield d
    d.close()


def test_translate():
    t = dbm.translate
    assert t("UPDATE t SET info = info || ?::jsonb WHERE id=?") == "UPDATE t SET info = jmerge(info, ?) WHERE id=?"
    assert t("SELECT a || ? FROM t") == "SELECT a || ? FROM t"                # 不是 JSON 列：字符串拼接保持原样
    assert t("SELECT * FROM t WHERE labels @> ? AND x.labels <@ ?") == "SELECT * FROM t WHERE jcontains(labels, ?) AND jcontains(?, x.labels)"
    assert t("SELECT info->>'step' FROM t WHERE n::int > 1 FOR UPDATE SKIP LOCKED") == "SELECT jtext(info, 'step') FROM t WHERE n > 1"
    assert t("SELECT * FROM t WHERE name ILIKE ?") == "SELECT * FROM t WHERE name LIKE ?"


def test_json_round_trip_and_operators(db):
    db.execute("INSERT INTO t(id, info, labels, name) VALUES(?,?,?,?)", ("a", {"x": 1, "deep": {"k": [1, 2]}}, ["web", "mobile"], "Alpha"))
    r = db.row("SELECT * FROM t WHERE id=?", ("a",))
    assert r["info"] == {"x": 1, "deep": {"k": [1, 2]}} and r["labels"] == ["web", "mobile"] and r["name"] == "Alpha"
    db.execute("UPDATE t SET info = info || ?::jsonb, labels = labels || ? WHERE id=?", ({"y": True}, ["ci"], "a"))
    r = db.row("SELECT * FROM t WHERE id=?", ("a",))
    assert r["info"] == {"x": 1, "deep": {"k": [1, 2]}, "y": True} and r["labels"] == ["web", "mobile", "ci"]
    assert db.row("SELECT id FROM t WHERE labels @> ?", (["mobile"],))["id"] == "a"
    assert db.row("SELECT id FROM t WHERE labels @> ?", (["desktop"],)) is None
    assert db.row("SELECT id FROM t WHERE info @> ?", ({"deep": {"k": [2]}},))["id"] == "a"
    assert db.row("SELECT info->>'x' AS x, info->>'deep' AS d, info->>'nope' AS z FROM t")["x"] == "1"
    assert db.row("SELECT info->>'nope' AS z FROM t")["z"] is None
    assert db.row("SELECT id FROM t WHERE name ILIKE ?", ("alp%",))["id"] == "a"
    db.execute("UPDATE t SET n=? WHERE id=?", (True, "a"))
    assert db.row("SELECT n FROM t")["n"] == 1                               # bool 写成 0/1


def test_transactions_roll_back_and_nest(db):
    with pytest.raises(RuntimeError):
        with db.tx():
            db.execute("INSERT INTO t(id) VALUES(?)", ("r",))
            raise RuntimeError("boom")
    assert db.row("SELECT id FROM t WHERE id='r'") is None
    with db.tx():
        db.execute("INSERT INTO t(id) VALUES(?)", ("o",))
        with db.tx():                                                          # 嵌套：并进外层事务
            db.execute("INSERT INTO t(id) VALUES(?)", ("i",))
    assert {r["id"] for r in db.rows("SELECT id FROM t")} == {"o", "i"}


def test_threads_have_their_own_connections(db):
    errors = []

    def work(k):
        try:
            for i in range(20):
                with db.tx():
                    db.execute("INSERT INTO t(id, n) VALUES(?, ?)", (f"{k}-{i}", i))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    th = [threading.Thread(target=work, args=(k,)) for k in range(4)]
    [t.start() for t in th]
    [t.join() for t in th]
    assert not errors and db.row("SELECT COUNT(*) AS c FROM t")["c"] == 80
