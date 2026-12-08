"""Unit tests for the v2 test-point review system (models mapping, the
deterministic point validator, and the store's analysis/points layer)."""

from __future__ import annotations

import sqlite3

import pytest

from deeptutor.agents.testcase.models import (
    SourceQuote,
    TestPointDraft,
    case_type_to_category,
    case_type_to_design_method,
    normalize_design_methods,
    normalize_test_categories,
)
from deeptutor.services.testcase.point_validator import (
    aggregate_quote_status,
    assign_dedup_groups,
    looks_element_level,
    validate_test_points,
    verify_quote,
)
from deeptutor.services.testcase.store import TestCaseStore


# ---------------------------------------------------------------------------
# Taxonomy mapping
# ---------------------------------------------------------------------------


class TestTaxonomyMapping:
    def test_channel_types_map_to_categories(self):
        assert case_type_to_category("ui") == "ui"
        assert case_type_to_category("api") == "api"
        assert case_type_to_category("security") == "security"
        assert case_type_to_category("performance") == "performance"

    def test_design_types_fold_into_functional(self):
        assert case_type_to_category("boundary") == "functional"
        assert case_type_to_category("exception") == "functional"
        assert case_type_to_category("scenario") == "functional"

    def test_unknown_falls_back(self):
        assert case_type_to_category("nonsense") == "functional"
        assert case_type_to_category("") == "functional"

    def test_design_method_folding(self):
        assert case_type_to_design_method("boundary") == "boundary_value"
        assert case_type_to_design_method("exception") == "error_guessing"
        assert case_type_to_design_method("scenario") == "scenario"
        # channel-like types keep the fallback
        assert case_type_to_design_method("api", "equivalence") == "equivalence"

    def test_normalize_helpers(self):
        assert normalize_test_categories(["UI", "api", "api", "bogus"]) == ["ui", "api"]
        assert normalize_test_categories(None) == []
        assert normalize_design_methods(["boundary_value", "bad", 1]) == ["boundary_value"]


# ---------------------------------------------------------------------------
# Quote verification
# ---------------------------------------------------------------------------


CORPUS = "3.2.1 登录规则:连续输入错误密码达到5次,账号将被锁定30分钟。解锁后重新计数。"


class TestVerifyQuote:
    def test_exact_match(self):
        result = verify_quote("连续输入错误密码达到5次,账号将被锁定30分钟", CORPUS)
        assert result["verified"] is True
        assert result["method"] == "exact"
        assert result["offset"] is not None

    def test_whitespace_insensitive(self):
        result = verify_quote("连续输入错误密码 达到5次 ,\n账号将被锁定30分钟", CORPUS)
        assert result["verified"] is True
        assert result["method"] == "exact"

    def test_punctuation_insensitive(self):
        # Model re-punctuated the quote (full/half width, quotes) — still verifies.
        result = verify_quote("连续输入错误密码达到5次,账号将被锁定30分钟。", CORPUS)
        assert result["verified"] is True
        result = verify_quote('连续输入错误密码达到5次,"账号"将被锁定30分钟', CORPUS)
        assert result["verified"] is True

    def test_fuzzy_match(self):
        # one character off
        result = verify_quote("连续输入错误密码达到6次,账号将被锁定30分钟", CORPUS)
        assert result["method"] in ("fuzzy", "none")
        if result["method"] == "fuzzy":
            assert result["score"] >= 0.85

    def test_no_match(self):
        result = verify_quote("完全无关的一段话,不在语料里", CORPUS)
        assert result["verified"] is False
        assert result["method"] == "none"

    def test_empty_inputs(self):
        assert verify_quote("", CORPUS)["verified"] is False
        assert verify_quote("abc", "")["verified"] is False


