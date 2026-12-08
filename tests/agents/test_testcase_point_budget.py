"""Unit tests for test-point budget allocation across extraction targets.

The user's count is a *total* budget: scenarios get weighted shares
(main > alternate > exception), and no target may exceed the per-scenario
ceiling. Without this, an 8-scenario map could extract ~50 points for a
requested count of 10.
"""

from __future__ import annotations

from deeptutor.agents.testcase.models import ScenarioOutline
from deeptutor.agents.testcase.pipeline import _allocate_point_budgets, _auto_replicas


def _sc(key: str, kind: str) -> ScenarioOutline:
    return ScenarioOutline(scenario_key=key, name=key, flow_kind=kind)


class TestAllocatePointBudgets:
    def test_empty_targets(self) -> None:
        assert _allocate_point_budgets([], total_budget=10, max_per_target=6) == []

    def test_total_never_exceeds_budget(self) -> None:
        targets = [
            _sc("sc_1", "main"),
            _sc("sc_2", "main"),
            _sc("sc_3", "alternate"),
            _sc("sc_4", "exception"),
            None,  # cross-cutting pass
        ]
        budgets = _allocate_point_budgets(
            targets, total_budget=20, max_per_target=6
        )
        assert len(budgets) == len(targets)
        assert sum(budgets) <= 20
        assert all(1 <= b <= 6 for b in budgets)

    def test_main_flows_get_more_than_exceptions(self) -> None:
        targets = [
            _sc("sc_1", "main"),
            _sc("sc_2", "alternate"),
            _sc("sc_3", "exception"),
        ]
        b_main, b_alt, b_exc = _allocate_point_budgets(
            targets, total_budget=12, max_per_target=6
        )
        assert b_main > b_alt > b_exc

    def test_budget_caps_point_inflation(self) -> None:
        # The reported regression: count=10 with 8 scenarios + cross-cutting
        # used to allow up to 9 * 6 = 54 points; now capped at 10.
        targets = [_sc(f"sc_{i}", "main" if i == 1 else "alternate") for i in range(1, 9)]
        targets.append(None)
        budgets = _allocate_point_budgets(
            targets, total_budget=10, max_per_target=6
        )
        assert sum(budgets) <= 10

    def test_budget_smaller_than_target_count(self) -> None:
        targets = [
            _sc("sc_1", "main"),
            _sc("sc_2", "main"),
            _sc("sc_3", "exception"),
            _sc("sc_4", "exception"),
        ]
        budgets = _allocate_point_budgets(
            targets, total_budget=2, max_per_target=6
        )
        assert sum(budgets) == 2
        # Highest-weight targets (the two mains) get funded first.
        assert budgets[0] == 1 and budgets[1] == 1
        assert budgets[2] == 0 and budgets[3] == 0

    def test_per_target_ceiling_respected(self) -> None:
        targets = [_sc("sc_1", "main")]
        budgets = _allocate_point_budgets(
            targets, total_budget=100, max_per_target=6
        )
        assert budgets == [6]

    def test_budget_one_gives_single_point(self) -> None:
        targets = [_sc("sc_1", "main"), _sc("sc_2", "main")]
        budgets = _allocate_point_budgets(
            targets, total_budget=1, max_per_target=6
        )
        assert sum(budgets) == 1
        assert budgets[0] == 1 and budgets[1] == 0


class TestAutoReplicas:
    def test_boundary_points_get_three_rows(self) -> None:
        point = {"design_methods": ["boundary_value"], "title": "边界校验", "intent": ""}
        assert _auto_replicas(point) == 3

    def test_decision_table_and_state_transition_get_two(self) -> None:
        for method in ("decision_table", "state_transition"):
            point = {"design_methods": [method], "title": "t", "intent": ""}
            assert _auto_replicas(point) == 2

    def test_plain_point_gets_one(self) -> None:
        point = {"design_methods": ["equivalence"], "title": "t", "intent": ""}
        assert _auto_replicas(point) == 1

    def test_missing_methods_default_to_one(self) -> None:
        assert _auto_replicas({"title": "t"}) == 1

    def test_multi_branch_point_scales_with_enumerated_codes(self) -> None:
        # A point covering three distinct status-code branches gets one case
        # per branch even with a plain design method.
        point = {
            "design_methods": ["equivalence"],
            "title": "验证非成功场景(1100002、1000007、1100006)响应头不返回 access-token",
            "intent": "",
        }
        assert _auto_replicas(point) == 3

    def test_short_codes_like_200_do_not_trigger_branch_scaling(self) -> None:
        point = {
            "design_methods": ["scenario"],
            "title": "合法凭证提交返回 code=200 且响应头下发 access-token",
            "intent": "验证 code=200 的主流程",
        }
        assert _auto_replicas(point) == 1

    def test_branch_scaling_capped(self) -> None:
        point = {
            "design_methods": ["equivalence"],
            "title": "覆盖 1000001 1000002 1000003 1000004 1000005 1000006 各分支",
            "intent": "",
        }
        assert _auto_replicas(point) == 4
