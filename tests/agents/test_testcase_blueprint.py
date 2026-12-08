"""Unit tests for the auto-mode case blueprint: the planner's JSON is
validated server-side (unknown point keys dropped, invalid methods
discarded, per-point case count clamped) and blueprints flow into
CaseTemplate with method + coverage angle."""

from __future__ import annotations

import json

from deeptutor.agents.testcase.pipeline import TestCasePipeline, _blueprint_key


def _points() -> list[dict]:
    return [
        {
            "id": 11,
            "point_key": "tp_1",
            "title": "边界点",
            "intent": "",
            "module": "登录",
            "test_category": "api",
            "design_methods": ["boundary_value"],
            "priority_suggested": "P1",
        },
        {
            "id": 12,
            "point_key": "tp_2",
            "title": "多分支点",
            "intent": "",
            "module": "登录",
            "test_category": "api",
            "design_methods": ["equivalence"],
            "priority_suggested": "P0",
        },
    ]


class TestParseCaseBlueprints:
    def test_valid_plan_parses(self) -> None:
        raw = json.dumps(
            {
                "plans": [
                    {
                        "point_key": "11",
                        "cases": [
                            {"design_method": "boundary_value", "focus": "最小长度"},
                            {"design_method": "boundary_value", "focus": "最大长度"},
                        ],
                    },
                    {
                        "point_key": "12",
                        "cases": [{"design_method": "equivalence", "focus": "有效类"}],
                    },
                ]
            }
        )
        plans = TestCasePipeline._parse_case_blueprints(raw, _points())
        assert set(plans) == {"11", "12"}
        assert [c["focus"] for c in plans["11"]] == ["最小长度", "最大长度"]

    def test_unknown_point_keys_dropped(self) -> None:
        raw = json.dumps(
            {"plans": [{"point_key": "999", "cases": [{"design_method": "scenario", "focus": "x"}]}]}
        )
        assert TestCasePipeline._parse_case_blueprints(raw, _points()) == {}

    def test_invalid_methods_discarded(self) -> None:
        raw = json.dumps(
            {
                "plans": [
                    {
                        "point_key": "11",
                        "cases": [
                            {"design_method": "black_magic", "focus": "bad"},
                            {"design_method": "scenario", "focus": "good"},
                        ],
                    }
                ]
            }
        )
        plans = TestCasePipeline._parse_case_blueprints(raw, _points())
        assert [c["design_method"] for c in plans["11"]] == ["scenario"]

    def test_all_invalid_methods_drops_point(self) -> None:
        raw = json.dumps(
            {"plans": [{"point_key": "11", "cases": [{"design_method": "nope", "focus": "x"}]}]}
        )
        assert TestCasePipeline._parse_case_blueprints(raw, _points()) == {}

    def test_cases_per_point_clamped(self) -> None:
        raw = json.dumps(
            {
                "plans": [
                    {
                        "point_key": "11",
                        "cases": [
                            {"design_method": "equivalence", "focus": f"c{i}"} for i in range(9)
                        ],
                    }
                ]
            }
        )
        plans = TestCasePipeline._parse_case_blueprints(raw, _points())
        assert len(plans["11"]) == 5

    def test_garbage_returns_empty(self) -> None:
        assert TestCasePipeline._parse_case_blueprints("not json at all", _points()) == {}
        assert TestCasePipeline._parse_case_blueprints("{}", _points()) == {}
        assert TestCasePipeline._parse_case_blueprints('{"plans": "x"}', _points()) == {}


class TestPointToTemplateWithSpec:
    def test_spec_overrides_method_and_sets_focus(self) -> None:
        point = _points()[0]
        template = TestCasePipeline._point_to_template(
            point, replica=0, spec={"design_method": "error_guessing", "focus": "空字符串输入"}
        )
        assert template.design_method == "error_guessing"
        assert template.focus == "空字符串输入"

    def test_spec_with_invalid_method_keeps_point_default(self) -> None:
        point = _points()[0]
        template = TestCasePipeline._point_to_template(
            point, replica=0, spec={"design_method": "nope", "focus": "x"}
        )
        assert template.design_method == "boundary_value"  # point's first method
        assert template.focus == "x"

    def test_no_spec_behaves_as_before(self) -> None:
        point = _points()[1]
        template = TestCasePipeline._point_to_template(point, replica=1)
        assert template.design_method == "equivalence"
        assert template.focus == ""
        assert template.case_id == "tp_2_2"

    def test_blueprint_key_prefers_id(self) -> None:
        assert _blueprint_key({"id": 5, "point_key": "tp_9"}) == "5"
        assert _blueprint_key({"id": 0, "point_key": "tc_3"}) == "tc_3"
        assert _blueprint_key({"point_key": "tp_1"}) == "tp_1"