class TestPointValidation:
    def _point(self, title: str, quotes: list[str], confidence: float = 0.8) -> TestPointDraft:
        return TestPointDraft(
            point_key="tp_1",
            title=title,
            intent="验证锁定规则",
            test_category="functional",
            confidence=confidence,
            source_quotes=[SourceQuote(quote=q, source_title="需求v1") for q in quotes],
        )

    def test_verified_quote_boosts_status(self):
        point = self._point("连续5次错误锁定30分钟", ["连续输入错误密码达到5次,账号将被锁定30分钟"])
        validate_test_points([point], corpus=CORPUS)
        assert point.quote_status == "verified"
        assert point.needs_attention is False

    def test_unverifiable_quote_flags_attention(self):
        point = self._point("不存在的规则", ["需求里根本没有这句话"])
        validate_test_points([point], corpus=CORPUS)
        assert point.quote_status == "unverified"
        assert point.needs_attention is True
        assert point.confidence <= 0.8 * 0.6 + 1e-9

    def test_no_quote_flags_attention_but_milder(self):
        point = self._point("推断点", [])
        validate_test_points([point], corpus=CORPUS)
        assert point.quote_status == "unverified"
        assert point.needs_attention is True
        # quoteless points are hard-capped at 0.4 (prompt contract enforced)
        assert point.confidence <= 0.4

    def test_aggregate_status(self):
        q1 = SourceQuote(quote="a", match={"verified": True})
        q2 = SourceQuote(quote="b", match={"verified": False})
        assert aggregate_quote_status([q1, q2]) == "partial"
        assert aggregate_quote_status([q1]) == "verified"
        assert aggregate_quote_status([]) == "unverified"

    def test_element_level_detection(self):
        assert looks_element_level("输入框是否存在", "")
        assert looks_element_level("", "检查提交按钮是否可见")
        assert not looks_element_level("连续5次错误后锁定30分钟", "验证锁定规则")

    def test_dedup_groups(self):
        points = [
            TestPointDraft(point_key="tp_1", title="验证登录失败锁定"),
            TestPointDraft(point_key="tp_2", title="验证登录失败锁定"),
            TestPointDraft(point_key="tp_3", title="完全不同的测试点"),
        ]
        assign_dedup_groups(points)
        assert points[0].dedup_group == points[1].dedup_group == 1
        assert points[1].needs_attention is True
        assert points[2].dedup_group is None


# ---------------------------------------------------------------------------
# Store: migration + analysis/points layer
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path):
    return TestCaseStore(tmp_path / "tc.db")


def _seed_analysis(store: TestCaseStore) -> tuple[str, int]:
    snapshot_id = store.get_or_create_snapshot("需求:连续5次密码错误锁定30分钟")
    store.create_analysis_batch(
        "ab1", objective="登录测试", source_kinds=["requirement_text"], config={},
        source_snapshot_id=snapshot_id,
    )
    keymap = store.insert_scenarios(
        "ab1",
        [{"scenario_key": "sc_1", "name": "登录-错误锁定", "module": "登录", "flow_kind": "exception"}],
    )
    store.insert_points(
        "ab1",
        [{
            "point_key": "tp_1",
            "title": "连续5次错误锁定30分钟",
            "intent": "验证锁定规则",
            "scenario_key": "sc_1",
            "test_category": "functional",
            "design_methods": ["boundary_value"],
            "priority_suggested": "P0",
            "source_quotes": [{
                "quote": "连续5次密码错误锁定30分钟",
                "source_title": "需求v1",
                "locator": {"page": 1},
                "match": {"verified": True, "method": "exact", "score": 1.0},
            }],
            "quote_status": "verified",
            "confidence": 0.9,
        }],
        scenario_key_to_id=keymap,
    )
    store.finish_analysis_batch(
        "ab1", status="points_ready", scenario_map=[{"scenario_key": "sc_1"}],
        exploration_trace="trace",
    )
    points, _ = store.list_points(batch_id="ab1")
    return "ab1", int(points[0]["id"])


