"""Tests for the expert-review layer: schema v4 migration, ai_review store
helpers, verdict parsing/aggregation, and the headless review run."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.testcase import expert_reviewer
from deeptutor.services.testcase.expert_reviewer import (
    ExpertReviewerRef,
    aggregate_verdicts,
    parse_verdict,
    run_expert_review,
)
from deeptutor.services.testcase.store import _SCHEMA_VERSION, TestCaseStore


@pytest.fixture()
def store(tmp_path):
    return TestCaseStore(tmp_path / "tc.db")


def _seed(store: TestCaseStore) -> tuple[str, list[int]]:
    snapshot_id = store.get_or_create_snapshot("需求:连续5次密码错误锁定30分钟")
    store.create_analysis_batch(
        "ab1", objective="登录测试", source_kinds=["requirement_text"], config={},
        source_snapshot_id=snapshot_id,
    )
    store.insert_points(
        "ab1",
        [
            {
                "point_key": f"tp_{i}",
                "title": f"测试点{i}",
                "intent": "验证锁定规则",
                "test_category": "functional",
                "design_methods": ["boundary_value"],
                "priority_suggested": "P1",
                "source_quotes": [{"quote": "连续5次密码错误锁定30分钟"}],
                "confidence": 0.8,
            }
            for i in range(1, 4)
        ],
        scenario_key_to_id={},
    )
    store.finish_analysis_batch("ab1", status="points_ready")
    points, _ = store.list_points(batch_id="ab1")
    return "ab1", [int(p["id"]) for p in points]


def _user(tmp_path) -> CurrentUser:
    return CurrentUser(
        id="u1",
        username="u1",
        role="user",
        scope=UserScope(kind="user", user_id="u1", root=tmp_path / "u1"),
    )


# ---------------------------------------------------------------------------
# Schema v4 migration
# ---------------------------------------------------------------------------


class TestMigrationV4:
    def test_fresh_db_has_ai_review_column(self, store, tmp_path):
        cols = {row[1] for row in store._conn.execute("PRAGMA table_info(test_points)")}
        assert "ai_review_json" in cols
        batch_cols = {
            row[1] for row in store._conn.execute("PRAGMA table_info(testcase_analysis_batches)")
        }
        assert "finish_text" in batch_cols
        version = int(store._conn.execute("PRAGMA user_version").fetchone()[0])
        assert version == _SCHEMA_VERSION

    def test_v3_database_upgrades(self, tmp_path):
        db = tmp_path / "v3.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE test_points (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "batch_id TEXT NOT NULL, point_key TEXT NOT NULL, title TEXT NOT NULL)"
        )
        # v2-era analysis table, without the v5 finish_text column.
        conn.execute(
            "CREATE TABLE testcase_analysis_batches ("
            "id TEXT PRIMARY KEY, objective TEXT NOT NULL DEFAULT '', "
            "source_kinds TEXT NOT NULL DEFAULT '[]', "
            "config_json TEXT NOT NULL DEFAULT '{}', "
            "scenario_map_json TEXT NOT NULL DEFAULT '[]', "
            "status TEXT NOT NULL DEFAULT 'running', source_snapshot_id INTEGER, "
            "exploration_trace TEXT NOT NULL DEFAULT '', "
            "error TEXT NOT NULL DEFAULT '', "
            "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
        )
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
        conn.close()
        store = TestCaseStore(db)
        cols = {row[1] for row in store._conn.execute("PRAGMA table_info(test_points)")}
        assert "ai_review_json" in cols
        batch_cols = {
            row[1] for row in store._conn.execute("PRAGMA table_info(testcase_analysis_batches)")
        }
        assert "finish_text" in batch_cols
        assert int(store._conn.execute("PRAGMA user_version").fetchone()[0]) == _SCHEMA_VERSION
        # Reopening is idempotent.
        store2 = TestCaseStore(db)
        assert int(store2._conn.execute("PRAGMA user_version").fetchone()[0]) == _SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Store helpers
# ---------------------------------------------------------------------------


class TestAiReviewStore:
    def test_set_and_read_back(self, store):
        batch_id, ids = _seed(store)
        review = {"verdict": "approve", "comment": "忠实于引用", "reviewer_name": "小审"}
        assert store.set_ai_review(ids[0], review)
        point = store.get_point(ids[0])
        assert point["ai_review"]["verdict"] == "approve"
        assert point["ai_review"]["comment"] == "忠实于引用"

    def test_points_without_review_read_none(self, store):
        _, ids = _seed(store)
        assert store.get_point(ids[0])["ai_review"] is None

    def test_clear(self, store):
        _, ids = _seed(store)
        store.set_ai_review(ids[0], {"verdict": "reject", "comment": "x"})
        store.set_ai_review(ids[0], None)
        assert store.get_point(ids[0])["ai_review"] is None

    def test_human_paths_never_clobber_ai_review(self, store):
        batch_id, ids = _seed(store)
        store.set_ai_review(ids[0], {"verdict": "approve", "comment": "ok"})
        store.review_points([ids[0]], "reject", "人类拒绝")
        store.update_point(ids[0], {"title": "改过的标题"})
        point = store.get_point(ids[0])
        assert point["review_status"] == "edited"  # content edit wins
        assert point["ai_review"]["verdict"] == "approve"

    def test_expert_filters(self, store):
        batch_id, ids = _seed(store)
        store.set_ai_review(ids[0], {"verdict": "approve", "comment": "a"})
        store.set_ai_review(ids[1], {"verdict": "reject", "comment": "b"})
        store.review_points([ids[1]], "approve", "")  # human disagrees with expert

        points, total = store.list_points(batch_id=batch_id, expert_verdict="approve")
        assert total == 1 and points[0]["id"] == ids[0]
        points, total = store.list_points(batch_id=batch_id, expert_verdict="reject")
        assert total == 1 and points[0]["id"] == ids[1]
        points, total = store.list_points(batch_id=batch_id, expert_verdict="none")
        assert total == 1 and points[0]["id"] == ids[2]
        # expert said reject, human approved → disagreement
        points, total = store.list_points(batch_id=batch_id, expert_disagrees=True)
        assert total == 1 and points[0]["id"] == ids[1]


# ---------------------------------------------------------------------------
# Verdict parsing + aggregation
# ---------------------------------------------------------------------------


class TestParseVerdict:
    @pytest.mark.parametrize(
        "reply,expected",
        [
            ('{"verdict": "approve", "comment": "ok"}', "approve"),
            ('```json\n{"verdict": "reject", "comment": "bad"}\n```', "reject"),
            ('I think… {"verdict": "uncertain", "comment": "hmm"} — done', "uncertain"),
            ('{"comment": "x", "verdict": "APPROVE"}', "approve"),
        ],
    )
    def test_valid_shapes(self, reply, expected):
        parsed = parse_verdict(reply)
        assert parsed is not None and parsed["verdict"] == expected

    @pytest.mark.parametrize(
        "reply",
        [
            "",
            "no json here",
            '{"verdict": "maybe", "comment": "x"}',
            '{"comment": "x"}',
            'not json {"verdict": "approve"',
            "[1, 2, 3]",
        ],
    )
    def test_invalid_shapes(self, reply):
        assert parse_verdict(reply) is None

    def test_comment_truncated(self):
        parsed = parse_verdict('{"verdict": "approve", "comment": "' + "长" * 3000 + '"}')
        assert parsed is not None and len(parsed["comment"]) == 2000


class TestAggregate:
    def test_any_reject_wins(self):
        result = aggregate_verdicts([
            ("a", "A", {"verdict": "approve", "comment": "x"}),
            ("b", "B", {"verdict": "reject", "comment": "y"}),
        ])
        assert result is not None and result["verdict"] == "reject"
        assert len(result["members"]) == 2

    def test_all_approve(self):
        result = aggregate_verdicts([
            ("a", "A", {"verdict": "approve", "comment": "x"}),
            ("b", "B", {"verdict": "approve", "comment": "y"}),
        ])
        assert result is not None and result["verdict"] == "approve"

    def test_mixed_without_reject_is_uncertain(self):
        result = aggregate_verdicts([
            ("a", "A", {"verdict": "approve", "comment": "x"}),
            ("b", "B", {"verdict": "uncertain", "comment": "y"}),
        ])
        assert result is not None and result["verdict"] == "uncertain"

    def test_unparseable_members_ignored(self):
        result = aggregate_verdicts([
            ("a", "A", None),
            ("b", "B", {"verdict": "approve", "comment": "y"}),
        ])
        assert result is not None and result["verdict"] == "approve"
        assert aggregate_verdicts([("a", "A", None)]) is None


# ---------------------------------------------------------------------------
# Headless run (fake partner manager)
# ---------------------------------------------------------------------------


class _FakeRunner:
    def __init__(self, replies: dict[str, str]):
        self.replies = replies
        self.calls: list[str] = []

    async def process_message(self, msg, *, options=None, **kwargs):
        self.calls.append(msg.session_key)
        assert options is not None and options.persist is False
        assert options.conversation_history == []
        return self.replies.get(msg.session_key.split(":")[-1], '{"verdict":"uncertain","comment":"?"}')


class _FakeInstance:
    def __init__(self, runner):
        self.running = True
        self.runner = runner


class _FakeConfig:
    def __init__(self, name):
        self.name = name


class _FakeManager:
    def __init__(self, replies: dict[str, str]):
        self.instance = _FakeInstance(_FakeRunner(replies))

    def get_partner(self, partner_id):
        return self.instance

    async def start_partner(self, partner_id, config=None):
        return self.instance

    def load_config(self, partner_id):
        return _FakeConfig(f"专家{partner_id}")


def _patch_reviewer(monkeypatch, store, replies):
    manager = _FakeManager(replies)
    monkeypatch.setattr(expert_reviewer, "get_testcase_store", lambda: store)
    monkeypatch.setattr(expert_reviewer, "get_partner_manager", lambda: manager)
    monkeypatch.setattr(expert_reviewer, "can_use_partner", lambda pid, user=None: True)
    return manager


class TestRunExpertReview:
    def test_single_partner_run(self, monkeypatch, store, tmp_path):
        batch_id, ids = _seed(store)
        _patch_reviewer(monkeypatch, store, {
            "p1": '{"verdict": "approve", "comment": "忠实于引用"}',
        })
        summary = asyncio.run(
            run_expert_review(
                batch_id=batch_id,
                point_ids=None,
                reviewer=ExpertReviewerRef(kind="partner", id="p1"),
                run_id="run1",
                user=_user(tmp_path),
            )
        )
        assert summary["total"] == 3
        assert summary["approve"] == 3 and summary["failed"] == 0
        assert summary["reviewer"]["name"] == "专家p1"
        point = store.get_point(ids[0])
        assert point["ai_review"]["verdict"] == "approve"
        assert point["ai_review"]["reviewer_kind"] == "partner"
        # Advisory only: the human gate never moved.
        assert point["review_status"] == "pending"

    def test_malformed_reply_counts_failed_and_run_continues(self, monkeypatch, store, tmp_path):
        batch_id, ids = _seed(store)
        manager = _patch_reviewer(monkeypatch, store, {})

        class FlakyRunner(_FakeRunner):
            async def process_message(self, msg, *, options=None, **kwargs):
                if len(self.calls) == 0:
                    self.calls.append(msg.session_key)
                    return "totally not json"
                return await super().process_message(msg, options=options, **kwargs)

        manager.instance.runner = FlakyRunner({"p1": '{"verdict":"reject","comment":"重复覆盖"}'})
        summary = asyncio.run(
            run_expert_review(
                batch_id=batch_id,
                point_ids=ids,
                reviewer=ExpertReviewerRef(kind="partner", id="p1"),
                run_id="run2",
                user=_user(tmp_path),
            )
        )
        assert summary["failed"] == 1
        assert summary["reject"] == 2
        assert store.get_point(ids[0])["ai_review"] is None
        assert store.get_point(ids[1])["ai_review"]["verdict"] == "reject"

    def test_rejected_points_are_skipped(self, monkeypatch, store, tmp_path):
        batch_id, ids = _seed(store)
        store.review_points([ids[0]], "reject", "人类已拒绝")
        manager = _patch_reviewer(monkeypatch, store, {})
        summary = asyncio.run(
            run_expert_review(
                batch_id=batch_id,
                point_ids=None,
                reviewer=ExpertReviewerRef(kind="partner", id="p1"),
                run_id="run3",
                user=_user(tmp_path),
            )
        )
        assert summary["total"] == 2
        assert len(manager.instance.runner.calls) == 2

    def test_group_run_aggregates_members(self, monkeypatch, store, tmp_path):
        batch_id, ids = _seed(store)
        _patch_reviewer(monkeypatch, store, {
            "p1": '{"verdict": "approve", "comment": "好"}',
            "p2": '{"verdict": "reject", "comment": "与素材矛盾"}',
        })

        class FakeGroup:
            owner_id = "u1"
            member_ids = ["p1", "p2"]
            name = "评审团"

        class FakeGroupManager:
            def get_group(self, group_id):
                return FakeGroup()

        monkeypatch.setattr(
            expert_reviewer, "get_partner_manager", lambda: _FakeManager({
                "p1": '{"verdict": "approve", "comment": "好"}',
                "p2": '{"verdict": "reject", "comment": "与素材矛盾"}',
            })
        )
        import deeptutor.services.partner_groups.manager as group_module

        monkeypatch.setattr(
            group_module, "get_partner_group_manager", lambda: FakeGroupManager()
        )
        summary = asyncio.run(
            run_expert_review(
                batch_id=batch_id,
                point_ids=[ids[0]],
                reviewer=ExpertReviewerRef(kind="group", id="g1"),
                run_id="run4",
                user=_user(tmp_path),
            )
        )
        assert summary["reject"] == 1  # any reject wins
        review = store.get_point(ids[0])["ai_review"]
        assert review["verdict"] == "reject"
        assert {m["partner_id"] for m in review["members"]} == {"p1", "p2"}
        assert review["reviewer_name"] == "评审团"

    def test_no_usable_partner_raises(self, monkeypatch, store, tmp_path):
        batch_id, _ = _seed(store)
        _patch_reviewer(monkeypatch, store, {})
        monkeypatch.setattr(expert_reviewer, "can_use_partner", lambda pid, user=None: False)
        with pytest.raises(PermissionError):
            asyncio.run(
                run_expert_review(
                    batch_id=batch_id,
                    point_ids=None,
                    reviewer=ExpertReviewerRef(kind="partner", id="p1"),
                    run_id="run5",
                    user=_user(tmp_path),
                )
            )