class TestStoreAnalysisLayer:
    def test_snapshot_dedup(self, store):
        a = store.get_or_create_snapshot("same text")
        b = store.get_or_create_snapshot("same text")
        assert a == b
        assert store.get_snapshot(a)["briefing_text"] == "same text"

    def test_points_persist_and_link_scenario(self, store):
        batch_id, point_id = _seed_analysis(store)
        points, total = store.list_points(batch_id=batch_id)
        assert total == 1
        assert points[0]["scenario_id"] is not None
        assert points[0]["quote_status"] == "verified"
        scenarios = store.list_scenarios(batch_id)
        assert scenarios[0]["name"] == "登录-错误锁定"

    def test_delete_analysis_batch_cascades(self, store):
        batch_id, point_id = _seed_analysis(store)
        with store._lock:
            store._conn.execute(
                "INSERT OR IGNORE INTO case_test_point (case_id, point_id) VALUES (?, ?)",
                (1, point_id),
            )
            store._conn.commit()
        assert store.delete_analysis_batch(batch_id) is True
        assert store.get_analysis_batch(batch_id) is None
        assert store.list_scenarios(batch_id) == []
        _, total = store.list_points(batch_id=batch_id)
        assert total == 0
        # The case↔point link is gone with the batch.
        links = store._conn.execute(
            "SELECT COUNT(*) AS n FROM case_test_point WHERE point_id = ?",
            (point_id,),
        ).fetchone()
        assert links["n"] == 0

    def test_delete_analysis_batch_unknown_id(self, store):
        assert store.delete_analysis_batch("nope") is False

    def test_review_and_edit_flow(self, store):
        batch_id, point_id = _seed_analysis(store)
        assert store.review_points([point_id], "approve") == 1
        assert store.update_point(point_id, {"title": "连续5次错误锁定30分钟(含提示)"})
        point = store.get_point(point_id)
        assert point["review_status"] == "edited"
        assert point["origin"]["title"] == "连续5次错误锁定30分钟"
        assert point["version"] >= 2

    def test_manual_point_and_quote_status(self, store):
        store.create_analysis_batch("ab2", objective="x", source_kinds=[], config={})
        point_id = store.create_manual_point(
            "ab2", {"title": "人工补充", "source_quotes": [{"quote": "手动引文"}]}
        )
        point = store.get_point(point_id)
        assert point["review_status"] == "added_manual"
        assert point["quote_status"] == "manual"

    def test_cases_link_and_export(self, store):
        batch_id, point_id = _seed_analysis(store)
        store.create_batch(
            "gb1", objective="登录测试", source_kinds=["test_points"], config={},
            requested=1, analysis_batch_id=batch_id, point_ids=[point_id], mode="review",
        )
        case_ids = store.insert_cases(
            [{
                "title": "锁定验证用例",
                "case_type": "functional",
                "steps": [{"action": "a", "expected": "e"}],
                "requirement_refs": [{"quote": "连续5次密码错误锁定30分钟", "verified": True}],
                "point_ids": [point_id],
            }],
            batch_id="gb1",
            status="draft",
        )
        case = store.get_case(case_ids[0])
        assert case["test_points"][0]["id"] == point_id
        assert case["requirement_refs"][0]["verified"] is True
        rows, _ = store.list_cases(point_id=point_id)
        assert len(rows) == 1
        exported = store.export_automation(test_category="functional", status="draft")
        assert exported[0]["point_ids"] == [point_id]

    def test_coverage_matrix(self, store):
        batch_id, _ = _seed_analysis(store)
        coverage = store.coverage_matrix(batch_id)
        assert coverage["matrix"][0]["cells"]["functional"] == 1
        # Only functional is in scope (the batch has no other categories), so
        # nothing is flagged as a gap — out-of-scope categories are silent.
        assert coverage["categories_in_scope"] == ["functional"]
        assert coverage["gaps"] == []

    def test_stale_propagation(self, store):
        batch_id, point_id = _seed_analysis(store)
        case_ids = store.insert_cases(
            [{"title": "c", "steps": [{"action": "a", "expected": "e"}], "point_ids": [point_id]}]
        )
        store.mark_points_stale([point_id])
        assert store.get_point(point_id)["stale"] is True
        assert store.get_case(case_ids[0])["stale"] is True

    def test_batch_summary(self, store):
        batch_id, _ = _seed_analysis(store)
        store.create_manual_point(batch_id, {"title": "人工点"})
        summary = store.get_analysis_batch(batch_id)
        assert summary["point_count"] == 2
        assert summary["pending_count"] == 1


class TestLegacyMigration:
    def test_v1_database_upgrades(self, tmp_path):
        db = tmp_path / "v1.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE test_cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_key TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                module TEXT NOT NULL DEFAULT '',
                case_type TEXT NOT NULL DEFAULT 'functional',
                priority TEXT NOT NULL DEFAULT 'P1',
                design_method TEXT NOT NULL DEFAULT 'scenario',
                preconditions TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]',
                requirement_ref TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'generated',
                source_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft',
                batch_id TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE testcase_modules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                parent_id INTEGER,
                sort INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                UNIQUE(name, parent_id)
            );
            CREATE TABLE testcase_batches (
                id TEXT PRIMARY KEY,
                objective TEXT NOT NULL DEFAULT '',
                source_kinds TEXT NOT NULL DEFAULT '[]',
                config_json TEXT NOT NULL DEFAULT '{}',
                requested INTEGER NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                analysis TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO test_cases (title, case_type, created_at, updated_at) "
            "VALUES ('旧用例', 'boundary', 1, 1)"
        )
        conn.commit()
        conn.close()

        store = TestCaseStore(db)
        row = store.get_case(1)
        assert row is not None
        # boundary folds into functional channel, new columns present
        assert row["test_category"] == "functional"
        assert row["requirement_refs"] == []
        assert row["stale"] is False
        stats = store.stats()
        assert "by_category" in stats


# ---------------------------------------------------------------------------
# Pipeline parse helpers (pure functions — no LLM)
# ---------------------------------------------------------------------------


class TestPipelineParsing:
    def test_parse_scenario_map(self):
        from deeptutor.agents.testcase.pipeline import TestCasePipeline

        raw = (
            '{"overview": "电商登录域", "scenarios": ['
            '{"scenario_key": "sc_1", "name": "登录-错误锁定", "module": "登录",'
            ' "flow_kind": "exception", "actors": ["用户"], "main_flow": "m",'
            ' "edge_flows": ["e1"]},'
            '{"name": "无 key 场景", "flow_kind": "bogus"}'
            "]}"
        )
        overview, scenarios, relevance = TestCasePipeline._parse_scenario_map(raw, max_scenarios=5)
        assert overview == "电商登录域"
        assert len(scenarios) == 2
        assert scenarios[0].scenario_key == "sc_1"
        assert scenarios[0].flow_kind == "exception"
        assert scenarios[1].scenario_key == "sc_2"  # synthesized unique key
        assert scenarios[1].flow_kind == "main"  # invalid kind falls back
        # No relevance verdict in the payload → defaults to "relevant"
        # (a model ignoring the new contract field keeps the old behaviour).
        assert relevance == {"status": "relevant", "reason": ""}

    def test_parse_scenario_map_garbage(self):
        from deeptutor.agents.testcase.pipeline import TestCasePipeline

        overview, scenarios, relevance = TestCasePipeline._parse_scenario_map(
            "not json", max_scenarios=5
        )
        assert overview == ""
        assert scenarios == []
        assert relevance["status"] == "relevant"

    def test_parse_scenario_map_unrelated_drops_scenarios(self):
        """An explicit "unrelated" verdict wins over any emitted scenarios —
        the model is not trusted to keep the scenario list empty itself."""
        from deeptutor.agents.testcase.pipeline import TestCasePipeline

        raw = (
            '{"overview": "o",'
            ' "relevance": {"status": "unrelated", "reason": "素材只讲订单,目标问用户管理"},'
            ' "scenarios": [{"scenario_key": "sc_1", "name": "订单创建", "flow_kind": "main"}]}'
        )
        _overview, scenarios, relevance = TestCasePipeline._parse_scenario_map(
            raw, max_scenarios=5
        )
        assert relevance == {"status": "unrelated", "reason": "素材只讲订单,目标问用户管理"}
        assert scenarios == []

    def test_parse_scenario_map_partial_keeps_scenarios(self):
        from deeptutor.agents.testcase.pipeline import TestCasePipeline

        raw = (
            '{"relevance": {"status": "partial", "reason": "ignored billing docs"},'
            ' "scenarios": [{"name": "用户管理-新增", "flow_kind": "main"}]}'
        )
        _overview, scenarios, relevance = TestCasePipeline._parse_scenario_map(
            raw, max_scenarios=5
        )
        assert relevance["status"] == "partial"
        assert len(scenarios) == 1

    def test_parse_points_contract(self):
        from deeptutor.agents.testcase.pipeline import TestCasePipeline

        raw = (
            '{"points": [{'
            '"title": "连续5次错误锁定30分钟",'
            '"intent": "验证锁定规则",'
            '"test_category": "functional",'
            '"design_methods": ["boundary_value", "bogus"],'
            '"priority_suggested": "P0",'
            '"confidence": 0.9,'
            '"source_quotes": [{"quote": "连续5次密码错误锁定30分钟", "source_title": "需求v1",'
            ' "locator": {"page": 3}}]'
            "}, {"
            '"title": "类别越界的点", "test_category": "security", "confidence": "bad"'
            "}]}"
        )
        points = TestCasePipeline._parse_points(
            raw,
            scenario=None,
            allowed_categories=["functional"],
            priority_hint="",
            max_points=10,
            start_index=0,
        )
        assert len(points) == 2
        assert points[0].point_key == "tp_1"
        assert points[0].design_methods == ["boundary_value"]
        assert points[0].source_quotes[0].locator["page"] == 3
        # security is outside the allowed set → forced into the fallback
        assert points[1].test_category == "functional"
        assert points[1].confidence == 0.5

    def test_point_to_template_and_refs(self):
        from deeptutor.agents.testcase.pipeline import TestCasePipeline
        point = {
            "id": 7,
            "point_key": "tp_7",
            "title": "连续5次错误锁定30分钟",
            "module": "登录",
            "test_category": "functional",
            "design_methods": ["boundary_value"],
            "priority_suggested": "P0",
            "type_payload": {"threshold": 30},
            "source_quotes": [
                {
                    "quote": "连续5次密码错误锁定30分钟",
                    "source_title": "需求v1",
                    "locator": {"page": 3},
                    "match": {"verified": True, "method": "exact", "score": 1.0},
                },
                {"quote": "", "source_title": "empty dropped"},
            ],
        }
        template = TestCasePipeline._point_to_template(point)
        assert template.case_id == "tp_7"
        assert template.case_type == "functional"
        assert template.design_method == "boundary_value"
        assert template.priority == "P0"
        replica = TestCasePipeline._point_to_template(point, replica=1)
        assert replica.case_id == "tp_7_2"

        refs = TestCasePipeline._assemble_requirement_refs(point)
        assert len(refs) == 1
        assert refs[0]["verified"] is True
        assert refs[0]["point_id"] == 7
        summary = TestCasePipeline._summarize_requirement_refs(refs)
        assert "需求v1 p.3" in summary

    def test_auto_replicas_by_design_method(self):
        from deeptutor.agents.testcase.pipeline import _auto_replicas

        assert _auto_replicas({"design_methods": ["boundary_value"]}) == 3
        assert _auto_replicas({"design_methods": ["decision_table"]}) == 2
        assert _auto_replicas({"design_methods": ["state_transition"]}) == 2
        assert _auto_replicas({"design_methods": ["equivalence"]}) == 1
        assert _auto_replicas({"design_methods": "bad"}) == 1
        assert _auto_replicas({}) == 1
