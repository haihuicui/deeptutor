"""TestCasePipeline — agentic test-case generation.

Structural sibling of ``deeptutor.agents.question.pipeline.QuestionPipeline``:
same phase shape over the shared ``runtime.agentic`` primitives, with a
QA vocabulary and schema.

v2 pipeline (test-point review system, see
``docs/design/test-point-review-design.md``):

* **Phase 1 (Explore)** — one agentic loop over ``THINK`` / ``TOOL`` /
  ``FINISH``. The loop reads the resolved generation sources and may call
  tools (rag / web_search / exec …) when a knowledge base is mounted.
* **Phase 2a (Model)** — one ``PLAN`` labeled step builds the **business
  scenario tree** (scenario-level test points).
* **Phase 2b (Extract)** — one ``PLAN`` labeled step per scenario extracts
  **test points** with verbatim source quotes; a deterministic validator
  (``services.testcase.point_validator``) then checks every quote against
  the source corpus, flags element-level points, and groups near-duplicates.
* **Phase 3 (Generate)** — per approved test point, one agentic loop whose
  ``FINISH`` is a strict JSON case payload; the pipeline parses, normalizes,
  validates, repairs once on schema violation, and emits a structured
  ``test_case_emitted`` event per case. Requirement traceability is
  assembled server-side from the owning point's quotes — the model never
  writes it.

The two public entry points — :meth:`run_analysis` (phases 1+2) and
:meth:`run_generate` (phase 3) — let the router insert a human review gate
between them; :meth:`run` chains both for the one-shot "direct" mode.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
from typing import Any

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.agents._shared.tool_composition import (
    ToolMountFlags,
    compose_enabled_tools,
    default_optional_tools,
    user_has_memory,
    user_has_notebooks,
    user_has_question_bank,
)
from deeptutor.agents._shared.tool_runtime import (
    bind_workspace_tool_runtime,
    drop_unconfigured_generation_tools,
    fallback_task_dir_from_metadata,
    normalize_kb_name_arg,
)
from deeptutor.agents.testcase.models import (
    DEFAULT_DESIGN_METHOD,
    DEFAULT_TEST_CATEGORY,
    VALID_DESIGN_METHODS,
    VALID_TEST_CATEGORIES,
    CaseStep,
    CaseTemplate,
    GeneratedCase,
    ScenarioOutline,
    SourceQuote,
    TestPointDraft,
    case_type_to_category,
    normalize_design_methods,
    normalize_priority,
    normalize_test_categories,
)
from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.core.trace import (
    build_trace_metadata,
    derive_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from deeptutor.runtime.agentic import (
    DispatchOutcome,
    LabeledStepResult,
    LabelProtocol,
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
    can_use_native_tool_calling,
    dispatch_tool_calls,
    run_agentic_loop,
    run_labeled_step,
)
from deeptutor.runtime.agentic.labels import find_inline_labels
from deeptutor.runtime.agentic.messages import assistant_message
from deeptutor.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    tool_error_message_factory,
)
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.config import parse_language
from deeptutor.services.config.loader import get_capability_params
from deeptutor.services.llm import get_llm_config, prepare_multimodal_messages
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.prompt.language import append_language_directive
from deeptutor.services.sandbox import exec_capability_available
from deeptutor.services.testcase.point_validator import validate_test_points
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)


SOURCE = "test_design"
FEATURE = "test_design"

STAGE_EXPLORING = "exploring"
STAGE_PLANNING = "planning"  # legacy alias; v2 uses modeling/extracting
STAGE_MODELING = "modeling"
STAGE_EXTRACTING = "extracting"
STAGE_GENERATING = "generating"

LABEL_THINK = "THINK"
LABEL_TOOL = "TOOL"
LABEL_FINISH = "FINISH"
LABEL_PLAN = "PLAN"

# Sub-trace metadata the frontend renders as cards / review items.
CALL_KIND_TEST_CASE = "test_case_emitted"
CALL_KIND_SCENARIO_MAP = "scenario_map_emitted"
CALL_KIND_TEST_POINT = "test_point_emitted"
TRACE_ROLE_TEST_CASE = "test_case"
TRACE_GROUP_CASES = "testcases"

_PROTOCOL_EXPLORE = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_PLAN = LabelProtocol(
    allowed=(LABEL_PLAN,),
    terminal=frozenset({LABEL_PLAN}),
    intermediate=frozenset(),
    final=frozenset(),
    tool_label=None,
)
_PROTOCOL_GENERATE = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_REPAIR = LabelProtocol(
    allowed=(LABEL_FINISH,),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset(),
    final=frozenset({LABEL_FINISH}),
    tool_label=None,
)

DEFAULT_MAX_EXPLORE_ITERATIONS = 8
DEFAULT_MAX_GENERATE_ITERATIONS_PER_CASE = 5
FINALIZATION_REPAIR_ATTEMPTS = 2

# Scenario modeling / extraction caps (v2).
DEFAULT_MAX_SCENARIOS = 8
DEFAULT_MAX_POINTS_PER_SCENARIO = 6

# 每用例保留的引用条数上限,以及批次级汇总的上限
_CASE_SOURCE_REFS_MAX = 20
_SUMMARY_SOURCES_MAX = 50
# 引用条目中保留的轻量字段
_SOURCE_REF_KEYS = ("type", "title", "kb_name", "page", "chunk_id", "score", "url")


class _PassthroughFormatDict(dict):
    """Missing keys render as their literal ``{name}`` instead of raising,
    so one absent placeholder never discards the rest of the substitution."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _compact_sources(
    sources: list[dict[str, Any]] | None,
    *,
    limit: int = _CASE_SOURCE_REFS_MAX,
) -> list[dict[str, Any]]:
    """压缩检索引用为轻量 dict 列表(保留存在的白名单键,去重,截断)。"""
    compacted: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        entry = {
            key: source[key]
            for key in _SOURCE_REF_KEYS
            if key in source and source[key] is not None
        }
        if not entry:
            continue
        marker = tuple(sorted((key, str(value)) for key, value in entry.items()))
        if marker in seen:
            continue
        seen.add(marker)
        compacted.append(entry)
        if len(compacted) >= limit:
            break
    return compacted


# Status-code-like enumerations (e.g. 1100002, 1000007) in a point's
# title/intent signal a multi-branch point — in auto mode each distinct
# branch gets its own case. Short codes like 200 are deliberately excluded:
# they appear in almost every point and would inflate everything.
_BRANCH_CODE_RE = re.compile(r"\b\d{5,7}\b")
# Hard ceiling for auto-sized replicas so one verbose point can't flood a run.
_AUTO_REPLICAS_MAX = 4


def _auto_replicas(point: dict[str, Any]) -> int:
    """Auto-size the cases-per-point count from the point's own content:
    boundary rules get the boundary rows (min/between/max → 3), decision
    tables and state machines get two variants (→ 2), and a point that
    enumerates several distinct expected branches (multiple status codes in
    its title/intent) gets one case per branch. Everything else gets one
    case. Capped at ``_AUTO_REPLICAS_MAX``."""
    methods = point.get("design_methods")
    if not isinstance(methods, list):
        methods = []
    if "boundary_value" in methods:
        base = 3
    elif "decision_table" in methods or "state_transition" in methods:
        base = 2
    else:
        base = 1
    text = f"{point.get('title') or ''} {point.get('intent') or ''}"
    branches = len(set(_BRANCH_CODE_RE.findall(text)))
    return min(max(base, branches), _AUTO_REPLICAS_MAX)


# Extraction weights by scenario flow kind: main flows carry the most test
# points, exception flows the fewest; the cross-cutting pass (None) sits in
# between — global contract points usually land there.
_FLOW_KIND_WEIGHTS = {"main": 3, "alternate": 2, "exception": 1}
_CROSS_CUTTING_WEIGHT = 2

# Auto-mode case blueprint: the planner may propose at most this many cases
# for a single point (server-enforced, the prompt is not trusted).
_BLUEPRINT_MAX_CASES_PER_POINT = 5
# Points included in one blueprint planning call (token bound).
_BLUEPRINT_MAX_POINTS = 60


def _blueprint_key(point: dict[str, Any]) -> str:
    """Stable key joining a point record to its blueprint plan (store rows
    key on ``id``; pseudo points from direct mode key on ``point_key``)."""
    return str(point.get("id") or point.get("point_key") or "")


def _allocate_point_budgets(
    targets: list["ScenarioOutline | None"],
    *,
    total_budget: int,
    max_per_target: int,
) -> list[int]:
    """Distribute the user's total point budget across extraction targets
    (one per scenario, plus the optional cross-cutting pass).

    Without this, every target extracted up to ``max_per_target`` points and
    the user's count was only a hint to the explore agent — an 8-scenario
    map could yield ~50 points for a count of 10. Here the count becomes a
    real ceiling: each target gets a weighted share (largest-remainder
    split, floor of 1, capped at ``max_per_target``); when the budget is
    smaller than the target count, the highest-weight targets get 1 point
    each and the rest get 0 (skipped).
    """
    n = len(targets)
    if n == 0:
        return []
    budget = max(1, int(total_budget))
    weights = [
        _CROSS_CUTTING_WEIGHT
        if t is None
        else _FLOW_KIND_WEIGHTS.get(t.flow_kind, 2)
        for t in targets
    ]
    if budget < n:
        order = sorted(range(n), key=lambda i: (-weights[i], i))
        budgets = [0] * n
        for i in order[:budget]:
            budgets[i] = 1
        return budgets
    total_weight = sum(weights)
    raw = [budget * w / total_weight for w in weights]
    budgets = [max(1, int(r)) for r in raw]
    surplus = budget - sum(budgets)
    by_fraction = sorted(
        range(n), key=lambda i: (-(raw[i] - int(raw[i])), -weights[i], i)
    )
    i = 0
    while surplus > 0:
        budgets[by_fraction[i % n]] += 1
        surplus -= 1
        i += 1
    return [min(b, max_per_target) for b in budgets]


class TestCasePipeline:
    """One-shot orchestrator: instantiate per run, call :meth:`run` once."""

    def __init__(
        self,
        *,
        language: str = "en",
        kb_names: list[str] | None = None,
        enabled_tools: list[str] | None = None,
        max_explore_iterations: int = DEFAULT_MAX_EXPLORE_ITERATIONS,
        max_generate_iterations_per_case: int = DEFAULT_MAX_GENERATE_ITERATIONS_PER_CASE,
    ) -> None:
        self.language = parse_language(language)
        # Every mounted knowledge base; PageIndex tools attach only when
        # exactly one is mounted (its tool context is per-library).
        self.kb_names = [n.strip() for n in (kb_names or []) if n and n.strip()]
        self.kb_name = self.kb_names[0] if len(self.kb_names) == 1 else None
        self.enabled_tools = list(enabled_tools or [])
        self.max_explore_iterations = max(1, int(max_explore_iterations))
        self.max_generate_iterations_per_case = max(1, int(max_generate_iterations_per_case))

        self._budgets = get_capability_params("testcase")

        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        self.client_config = LLMClientConfig(
            binding=self.binding,
            model=self.model,
            api_key=getattr(self.llm_config, "api_key", None),
            base_url=getattr(self.llm_config, "base_url", None),
            api_version=getattr(self.llm_config, "api_version", None),
            extra_headers=getattr(self.llm_config, "extra_headers", None) or None,
            reasoning_effort=self.reasoning_effort,
            wire_api=getattr(self.llm_config, "wire_api", None) or "auto",
            api_format=getattr(self.llm_config, "api_format", None) or "auto",
        )

        self.registry = get_tool_registry()
        self.usage = UsageTracker(model=self.model)
        self._optional_tools = default_optional_tools()
        self._temperature = 0.4
        # 探索阶段检索到的引用(轻量格式),run 开始时重置
        self._explore_sources: list[dict[str, Any]] = []
        # Whether the explore loop actually queried a mounted KB (rag /
        # PageIndex). The unrelated-relevance safety net reads this: a
        # "material is unrelated" verdict from an agent that never searched
        # the knowledge base is not trustworthy.
        self._retrieval_used = False

        try:
            self._prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="testcase",
                    agent_name="pipeline",
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load testcase pipeline prompts: %s", exc)
            self._prompts = {}

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------
    async def run_analysis(
        self,
        *,
        context: UnifiedContext,
        objective: str,
        source_briefing: str = "",
        num_points: int = 20,
        case_types: list[str] | None = None,
        priority_hint: str = "",
        attachments: list[Attachment] | None = None,
        reuse_exploration: dict[str, str] | None = None,
        max_scenarios: int = DEFAULT_MAX_SCENARIOS,
        max_points_per_scenario: int = DEFAULT_MAX_POINTS_PER_SCENARIO,
        next_step: str = "analysis",
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Phases 1+2: explore → model scenarios → extract points → validate.

        Returns ``{"overview", "scenarios", "points", "exploration_trace",
        "finish_text"}`` — the router persists them (analysis batch +
        scenarios + points) and, in review mode, waits for the human gate
        before calling :meth:`run_generate`.

        ``reuse_exploration`` (``{"trace", "finish_text"}``) skips phase 1
        entirely — the router passes it when the source snapshot hash matches
        an earlier analysis, making re-extraction cheap.
        """
        attachments = list(attachments or [])
        image_attachments = [a for a in attachments if getattr(a, "type", "") == "image"]
        allowed_categories = normalize_test_categories(case_types)
        # Legacy 8-value case types from older clients fold into categories.
        if not allowed_categories and case_types:
            allowed_categories = normalize_test_categories(
                [case_type_to_category(t) for t in case_types]
            )
        priority = normalize_priority(priority_hint) if priority_hint else ""
        self._explore_sources = []

        client = build_openai_client(self.client_config)
        try:
            await self._prepare_pageindex_tools()
            briefing = source_briefing.strip()
            self._retrieval_used = False

            # Phases 1+2a run in a bounded retry: when the modeler judges the
            # material unrelated to the objective but the explore loop never
            # queried the mounted knowledge base, the verdict rests on an
            # incomplete search — re-explore once with an explicit directive
            # to query the KB before concluding anything.
            pending_reuse = reuse_exploration
            explore_directive = ""
            for attempt in range(2):
                # ----- Phase 1: Explore (or reuse a cached trace) -----
                if pending_reuse is not None:
                    exploration_trace = pending_reuse.get("trace") or self._t(
                        "empty.no_exploration_trace"
                    )
                    finish_text = pending_reuse.get("finish_text") or ""
                    # Keep the stage visible even though the expensive loop is
                    # skipped — a silent skip reads as "research never ran".
                    # Replay the cached summary so the stage still has content.
                    async with stream.stage(STAGE_EXPLORING, source=SOURCE):
                        if finish_text:
                            await stream.content(finish_text, source=SOURCE, stage=STAGE_EXPLORING)
                        await stream.progress(
                            self._t("notices.explore_reused"),
                            source=SOURCE,
                            stage=STAGE_EXPLORING,
                        )
                else:
                    async with stream.stage(STAGE_EXPLORING, source=SOURCE):
                        finish_text, exploration_trace = await self._explore(
                            context=context,
                            objective=objective,
                            source_briefing=briefing,
                            num_cases=num_points,
                            image_attachments=image_attachments,
                            # The preface's closing sentence names what actually
                            # happens next (review mode: extraction only; direct
                            # mode: extraction + generation).
                            next_step_note=self._t(f"explore.next_{next_step}"),
                            extra_directive=explore_directive,
                            stream=stream,
                            client=client,
                        )

                # ----- Phase 2a: Model the business scenario tree -----
                async with stream.stage(STAGE_MODELING, source=SOURCE):
                    overview, scenarios, relevance = await self._model_scenarios(
                        objective=objective,
                        source_briefing=briefing,
                        exploration_trace=exploration_trace,
                        max_scenarios=max_scenarios,
                        stream=stream,
                        client=client,
                    )

                if (
                    relevance.get("status") == "unrelated"
                    and attempt == 0
                    and self.kb_names
                    and not self._retrieval_used
                ):
                    await stream.progress(
                        self._t(
                            "notices.explore_retry_no_retrieval",
                            default=(
                                "调研阶段未检索知识库就直接收尾了；正在针对测试目标强制检索后重试。"
                                if self.language == "zh"
                                else "The explore phase finished without querying the "
                                "knowledge base; retrying with a forced KB search."
                            ),
                        ),
                        source=SOURCE,
                        stage=STAGE_EXPLORING,
                        metadata={"trace_kind": "warning"},
                    )
                    pending_reuse = None
                    explore_directive = self._t("explore.retry_directive")
                    continue
                break

            # Relevance gate: when the modeler finds NO overlap between the
            # test objective and the retrieved material, the run must surface
            # that and produce zero points — extracting anyway would generate
            # points from content the user never asked about.
            if relevance.get("status") == "unrelated":
                notice = self._t(
                    "notices.objective_unrelated",
                    default=(
                        "检索到的素材与测试目标无关，未生成任何测试点。"
                        "请调整测试目标或更换/补充知识库后重试。"
                        if self.language == "zh"
                        else "The retrieved material is unrelated to the test "
                        "objective; no test points were generated. Adjust the "
                        "objective or mount a different knowledge base and retry."
                    ),
                )
                reason = str(relevance.get("reason") or "").strip()
                await stream.progress(
                    notice,
                    source=SOURCE,
                    stage=STAGE_MODELING,
                    metadata={"trace_kind": "warning"},
                )
                await stream.content(
                    f"⚠️ {notice}" + (f"\n\n{reason}" if reason else "")
                    if self.language == "zh"
                    else f"⚠ {notice}" + (f"\n\n{reason}" if reason else ""),
                    source=SOURCE,
                    stage=STAGE_MODELING,
                )
                return {
                    "overview": overview,
                    "scenarios": [],
                    "points": [],
                    "exploration_trace": exploration_trace,
                    "finish_text": finish_text,
                    "sources": list(self._explore_sources),
                    "relevance": relevance,
                }

            await self._emit_scenario_map(stream, scenarios)
            if relevance.get("status") == "partial":
                await stream.progress(
                    self._t(
                        "notices.objective_partial",
                        reason=str(relevance.get("reason") or "").strip(),
                        default=(
                            f"部分素材与测试目标无关，已忽略：{relevance.get('reason') or ''}"
                            if self.language == "zh"
                            else "Some material is unrelated to the test objective "
                            f"and was ignored: {relevance.get('reason') or ''}"
                        ),
                    ),
                    source=SOURCE,
                    stage=STAGE_MODELING,
                    metadata={"trace_kind": "warning"},
                )

            # ----- Phase 2b: Extract test points per scenario -----
            points: list[TestPointDraft] = []
            async with stream.stage(STAGE_EXTRACTING, source=SOURCE):
                # One extraction pass per scenario, plus one for cross-cutting
                # (scenario-less) concerns when there is more than one scenario.
                targets: list[ScenarioOutline | None] = list(scenarios)
                if len(scenarios) > 1:
                    targets.append(None)
                # The user's count is the *total* point budget — split it
                # across targets instead of letting each scenario extract up
                # to the per-scenario ceiling (which ignored the count).
                budgets = _allocate_point_budgets(
                    targets,
                    total_budget=num_points,
                    max_per_target=max_points_per_scenario,
                )
                for target, budget in zip(targets, budgets):
                    if budget <= 0:
                        await stream.progress(
                            self._t(
                                "notices.extract_budget_skipped",
                                name=target.name if target else "",
                            ),
                            source=SOURCE,
                            stage=STAGE_EXTRACTING,
                            metadata={"trace_kind": "warning"},
                        )
                        continue
                    extracted = await self._extract_points(
                        scenario=target,
                        objective=objective,
                        source_briefing=briefing,
                        exploration_trace=exploration_trace,
                        allowed_categories=allowed_categories,
                        priority_hint=priority,
                        max_points=budget,
                        previous_titles=[p.title for p in points],
                        start_index=len(points),
                        stream=stream,
                        client=client,
                    )
                    points.extend(extracted)
                    if not extracted:
                        await stream.progress(
                            self._t("notices.extract_empty"),
                            source=SOURCE,
                            stage=STAGE_EXTRACTING,
                            metadata={"trace_kind": "warning"},
                        )

            # ----- Deterministic validation (quotes, dedup, heuristics) -----
            # The corpus is the source briefing **plus the exploration trace**:
            # KB/PageIndex material reaches the model through tool results in
            # the trace, never through the briefing, so quotes grounded in
            # retrieval can only verify against the trace.
            corpus = "\n\n".join(p for p in (briefing, exploration_trace) if p) or objective
            validate_test_points(points, corpus=corpus)
            for index, point in enumerate(points):
                await self._emit_test_point(stream, point, index=index, total=len(points))

            return {
                "overview": overview,
                "scenarios": [s.to_dict() for s in scenarios],
                "points": [p.to_dict() for p in points],
                "exploration_trace": exploration_trace,
                "finish_text": finish_text,
                "sources": list(self._explore_sources),
                "relevance": relevance,
            }
        except Exception as exc:
            logger.exception("TestCasePipeline.run_analysis failed: %s", exc)
            await self._emit_visible_failure(stream, exc)
            raise

    async def run_generate(
        self,
        *,
        context: UnifiedContext,
        objective: str,
        points: list[dict[str, Any]],
        cases_per_point: int = 1,
        exploration_trace: str = "",
        analysis: str = "",
        attachments: list[Attachment] | None = None,
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Phase 3: expand approved test points into full test cases.

        ``points`` are store-row dicts (``id`` + content fields); each yields
        ``cases_per_point`` cases linked back via ``point_ids``. The
        requirement traceability on every case is assembled server-side from
        the point's quotes.
        """
        attachments = list(attachments or [])
        image_attachments = [a for a in attachments if getattr(a, "type", "") == "image"]
        # cases_per_point <= 0 → auto: size each point from its own content
        # (design methods + enumerated branches) via _auto_replicas.
        per_point = max(0, min(int(cases_per_point or 0), 5))

        client = build_openai_client(self.client_config)
        try:
            await self._prepare_pageindex_tools()

            cases: list[GeneratedCase] = []
            async with stream.stage(STAGE_GENERATING, source=SOURCE):
                # Auto mode: one planning call sizes every point — which
                # design methods, how many cases, and each case's coverage
                # angle — driven by the point's own content. Falls back to
                # the _auto_replicas heuristic when planning yields nothing.
                blueprints: dict[str, list[dict[str, str]]] = {}
                if per_point <= 0 and points:
                    blueprints = await self._plan_case_blueprints(
                        points=points,
                        objective=objective,
                        exploration_trace=exploration_trace,
                        stream=stream,
                        client=client,
                    )

                # Flatten (point × planned cases) into generation tasks.
                tasks: list[tuple[dict[str, Any], CaseTemplate]] = []
                for point in points:
                    if per_point > 0:
                        specs: list[dict[str, str]] | None = None
                        replicas = per_point
                    else:
                        specs = blueprints.get(_blueprint_key(point))
                        replicas = len(specs) if specs else _auto_replicas(point)
                    for replica in range(replicas):
                        spec = specs[replica] if specs else None
                        tasks.append(
                            (point, self._point_to_template(point, replica=replica, spec=spec))
                        )

                for index, (point, template) in enumerate(tasks):
                    case = await self._generate_one(
                        template=template,
                        point=point,
                        case_number=index + 1,
                        total_cases=len(tasks),
                        exploration_trace=exploration_trace
                        or self._t("empty.no_exploration_trace"),
                        analysis=analysis,
                        points=points,
                        previous_cases=cases,
                        image_attachments=image_attachments,
                        context=context,
                        stream=stream,
                        client=client,
                    )
                    await self._emit_test_case(
                        stream=stream,
                        case=case,
                        index=index,
                        total=len(tasks),
                    )
                    cases.append(case)

            result_payload = self._build_result_payload(
                points, cases, analysis=analysis, finish_text=""
            )
            await emit_capability_result(stream, result_payload, source=SOURCE, usage=self.usage)
            return result_payload
        except Exception as exc:
            logger.exception("TestCasePipeline.run_generate failed: %s", exc)
            await self._emit_visible_failure(stream, exc)
            raise

    async def run(
        self,
        *,
        context: UnifiedContext,
        objective: str,
        source_briefing: str = "",
        num_cases: int = 10,
        case_types: list[str] | None = None,
        per_type_counts: dict[str, int] | None = None,
        priority_hint: str = "",
        attachments: list[Attachment] | None = None,
        templates_override: list[CaseTemplate] | None = None,
        stream: StreamBus,
    ) -> dict[str, Any]:
        """One-shot direct mode: analysis (auto-approve) + generation chained.

        ``templates_override`` skips analysis (mimic-style generation from
        caller-built templates, converted to pseudo test points).
        """
        if templates_override is not None:
            pseudo_points = [
                {
                    "id": 0,
                    "point_key": t.case_id,
                    "title": t.title,
                    "intent": "",
                    "module": t.module,
                    "test_category": case_type_to_category(t.case_type),
                    "design_methods": [t.design_method],
                    "priority_suggested": t.priority,
                    "type_payload": {},
                    "source_quotes": [],
                    "reference_case": t.reference_case if t.source == "existing" else None,
                }
                for t in templates_override
            ]
            return await self.run_generate(
                context=context,
                objective=objective,
                points=pseudo_points,
                attachments=attachments,
                stream=stream,
            )

        analysis_result = await self.run_analysis(
            context=context,
            objective=objective,
            source_briefing=source_briefing,
            num_points=num_cases,
            case_types=case_types,
            priority_hint=priority_hint,
            attachments=attachments,
            next_step="generate",
            stream=stream,
        )
        points = list(analysis_result.get("points") or [])
        if not points:
            relevance = analysis_result.get("relevance") or {}
            if relevance.get("status") == "unrelated":
                raise RuntimeError(
                    self._t(
                        "notices.objective_unrelated",
                        default=(
                            "检索到的素材与测试目标无关，未生成任何测试点。"
                            "请调整测试目标或更换/补充知识库后重试。"
                            if self.language == "zh"
                            else "The retrieved material is unrelated to the test "
                            "objective; no test points were generated."
                        ),
                    )
                )
            raise RuntimeError(self._t("notices.plan_unusable"))
        result = await self.run_generate(
            context=context,
            objective=objective,
            points=points,
            exploration_trace=str(analysis_result.get("exploration_trace") or ""),
            analysis=str(analysis_result.get("overview") or ""),
            attachments=attachments,
            stream=stream,
        )
        result["analysis_batch"] = {
            "scenarios": analysis_result.get("scenarios") or [],
            "points": points,
        }
        return result

    # ------------------------------------------------------------------
    # Phase 1: Explore
    # ------------------------------------------------------------------
    async def _explore(
        self,
        *,
        context: UnifiedContext,
        objective: str,
        source_briefing: str,
        num_cases: int,
        image_attachments: list[Attachment],
        next_step_note: str = "",
        extra_directive: str = "",
        stream: StreamBus,
        client: Any,
    ) -> tuple[str, str]:
        """Drive Phase 1; return ``(finish_text, exploration_trace)``."""
        system_prompt = self._t(
            "explore.system",
            kb_note=self._kb_system_note(),
            tool_list=self._tool_list_text(context),
            num_cases=num_cases,
            next_step_note=next_step_note
            or self._t("explore.next_generate", default="Now generating test cases."),
        )
        from deeptutor.agents._shared.workspace_prompt import workspace_system_note

        workspace_note = workspace_system_note(context, language=self.language)
        if workspace_note:
            system_prompt = f"{system_prompt}\n\n{workspace_note}"
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "explore.user_template",
            objective=objective,
            source_briefing=source_briefing or self._t("empty.no_source_briefing"),
            num_cases=num_cases,
        )
        if extra_directive.strip():
            # Server-issued correction (e.g. the previous explore never
            # queried the mounted KB) — appended AFTER the template so it
            # reads as the latest instruction, not part of the static brief.
            user_prompt = f"{user_prompt}\n\n{extra_directive.strip()}"
        messages = self._build_system_user_messages(
            system_prompt, user_prompt, image_attachments=image_attachments
        )
        initial_message_count = len(messages)

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )

        host = _ExploreLoopHost(pipeline=self, stream=stream, context=context, client=client)
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_EXPLORE,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["answering"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            max_iterations=self.max_explore_iterations,
            host=host,
            usage=self.usage,
            stream_body_live=True,
            eager_sub_trace=True,
        )
        finish_text = (outcome.final_text or "").strip()
        # 探索阶段检索到的引用,汇总进批次级 summary 供引用展示
        self._explore_sources = _compact_sources(
            outcome.sources, limit=_SUMMARY_SOURCES_MAX
        )
        exploration_trace = self._render_exploration_trace(
            outcome.messages[initial_message_count:],
            finish_text=finish_text,
        )
        return finish_text, exploration_trace

    # ------------------------------------------------------------------
    # Phase 2a: Model scenarios
    # ------------------------------------------------------------------
    async def _model_scenarios(
        self,
        *,
        objective: str,
        source_briefing: str,
        exploration_trace: str,
        max_scenarios: int,
        stream: StreamBus,
        client: Any,
    ) -> tuple[str, list[ScenarioOutline], dict[str, str]]:
        system_prompt = self._t("model.system", max_scenarios=max_scenarios)
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "model.user_template",
            objective=objective,
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            source_briefing=source_briefing or self._t("empty.no_source_briefing"),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root="testcase-model",
            label=self._t("labels.model", default="Model scenarios"),
            stage=STAGE_MODELING,
            call_kind="llm_planning",
            trace_role="plan",
            trace_group="plan",
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_PLAN,
            stream=stream,
            stage=STAGE_MODELING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["modeling"]["max_tokens"],
        )
        if step.reasoning_only:
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_PLAN,
                stream=stream,
                stage=STAGE_MODELING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["modeling"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        overview, scenarios, relevance = self._parse_scenario_map(
            step.text, max_scenarios=max_scenarios
        )
        if relevance.get("status") == "unrelated":
            # The contract forbids scenarios under "unrelated"; enforce it
            # server-side and skip the umbrella fallback — extracting from an
            # off-target corpus is exactly the failure this gate exists for.
            return overview, [], relevance
        if not scenarios:
            # Fall back to one umbrella scenario so extraction can still run
            # off the exploration trace alone.
            await stream.progress(
                self._t("notices.model_unusable"),
                source=SOURCE,
                stage=STAGE_MODELING,
                metadata={"trace_kind": "warning"},
            )
            scenarios = [
                ScenarioOutline(
                    scenario_key="sc_1",
                    name=objective.strip()[:80] or "Overall",
                    flow_kind="main",
                )
            ]
        return overview, scenarios, relevance

    @staticmethod
    def _parse_scenario_map(
        raw: str, *, max_scenarios: int
    ) -> tuple[str, list[ScenarioOutline], dict[str, str]]:
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict) or not data:
            return "", [], {"status": "relevant", "reason": ""}
        overview = str(data.get("overview") or data.get("analysis") or "")
        relevance = TestCasePipeline._parse_relevance(data.get("relevance"))
        raw_items = data.get("scenarios")
        if not isinstance(raw_items, list):
            return overview, [], relevance
        scenarios: list[ScenarioOutline] = []
        seen_keys: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            key = str(item.get("scenario_key") or f"sc_{len(scenarios) + 1}").strip()
            if key in seen_keys:
                key = f"sc_{len(scenarios) + 1}"
            seen_keys.add(key)
            flow_kind = str(item.get("flow_kind") or "main").strip().lower()
            actors = item.get("actors")
            edge_flows = item.get("edge_flows")
            scenarios.append(
                ScenarioOutline(
                    scenario_key=key,
                    name=name,
                    module=str(item.get("module") or "").strip(),
                    flow_kind=flow_kind if flow_kind in ("main", "alternate", "exception") else "main",
                    actors=[str(a) for a in actors if a] if isinstance(actors, list) else [],
                    main_flow=str(item.get("main_flow") or "").strip(),
                    edge_flows=[str(f) for f in edge_flows if f]
                    if isinstance(edge_flows, list)
                    else [],
                )
            )
            if len(scenarios) >= max_scenarios:
                break
        if relevance.get("status") == "unrelated":
            # The prompt is not trusted: an "unrelated" verdict with a
            # non-empty scenario list is a contradiction — the verdict wins.
            return overview, [], relevance
        return overview, scenarios, relevance

    @staticmethod
    def _parse_relevance(raw: Any) -> dict[str, str]:
        """Normalize the modeler's objective-vs-material verdict.

        Absent/invalid values default to ``relevant`` so a model that ignores
        the new contract field degrades to the old behaviour instead of
        silently producing nothing.
        """
        if not isinstance(raw, dict):
            return {"status": "relevant", "reason": ""}
        status = str(raw.get("status") or "").strip().lower()
        if status not in {"relevant", "partial", "unrelated"}:
            status = "relevant"
        return {"status": status, "reason": str(raw.get("reason") or "").strip()}

    # ------------------------------------------------------------------
    # Phase 2b: Extract test points
    # ------------------------------------------------------------------
    async def _extract_points(
        self,
        *,
        scenario: ScenarioOutline | None,
        objective: str,
        source_briefing: str,
        exploration_trace: str,
        allowed_categories: list[str],
        priority_hint: str,
        max_points: int,
        start_index: int,
        previous_titles: list[str] | None = None,
        stream: StreamBus,
        client: Any,
    ) -> list[TestPointDraft]:
        if self.language == "zh":
            priority_line = (
                f"用户指定了优先级倾向:所有点使用 {priority_hint}。"
                if priority_hint
                else "按测试点重要性分配,P0/P1 应占多数。"
            )
        else:
            priority_line = (
                f"The user pinned a priority: every point uses {priority_hint}."
                if priority_hint
                else "Assign by importance; P0/P1 should dominate."
            )
        system_prompt = self._t(
            "extract.system",
            max_points=max_points,
            priority_hint_line=priority_line,
        )
        system_prompt = append_language_directive(system_prompt, self.language)
        # Earlier extraction passes' titles — the prompt forbids repeating
        # them, which is what stops shared contract points (response
        # envelope, token rules) from being re-extracted per status code.
        titles = [str(t).strip() for t in (previous_titles or []) if str(t).strip()]
        previous_block = (
            "\n".join(f"- {t}" for t in titles[:50])
            if titles
            else self._t("empty.no_previous_points")
        )
        user_prompt = self._t(
            "extract.user_template",
            objective=objective,
            scenario_block=self._render_scenario_block(scenario, objective),
            previous_points_block=previous_block,
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            source_briefing=source_briefing or self._t("empty.no_source_briefing"),
            max_points=max_points,
            allowed_categories=(
                ", ".join(f"``{c}``" for c in allowed_categories)
                if allowed_categories
                else "any"
            ),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        trace_root = (
            f"testcase-extract-{scenario.scenario_key}" if scenario else "testcase-extract-all"
        )
        iter_meta = self._build_simple_trace_meta(
            call_id_root=trace_root,
            label=self._t("labels.extract", default="Extract test points"),
            stage=STAGE_EXTRACTING,
            call_kind="llm_planning",
            trace_role="plan",
            trace_group="plan",
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_PLAN,
            stream=stream,
            stage=STAGE_EXTRACTING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["extracting"]["max_tokens"],
        )
        if step.reasoning_only:
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_PLAN,
                stream=stream,
                stage=STAGE_EXTRACTING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["extracting"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        return self._parse_points(
            step.text,
            scenario=scenario,
            allowed_categories=allowed_categories,
            priority_hint=priority_hint,
            max_points=max_points,
            start_index=start_index,
            exclude_titles={str(t).strip().lower() for t in (previous_titles or [])},
        )

    @staticmethod
    def _parse_points(
        raw: str,
        *,
        scenario: ScenarioOutline | None,
        allowed_categories: list[str],
        priority_hint: str,
        max_points: int,
        start_index: int,
        exclude_titles: set[str] | None = None,
    ) -> list[TestPointDraft]:
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict) or not data:
            return []
        raw_items = data.get("points")
        if not isinstance(raw_items, list):
            raw_items = data.get("templates") if isinstance(data.get("templates"), list) else []

        allowed_set: frozenset[str] = (
            frozenset(allowed_categories) if allowed_categories else VALID_TEST_CATEGORIES
        )
        fallback_category = (
            DEFAULT_TEST_CATEGORY
            if DEFAULT_TEST_CATEGORY in allowed_set
            else next(iter(allowed_set), DEFAULT_TEST_CATEGORY)
        )

        points: list[TestPointDraft] = []
        seen_titles: set[str] = set(exclude_titles or ())
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title or title.lower() in seen_titles:
                continue
            seen_titles.add(title.lower())

            category_raw = str(item.get("test_category") or item.get("case_type") or "")
            category = category_raw.strip().lower()
            if category not in allowed_set:
                category = case_type_to_category(category)
            if category not in allowed_set:
                category = fallback_category

            quotes: list[SourceQuote] = []
            for raw_quote in item.get("source_quotes") or []:
                quote = SourceQuote.from_dict(raw_quote)
                if quote is not None:
                    quotes.append(quote)

            automation = item.get("automation_candidate")
            try:
                confidence = float(item.get("confidence", 0.5))
            except (TypeError, ValueError):
                confidence = 0.5
            confidence = max(0.0, min(1.0, confidence))

            points.append(
                TestPointDraft(
                    point_key=f"tp_{start_index + len(points) + 1}",
                    title=title,
                    intent=str(item.get("intent") or "").strip(),
                    module=str(item.get("module") or "").strip()
                    or (scenario.module if scenario else ""),
                    scenario_key=scenario.scenario_key if scenario else "",
                    test_category=category,
                    design_methods=normalize_design_methods(
                        item.get("design_methods")
                        or ([item.get("design_method")] if item.get("design_method") else [])
                    ),
                    priority_suggested=normalize_priority(
                        priority_hint or str(item.get("priority_suggested") or item.get("priority") or "")
                    ),
                    type_payload=item.get("type_payload")
                    if isinstance(item.get("type_payload"), dict)
                    else {},
                    automation_candidate=dict(automation)
                    if isinstance(automation, dict)
                    else {},
                    confidence=confidence,
                    source_quotes=quotes,
                )
            )
            if len(points) >= max_points:
                break
        return points

    # ------------------------------------------------------------------
    # Analysis-phase emission (scenario map + per-point review items)
    # ------------------------------------------------------------------
    async def _emit_scenario_map(
        self, stream: StreamBus, scenarios: list[ScenarioOutline]
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id("testcase-scenario-map"),
            phase=STAGE_MODELING,
            label=self._t("labels.model", default="Model scenarios"),
            call_kind=CALL_KIND_SCENARIO_MAP,
            trace_role="plan",
            trace_group="plan",
            scenarios=[s.to_dict() for s in scenarios],
        )
        await stream.content(
            "",
            source=SOURCE,
            stage=STAGE_MODELING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    async def _emit_test_point(
        self, stream: StreamBus, point: TestPointDraft, *, index: int, total: int
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id(f"testcase-point-{index + 1}"),
            phase=STAGE_EXTRACTING,
            label=f"{self._t('labels.extract', default='Extract test points')} {index + 1}",
            call_kind=CALL_KIND_TEST_POINT,
            trace_id=point.point_key,
            trace_role="plan",
            trace_group="plan",
            point_index=index,
            total_points=total,
            test_point=point.to_dict(),
        )
        await stream.content(
            "",
            source=SOURCE,
            stage=STAGE_EXTRACTING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # Test-point → generation task helpers
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Auto-mode case blueprint (per-point method/count/angle planning)
    # ------------------------------------------------------------------
    async def _plan_case_blueprints(
        self,
        *,
        points: list[dict[str, Any]],
        objective: str,
        exploration_trace: str,
        stream: StreamBus,
        client: Any,
    ) -> dict[str, list[dict[str, str]]]:
        """One LLM call that sizes every point: which design methods, how
        many cases, and each case's coverage angle — driven by the point's
        own content rather than a fixed method→count mapping. Returns {}
        on any failure; the caller then falls back to the deterministic
        ``_auto_replicas`` heuristic."""
        try:
            system_prompt = self._t("blueprint.system")
            system_prompt = append_language_directive(system_prompt, self.language)
            user_prompt = self._t(
                "blueprint.user_template",
                objective=objective,
                points_block=self._render_blueprint_points_block(points),
                exploration_trace=exploration_trace
                or self._t("empty.no_exploration_trace"),
            )
            messages = self._build_system_user_messages(system_prompt, user_prompt)
            iter_meta = self._build_simple_trace_meta(
                call_id_root="testcase-blueprint",
                label=self._t("labels.case_plan", default="Case blueprint"),
                stage=STAGE_GENERATING,
                call_kind="llm_planning",
                trace_role="plan",
                trace_group="plan",
            )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_PLAN,
                stream=stream,
                stage=STAGE_GENERATING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["modeling"]["max_tokens"],
            )
            plans = self._parse_case_blueprints(step.text, points)
        except Exception as exc:
            logger.warning("Case blueprint planning failed (%s); heuristic fallback", exc)
            plans = {}
        if not plans:
            await stream.progress(
                self._t("notices.blueprint_fallback"),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "warning"},
            )
        return plans

    @staticmethod
    def _render_blueprint_points_block(points: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        for point in points[:_BLUEPRINT_MAX_POINTS]:
            methods = point.get("design_methods")
            method_text = (
                ", ".join(str(m) for m in methods)
                if isinstance(methods, list) and methods
                else "-"
            )
            lines.append(
                f"- point_key: {_blueprint_key(point)}\n"
                f"  title: {str(point.get('title') or '').strip()}\n"
                f"  intent: {str(point.get('intent') or '').strip()}\n"
                f"  module: {str(point.get('module') or '').strip()}\n"
                f"  test_category: {str(point.get('test_category') or '').strip()}\n"
                f"  priority: {str(point.get('priority_suggested') or '').strip()}\n"
                f"  design_methods: {method_text}"
            )
        return "\n".join(lines)

    @staticmethod
    def _parse_case_blueprints(
        raw: str, points: list[dict[str, Any]]
    ) -> dict[str, list[dict[str, str]]]:
        """Validate the planner's JSON: unknown point keys are dropped,
        methods outside the valid set are discarded, and each point is
        clamped to ``_BLUEPRINT_MAX_CASES_PER_POINT`` cases. The model is
        not trusted to comply with any of these."""
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict) or not data:
            return {}
        raw_plans = data.get("plans")
        if not isinstance(raw_plans, list):
            return {}
        known = {_blueprint_key(p) for p in points}
        plans: dict[str, list[dict[str, str]]] = {}
        for item in raw_plans:
            if not isinstance(item, dict):
                continue
            key = str(item.get("point_key") or "").strip()
            if key not in known or key in plans:
                continue
            raw_cases = item.get("cases")
            if not isinstance(raw_cases, list):
                continue
            specs: list[dict[str, str]] = []
            for raw_case in raw_cases:
                if not isinstance(raw_case, dict):
                    continue
                method = str(raw_case.get("design_method") or "").strip().lower()
                if method not in VALID_DESIGN_METHODS:
                    continue
                specs.append(
                    {
                        "design_method": method,
                        "focus": str(raw_case.get("focus") or "").strip()[:200],
                    }
                )
                if len(specs) >= _BLUEPRINT_MAX_CASES_PER_POINT:
                    break
            if specs:
                plans[key] = specs
        return plans

    @staticmethod
    def _point_to_template(
        point: dict[str, Any],
        *,
        replica: int = 0,
        spec: dict[str, str] | None = None,
    ) -> CaseTemplate:
        """Adapt a test-point record into the CaseTemplate the generate
        phase's loop host keys on (ids, trace prefixes). ``spec`` is the
        blueprint planner's per-case decision (design method + coverage
        angle); without it the point's first design method is used."""
        point_id = point.get("id") or 0
        key = str(point.get("point_key") or f"tp_{point_id or 'x'}")
        case_id = f"{key}_{replica + 1}" if replica else key
        methods = point.get("design_methods")
        method = methods[0] if isinstance(methods, list) and methods else DEFAULT_DESIGN_METHOD
        focus = ""
        if spec:
            planned_method = str(spec.get("design_method") or "").strip().lower()
            if planned_method in VALID_DESIGN_METHODS:
                method = planned_method
            focus = str(spec.get("focus") or "").strip()[:200]
        return CaseTemplate(
            case_id=case_id,
            title=str(point.get("title") or ""),
            module=str(point.get("module") or ""),
            case_type=str(point.get("test_category") or DEFAULT_TEST_CATEGORY),
            priority=normalize_priority(str(point.get("priority_suggested") or "")),
            design_method=method,
            focus=focus,
            source="existing" if point.get("reference_case") else "custom",
            reference_case=point.get("reference_case"),
        )

    def _render_scenario_block(
        self, scenario: ScenarioOutline | None, objective: str
    ) -> str:
        if scenario is None:
            if self.language == "zh":
                return (
                    "跨场景/整体关注点(不属于任何单一业务场景):"
                    f"围绕测试目标「{objective.strip()[:120]}」提取全局性测试点"
                    "(如端到端链路、权限模型、数据一致性、非功能指标)。"
                )
            return (
                "Cross-cutting / overall concerns (not tied to one scenario): "
                f"extract global test points around the objective "
                f"\"{objective.strip()[:120]}\" (end-to-end journeys, permission "
                "model, data consistency, non-functional targets)."
            )
        lines = [
            f"- scenario_key: {scenario.scenario_key}",
            f"- name: {scenario.name}",
            f"- module: {scenario.module or self._t('empty.no_module')}",
            f"- flow_kind: {scenario.flow_kind}",
        ]
        if scenario.actors:
            lines.append(f"- actors: {', '.join(scenario.actors)}")
        if scenario.main_flow:
            lines.append(f"- main_flow: {scenario.main_flow}")
        for flow in scenario.edge_flows:
            lines.append(f"- edge_flow: {flow}")
        return "\n".join(lines)

    def _render_quotes_block(self, point: dict[str, Any]) -> str:
        quotes = point.get("source_quotes")
        if not isinstance(quotes, list) or not quotes:
            return self._t("empty.no_quotes")
        lines: list[str] = []
        for quote in quotes:
            if not isinstance(quote, dict):
                continue
            text = str(quote.get("quote") or "").strip()
            if not text:
                continue
            title = str(quote.get("source_title") or "").strip()
            locator = quote.get("locator") if isinstance(quote.get("locator"), dict) else {}
            page = locator.get("page")
            origin = title or ("源素材" if self.language == "zh" else "source material")
            if page not in (None, ""):
                origin += f" p.{page}"
            lines.append(f"- [{origin}] 「{text}」" if self.language == "zh" else f"- [{origin}] \"{text}\"")
        return "\n".join(lines) if lines else self._t("empty.no_quotes")

    # ------------------------------------------------------------------
    # Phase 3: Generate (one case)
    # ------------------------------------------------------------------
    async def _generate_one(
        self,
        *,
        template: CaseTemplate,
        point: dict[str, Any],
        case_number: int,
        total_cases: int,
        exploration_trace: str,
        analysis: str,
        points: list[dict[str, Any]],
        previous_cases: list[GeneratedCase],
        image_attachments: list[Attachment],
        context: UnifiedContext,
        stream: StreamBus,
        client: Any,
    ) -> GeneratedCase:
        system_prompt = self._t(
            "case_step.system",
            case_number=case_number,
            total_cases=total_cases,
            kb_note=self._kb_system_note(),
            tool_list=self._tool_list_text(context),
        )
        system_prompt = append_language_directive(system_prompt, self.language)
        methods = point.get("design_methods")
        # Blueprint-planned cases carry their own method + coverage angle;
        # unplanned cases show the point's full method list for context.
        design_method_text = (
            template.design_method
            if template.focus
            else (
                ", ".join(methods)
                if isinstance(methods, list) and methods
                else template.design_method
            )
        )
        focus_line = (
            self._t("case_step.focus_line", focus=template.focus)
            if template.focus
            else ""
        )
        user_prompt = self._t(
            "case_step.user_template",
            case_id=template.case_id,
            title=template.title,
            intent=str(point.get("intent") or "").strip() or self._t("empty.no_intent"),
            module=template.module or self._t("empty.no_module"),
            case_type=template.case_type,
            priority=template.priority,
            design_method=design_method_text,
            focus_line=focus_line,
            quotes_block=self._render_quotes_block(point),
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            plan_summary=self._render_plan_summary(points, analysis=analysis),
            previous_cases=self._render_previous_cases(previous_cases),
            reference_block=self._render_reference_block(template),
        )
        messages = self._build_system_user_messages(
            system_prompt, user_prompt, image_attachments=image_attachments
        )

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )
        host = _GenerateLoopHost(
            pipeline=self,
            template=template,
            stream=stream,
            context=context,
            client=client,
        )
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_GENERATE,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["case_finish"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_GENERATING,
            max_iterations=self.max_generate_iterations_per_case,
            host=host,
            usage=self.usage,
            stream_body_live=False,
            eager_sub_trace=True,
        )
        payload = self._parse_case_payload(outcome.final_text)
        normalized = self._normalize_case_payload(template, payload)
        issues = self._collect_case_issues(template, normalized)
        if issues:
            await stream.progress(
                self._t("notices.repair_attempted"),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "warning"},
            )
            repaired = await self._repair_case_payload(
                template=template,
                payload=normalized,
                issues=issues,
                stream=stream,
                client=client,
            )
            if repaired:
                normalized = self._normalize_case_payload(template, repaired)
                issues = self._collect_case_issues(template, normalized)
            if issues:
                await stream.progress(
                    self._t("notices.repair_failed"),
                    source=SOURCE,
                    stage=STAGE_GENERATING,
                    metadata={"trace_kind": "warning"},
                )
        case = self._payload_to_case(template, normalized, issues=issues, point=point)
        # 用例生成期间检索到的引用:压缩后随用例落库,供前端引用展示
        source_refs = _compact_sources(outcome.sources)
        case.metadata["source_refs"] = source_refs
        case.source_ref = json.dumps(source_refs, ensure_ascii=False) if source_refs else ""
        return case

    async def _repair_case_payload(
        self,
        *,
        template: CaseTemplate,
        payload: dict[str, Any],
        issues: list[str],
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any] | None:
        system_prompt = append_language_directive(self._t("repair.system"), self.language)
        user_prompt = self._t(
            "repair.user_template",
            case_id=template.case_id,
            title=template.title,
            case_type=template.case_type,
            priority=template.priority,
            invalid_payload=json.dumps(payload, ensure_ascii=False, indent=2),
            issues=json.dumps(issues, ensure_ascii=False),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"testcase-repair-{template.case_id}",
            label=self._t("labels.repair", default="Repair case format"),
            stage=STAGE_GENERATING,
            call_kind="llm_reasoning",
            trace_role="thought",
            trace_group=TRACE_GROUP_CASES,
            case_id=template.case_id,
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_REPAIR,
            stream=stream,
            stage=STAGE_GENERATING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["repair"]["max_tokens"],
        )
        return self._parse_case_payload(step.text)

    # ------------------------------------------------------------------
    # Case payload parsing / validation / normalization
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_case_payload(raw: str) -> dict[str, Any]:
        text = (raw or "").strip()
        if not text:
            return {}
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            if start == -1:
                return {}
            try:
                parsed, _end = json.JSONDecoder().raw_decode(text[start:])
            except json.JSONDecodeError:
                return {}
        return parsed if isinstance(parsed, dict) else {}

    @classmethod
    def _normalize_case_payload(
        cls, template: CaseTemplate, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = dict(payload or {})
        normalized["case_type"] = template.case_type
        normalized["priority"] = template.priority
        normalized["title"] = str(normalized.get("title") or "").strip() or template.title
        normalized["module"] = str(normalized.get("module") or "").strip() or template.module
        method_raw = str(normalized.get("design_method") or "").strip().lower()
        normalized["design_method"] = (
            method_raw if method_raw in VALID_DESIGN_METHODS else template.design_method
        )
        normalized["preconditions"] = str(normalized.get("preconditions") or "").strip()
        normalized["requirement_ref"] = str(normalized.get("requirement_ref") or "").strip()

        steps: list[dict[str, str]] = []
        raw_steps = normalized.get("steps")
        if isinstance(raw_steps, list):
            for raw_step in raw_steps:
                if isinstance(raw_step, dict):
                    action = str(raw_step.get("action") or "").strip()
                    expected = str(raw_step.get("expected") or "").strip()
                else:
                    # A bare string step is an action with no explicit
                    # expectation — kept, validation flags the missing one.
                    action = str(raw_step).strip()
                    expected = ""
                if action:
                    steps.append({"action": action, "expected": expected})
        normalized["steps"] = steps
        return normalized

    @classmethod
    def _collect_case_issues(cls, template: CaseTemplate, payload: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        title = str(payload.get("title") or "").strip()
        steps = payload.get("steps")
        if not title:
            issues.append("missing_title")
        if not isinstance(steps, list) or not steps:
            issues.append("missing_steps")
        else:
            for index, step in enumerate(steps, 1):
                if not str(step.get("expected") or "").strip():
                    issues.append(f"step_{index}_missing_expected")
        if str(payload.get("module") or "").strip() == "" and template.module:
            issues.append("missing_module")
        return issues

    def _payload_to_case(
        self,
        template: CaseTemplate,
        payload: dict[str, Any],
        *,
        issues: list[str],
        point: dict[str, Any],
    ) -> GeneratedCase:
        title = str(payload.get("title") or "").strip() or f"[Generation failed] {template.title}"
        steps = [
            CaseStep(action=str(s.get("action") or ""), expected=str(s.get("expected") or ""))
            for s in payload.get("steps") or []
            if isinstance(s, dict)
        ]
        # Traceability is assembled server-side from the owning point's
        # quotes — the model never writes requirement_ref in v2.
        requirement_refs = self._assemble_requirement_refs(point)
        requirement_ref = self._summarize_requirement_refs(requirement_refs)
        point_id = point.get("id")
        point_ids = [int(point_id)] if isinstance(point_id, int) and point_id else []
        return GeneratedCase(
            case_id=template.case_id,
            title=title,
            module=str(payload.get("module") or "").strip(),
            case_type=template.case_type,
            priority=template.priority,
            design_method=str(payload.get("design_method") or template.design_method),
            preconditions=str(payload.get("preconditions") or "").strip(),
            steps=steps,
            requirement_ref=requirement_ref,
            source=template.source if template.source != "custom" else "generated",
            test_category=str(point.get("test_category") or template.case_type),
            type_payload=point.get("type_payload")
            if isinstance(point.get("type_payload"), dict)
            else {},
            requirement_refs=requirement_refs,
            point_ids=point_ids,
            metadata={"issues": issues} if issues else {},
        )

    @staticmethod
    def _assemble_requirement_refs(point: dict[str, Any]) -> list[dict[str, Any]]:
        """Build the case's structured traceability from the point's quotes.

        Every quote carries its verification state so consumers can tell a
        server-verified citation from an unverified one.
        """
        refs: list[dict[str, Any]] = []
        point_id = point.get("id")
        for quote in point.get("source_quotes") or []:
            if not isinstance(quote, dict):
                continue
            text = str(quote.get("quote") or "").strip()
            if not text:
                continue
            match = quote.get("match") if isinstance(quote.get("match"), dict) else {}
            refs.append(
                {
                    "quote": text,
                    "source_kind": str(quote.get("source_kind") or ""),
                    "source_title": str(quote.get("source_title") or ""),
                    "locator": quote.get("locator")
                    if isinstance(quote.get("locator"), dict)
                    else {},
                    "verified": bool(match.get("verified")),
                    "point_id": point_id if isinstance(point_id, int) and point_id else None,
                    "point_title": str(point.get("title") or ""),
                }
            )
        return refs

    @staticmethod
    def _summarize_requirement_refs(refs: list[dict[str, Any]]) -> str:
        """One-line display summary for the legacy ``requirement_ref`` field."""
        seen: list[str] = []
        for ref in refs:
            title = str(ref.get("source_title") or "").strip()
            locator = ref.get("locator") if isinstance(ref.get("locator"), dict) else {}
            page = locator.get("page")
            label = title
            if page not in (None, ""):
                label = f"{label} p.{page}" if label else f"p.{page}"
            if label and label not in seen:
                seen.append(label)
        return "；".join(seen[:3])

    # ------------------------------------------------------------------
    # Incremental emission (per case)
    # ------------------------------------------------------------------
    async def _emit_test_case(
        self,
        *,
        stream: StreamBus,
        case: GeneratedCase,
        index: int,
        total: int,
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id(f"testcase-{index + 1}"),
            phase=STAGE_GENERATING,
            label=f"{self._t('labels.case_step', default='Test case')} {index + 1}",
            call_kind=CALL_KIND_TEST_CASE,
            trace_id=case.case_id,
            trace_role=TRACE_ROLE_TEST_CASE,
            trace_group=TRACE_GROUP_CASES,
            case_index=index,
            total_cases=total,
            test_case=case.to_dict(),
        )
        await stream.content(
            self._render_case_markdown(case, index + 1),
            source=SOURCE,
            stage=STAGE_GENERATING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # Final result envelope
    # ------------------------------------------------------------------
    def _build_result_payload(
        self,
        points: list[dict[str, Any]],
        cases: list[GeneratedCase],
        *,
        analysis: str,
        finish_text: str,
    ) -> dict[str, Any]:
        results = [case.to_dict() for case in cases]
        successful = sum(1 for case in cases if not case.metadata.get("error"))
        finish_block = finish_text.strip()
        response_body = (
            finish_block if finish_block else (self._render_summary_markdown(cases) or "")
        )
        # 批次级引用:探索阶段 + 各用例 source_refs 合并去重
        batch_sources = _compact_sources(
            [
                *self._explore_sources,
                *(ref for case in cases for ref in case.metadata.get("source_refs") or []),
            ],
            limit=_SUMMARY_SOURCES_MAX,
        )
        return {
            "response": response_body,
            "summary": {
                "success": successful == len(cases) and bool(cases),
                "requested": len(points),
                "completed": successful,
                "failed": len(cases) - successful,
                "templates": [
                    {
                        "point_id": p.get("id"),
                        "point_key": p.get("point_key"),
                        "title": p.get("title"),
                        "module": p.get("module"),
                        "test_category": p.get("test_category"),
                        "priority": p.get("priority_suggested"),
                    }
                    for p in points
                ],
                "results": results,
                "analysis": analysis,
                "sources": batch_sources,
            },
            "mode": "points",
        }

    # ------------------------------------------------------------------
    # Tool integration (mirrors the question pipeline's policy)
    # ------------------------------------------------------------------
    async def _prepare_pageindex_tools(self) -> None:
        from deeptutor.services.rag.pipelines.pageindex.tools import (
            build_pageindex_tool_context,
        )

        self._pageindex_tool_context = await build_pageindex_tool_context(
            self.kb_name,
            base_registry=self.registry,
        )
        if self._pageindex_tool_context is not None:
            self.registry = self._pageindex_tool_context.registry

    def _pageindex_tool_names(self) -> list[str]:
        tool_context = getattr(self, "_pageindex_tool_context", None)
        return [tool.name for tool in tool_context.tools] if tool_context is not None else []

    def _mount_flags(self, context: UnifiedContext) -> ToolMountFlags:
        return ToolMountFlags(
            has_kb=bool(self.kb_names and not getattr(self, "_pageindex_tool_context", None)),
            has_sources=bool(self._source_index(context)),
            has_memory=user_has_memory(),
            has_notebooks=user_has_notebooks(),
            has_question_bank=user_has_question_bank(),
            has_exec=exec_capability_available(),
        )

    def _resolved_tools(self, context: UnifiedContext) -> list[str]:
        names = compose_enabled_tools(
            registry=self.registry,
            requested_tools=self.enabled_tools,
            optional_whitelist=self._optional_tools,
            mount_flags=self._mount_flags(context),
        )
        resolved = list(dict.fromkeys([*names, *self._pageindex_tool_names()]))
        return drop_unconfigured_generation_tools(resolved)

    def _use_native_tools(self, context: UnifiedContext) -> bool:
        return bool(self._resolved_tools(context)) and can_use_native_tool_calling(
            binding=self.binding, model=self.model
        )

    def _build_llm_tool_schemas(self, context: UnifiedContext) -> list[dict[str, Any]]:
        schemas = self.registry.build_openai_schemas(self._resolved_tools(context))
        kb_choices = list(self.kb_names)
        source_ids = sorted((self._source_index(context) or {}).keys())
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict):
                continue
            parameters = function.get("parameters") or {}
            if not isinstance(parameters, dict):
                continue
            properties = parameters.get("properties") or {}
            name = function.get("name")
            if name == "rag" and isinstance(properties, dict):
                query_schema = properties.get("query")
                if isinstance(query_schema, dict):
                    query_schema.setdefault("minLength", 1)
                kb_schema = properties.get("kb_name")
                if isinstance(kb_schema, dict) and kb_choices:
                    kb_schema["enum"] = kb_choices
            if name == "read_source" and isinstance(properties, dict):
                sid_schema = properties.get("source_id")
                if isinstance(sid_schema, dict) and source_ids:
                    sid_schema["enum"] = source_ids
            parameters["additionalProperties"] = False
        return schemas

    def _augment_tool_kwargs(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        workspace = context.runtime.workspace
        task_dir = (
            Path(workspace.output_dir)
            if workspace is not None
            else fallback_task_dir_from_metadata(context, feature=FEATURE)
        )
        kwargs = bind_workspace_tool_runtime(
            tool_name,
            args,
            context,
            fallback_task_dir=task_dir,
        )
        # The kb_name enum is only a schema hint; snap/correct what the model
        # actually emitted before it can 404 inside retrieval.
        normalize_kb_name_arg(tool_name, kwargs, self.kb_names, zh=self.language == "zh")
        if tool_name == "rag":
            kwargs.setdefault("mode", "hybrid")
            if self.kb_name:
                kwargs.setdefault("kb_name", self.kb_name)
        elif tool_name in {"reason", "brainstorm"}:
            kwargs.setdefault("context", context.user_message)
        elif tool_name == "web_search":
            kwargs.setdefault("query", context.user_message)
            if task_dir is not None:
                kwargs.setdefault("output_dir", str(task_dir / "web_search"))
        elif tool_name == "read_source":
            kwargs["source_index"] = self._source_index(context)
        return kwargs

    def _retrieve_trace_metadata(
        self,
        tool_meta: dict[str, Any],
        *,
        tool_name: str,
        tool_args: dict[str, Any],
    ) -> dict[str, Any] | None:
        if tool_name != "rag":
            return None
        return derive_trace_metadata(
            tool_meta,
            label=self._t("labels.retrieve", default="Retrieve"),
            call_kind="rag_retrieval",
            trace_role="retrieve",
            trace_group="retrieve",
            query=str(tool_args.get("query", "") or ""),
        )

    @staticmethod
    def _source_index(context: UnifiedContext) -> dict[str, str]:
        idx = context.metadata.get("source_index")
        return idx if isinstance(idx, dict) and idx else {}

    def _tool_list_text(self, context: UnifiedContext) -> str:
        text = self.registry.build_prompt_text(
            self._resolved_tools(context),
            format="list_with_usage",
            language=self.language,
        )
        return text or self._fallback_empty_tool_list()

    def _fallback_empty_tool_list(self) -> str:
        return "- 无" if self.language == "zh" else "- none"

    def _kb_system_note(self) -> str:
        if not self.kb_names:
            return ""
        tool_context = getattr(self, "_pageindex_tool_context", None)
        if tool_context is not None:
            docs = (
                "; ".join(
                    f"{name} (doc_id: {doc_id})"
                    for name, doc_id in sorted(tool_context.documents.items())
                )
                or "(no indexed documents)"
            )
            tools = ", ".join(self._pageindex_tool_names())
            instructions = tool_context.instructions.strip()
            if self.language == "zh":
                return (
                    f"已挂载 PageIndex 知识库 {self.kb_name!r}。使用这些工具在当前推理循环中"
                    f"阅读文档，不要调用 rag：{tools}。文档：{docs}。"
                    + (f"\nPageIndex SDK 阅读说明：\n{instructions}" if instructions else "")
                )
            return (
                f"Attached PageIndex knowledge base: {self.kb_name!r}. Read it inside this "
                f"reasoning loop with these tools; do not call rag: {tools}. Documents: {docs}."
                + (f"\nPageIndex SDK reading instructions:\n{instructions}" if instructions else "")
            )
        names = ", ".join(self.kb_names)
        if self.language == "zh":
            return (
                f"用户已挂载知识库:{names}。调用 rag 时,kb_name 必须从中选择,"
                f"按测试目标相关的知识库逐一检索。"
            )
        return (
            f"Attached knowledge bases: {names}. When calling rag, kb_name "
            f"must be one of these; search each base relevant to the test objective."
        )

    # ------------------------------------------------------------------
    # LLM call helpers
    # ------------------------------------------------------------------
    def _completion_kwargs(
        self, max_tokens: int, reasoning_effort: str | None = None
    ) -> dict[str, Any]:
        return build_completion_kwargs(
            temperature=self._temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            reasoning_effort=reasoning_effort or self.reasoning_effort,
        )

    async def _run_labeled_step(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None,
        protocol: LabelProtocol,
        stream: StreamBus,
        stage: str,
        iter_meta: dict[str, Any],
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        final_meta: dict[str, Any] | None = None,
        eager_sub_trace: bool = True,
    ) -> LabeledStepResult:
        if max_tokens is None:
            max_tokens = int(self._budgets["answering"]["max_tokens"])
        return await run_labeled_step(
            client=client,
            model=self.model,
            messages=messages,
            completion_kwargs=self._completion_kwargs(max_tokens, reasoning_effort),
            tool_schemas=tool_schemas,
            allowed_labels=protocol.allowed,
            final_labels=protocol.final,
            tool_label=protocol.tool_label,
            stream=stream,
            source=SOURCE,
            stage=stage,
            iter_meta=iter_meta,
            binding=self.binding,
            usage=self.usage,
            final_meta=final_meta,
            eager_sub_trace=eager_sub_trace,
        )

    # ------------------------------------------------------------------
    # Forced finish (max-iteration recovery)
    # ------------------------------------------------------------------
    async def _force_finish(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        stream: StreamBus,
        stage: str,
        trace_root: str,
        trace_extras: dict[str, Any],
        stream_body_live: bool,
    ) -> tuple[str, bool, int]:
        messages.append({"role": "user", "content": self._t("protocol.force_finish")})
        await stream.progress(
            self._t("notices.max_iterations_reached"),
            source=SOURCE,
            stage=stage,
            metadata={"trace_kind": "warning"},
        )
        calls = 0
        for attempt in range(FINALIZATION_REPAIR_ATTEMPTS):
            iter_meta = self._build_simple_trace_meta(
                call_id_root=f"{trace_root}-force-{attempt}",
                label=self._t("labels.reasoning", default="Reasoning"),
                stage=stage,
                **trace_extras,
            )
            final_meta = None
            if stream_body_live:
                final_call_id = new_call_id(f"{trace_root}-force-final-{attempt}")
                final_meta = build_trace_metadata(
                    call_id=final_call_id,
                    phase=stage,
                    label=self._t("labels.explore", default="Explore"),
                    call_kind="llm_final_response",
                    trace_id=final_call_id,
                    trace_role="response",
                    trace_group="stage",
                )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=stage,
                iter_meta=iter_meta,
                max_tokens=self._budgets["answering"]["max_tokens"],
                final_meta=final_meta,
            )
            calls += 1
            if step.label == LABEL_FINISH and not find_inline_labels(
                step.text, allowed_labels=_PROTOCOL_EXPLORE.allowed
            ):
                return step.text, True, calls
            messages.append(
                assistant_message(
                    step.text[:500],
                    reasoning_content=step.reasoning_content or None,
                    thinking_blocks=list(step.thinking_blocks) or None,
                )
            )
            messages.append({"role": "user", "content": self._t("protocol.force_finish_repair")})
        return self._t("protocol.fallback_final"), False, calls

    # ------------------------------------------------------------------
    # Message + trace assembly
    # ------------------------------------------------------------------
    def _build_system_user_messages(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        image_attachments: list[Attachment] | None = None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if image_attachments:
            mm_result = prepare_multimodal_messages(
                messages, image_attachments, binding=self.binding, model=self.model
            )
            return mm_result.messages
        return messages

    def _build_simple_trace_meta(
        self,
        *,
        call_id_root: str,
        label: str,
        stage: str,
        call_kind: str = "llm_reasoning",
        trace_role: str = "thought",
        trace_group: str = "stage",
        **extra: Any,
    ) -> dict[str, Any]:
        call_id = new_call_id(call_id_root)
        return build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label=label,
            call_kind=call_kind,
            trace_id=call_id,
            trace_role=trace_role,
            trace_group=trace_group,
            **extra,
        )

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------
    def _render_exploration_trace(
        self,
        loop_messages: list[dict[str, Any]],
        *,
        finish_text: str,
    ) -> str:
        """Serialize the explore loop's post-initial messages into a markdown
        blob consumed by the plan + generate prompts."""
        if not loop_messages and not finish_text:
            return self._t("empty.no_exploration_trace")

        blocks: list[str] = []
        iteration = 0
        tool_call_names: dict[str, str] = {}

        for message in loop_messages:
            role = message.get("role")
            content = (message.get("content") or "").strip()

            if role == "assistant":
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    iteration += 1
                    for tc in tool_calls:
                        function = tc.get("function") or {}
                        name = function.get("name") or "tool"
                        tc_id = tc.get("id") or ""
                        if tc_id:
                            tool_call_names[tc_id] = name
                        raw_args = function.get("arguments") or "{}"
                        try:
                            parsed_args = json.loads(raw_args)
                            args_display = json.dumps(parsed_args, ensure_ascii=False, indent=2)
                        except Exception:
                            args_display = str(raw_args)
                        header = self._t(
                            "trace.iteration_tool_call",
                            n=iteration,
                            tool=name,
                            default=f"Iteration {iteration} — Tool call: {name}",
                        )
                        body_parts: list[str] = []
                        if content:
                            body_parts.append(content)
                        body_parts.append(f"Arguments:\n```json\n{args_display}\n```")
                        blocks.append(f"### {header}\n\n" + "\n\n".join(body_parts))
                    continue

                if not content:
                    continue
                iteration += 1
                stripped = self._strip_protocol_label(content)
                header = self._t(
                    "trace.iteration_thought",
                    n=iteration,
                    default=f"Iteration {iteration} — Thought",
                )
                blocks.append(f"### {header}\n\n{stripped}")

            elif role == "tool":
                tc_id = message.get("tool_call_id") or ""
                name = tool_call_names.get(tc_id, "tool")
                header = self._t(
                    "trace.iteration_tool_result",
                    n=iteration,
                    tool=name,
                    default=f"Iteration {iteration} — Tool result: {name}",
                )
                blocks.append(f"### {header}\n\n{content or '(empty)'}")

            elif role == "user":
                # Protocol-repair nudges — noise downstream readers don't need.
                continue

        finish_label = self._t(
            "trace.finish_note", default="Final exploration preface (also shown to the user)"
        )
        if finish_text:
            blocks.append(f"### {finish_label}\n\n{finish_text.strip()}")

        return "\n\n".join(blocks) if blocks else self._t("empty.no_exploration_trace")

    @staticmethod
    def _strip_protocol_label(text: str) -> str:
        stripped = text.lstrip()
        for label in ("``THINK``", "``TOOL``", "``FINISH``"):
            if stripped.startswith(label):
                return stripped[len(label) :].lstrip("\n").lstrip()
        return text

    def _render_plan_summary(
        self, points: list[dict[str, Any]], *, analysis: str = ""
    ) -> str:
        if not points:
            return "(empty plan)"
        lines = []
        if analysis:
            lines.append(f"Analysis: {analysis}")
        for point in points:
            key = point.get("point_key") or point.get("id") or "?"
            category = point.get("test_category") or "functional"
            priority = point.get("priority_suggested") or "P1"
            lines.append(f"  - [{key}] ({category}/{priority}) {point.get('title') or ''}")
        return "\n".join(lines)

    def _render_previous_cases(self, cases: list[GeneratedCase]) -> str:
        if not cases:
            return self._t("empty.no_previous_cases")
        return "\n".join(f"{i}. {case.title}" for i, case in enumerate(cases, 1))

    def _render_reference_block(self, template: CaseTemplate) -> str:
        """Reference-case block for templates derived from existing cases."""
        if template.source != "existing":
            return self._t("empty.no_reference")
        reference = (template.reference_case or "").strip()
        if not reference:
            return self._t("empty.no_reference")
        return f"Reference case:\n{reference}"

    def _render_case_markdown(self, case: GeneratedCase, ordinal: int) -> str:
        header = "用例" if self.language == "zh" else "Case"
        lines = [
            f"### {header} {ordinal}: {case.title}",
            f"`{case.case_type}` `{case.priority}` `{case.design_method}`"
            + (f" — {case.module}" if case.module else ""),
        ]
        if case.preconditions:
            label = "前置条件" if self.language == "zh" else "Preconditions"
            lines.append(f"\n**{label}:** {case.preconditions}")
        if case.steps:
            step_label = "步骤" if self.language == "zh" else "Step"
            expected_label = "预期" if self.language == "zh" else "Expected"
            for i, step in enumerate(case.steps, 1):
                lines.append(f"{i}. **{step_label}:** {step.action}")
                if step.expected:
                    lines.append(f"   **{expected_label}:** {step.expected}")
        if case.requirement_ref:
            ref_label = "关联需求" if self.language == "zh" else "Requirement"
            lines.append(f"\n**{ref_label}:** {case.requirement_ref}")
        return "\n".join(lines).strip()

    def _render_summary_markdown(self, cases: list[GeneratedCase]) -> str:
        return "\n\n".join(
            self._render_case_markdown(case, i + 1) for i, case in enumerate(cases)
        )

    # ------------------------------------------------------------------
    # Visible failure
    # ------------------------------------------------------------------
    async def _emit_visible_failure(self, stream: StreamBus, exc: BaseException) -> None:
        call_id = new_call_id("testcase-failure")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_GENERATING,
            label=self._t("labels.case_step", default="Test case"),
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        )
        message = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        await stream.error(
            message,
            source=SOURCE,
            stage=STAGE_GENERATING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "error"}),
        )
        prefix = "⚠️ " if self.language == "zh" else "⚠ "
        await stream.content(
            f"{prefix}{message}",
            source=SOURCE,
            stage=STAGE_GENERATING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # YAML lookup
    # ------------------------------------------------------------------
    def _t(self, key: str, default: str = "", **kwargs: Any) -> str:
        value: Any = self._prompts
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        if not isinstance(value, str):
            return default
        if kwargs:
            try:
                # format_map with a pass-through dict: a missing key leaves
                # its ``{placeholder}`` visible instead of discarding every
                # other substitution (plain .format raises KeyError and the
                # raw template — unsubstituted kb_note/tool_list included —
                # used to leak to the model).
                return value.format_map(_PassthroughFormatDict(kwargs))
            except (IndexError, ValueError):
                return value
        return value


# ---------------------------------------------------------------------------
# LoopHosts
# ---------------------------------------------------------------------------


class _BaseLoopHost:
    """Common LoopHost wiring shared by explore + generate hosts."""

    def __init__(
        self,
        *,
        pipeline: TestCasePipeline,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        self._pipeline = pipeline
        self._stream = stream
        self._context = context
        self._client = client

    async def guard_context_window(self, messages: list[dict[str, Any]]) -> None:
        # No in-loop trimmer for v1: per-phase buffers are bounded by
        # max_iterations × per-call size.
        return

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        too_many = None
        if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
            too_many = self._pipeline._t(
                "notices.too_many_tool_calls",
                requested=len(tool_calls),
                limit=MAX_PARALLEL_TOOL_CALLS,
            )
        outcome = await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=self._context,
            stream=self._stream,
            source=SOURCE,
            stage=self._stage,
            iteration_index=iteration,
            registry=self._pipeline.registry,
            kwarg_augmenter=self._pipeline._augment_tool_kwargs,
            retrieve_meta_factory=lambda meta, tn, ta: self._pipeline._retrieve_trace_metadata(
                meta, tool_name=tn, tool_args=ta
            ),
            tool_call_label=self._pipeline._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._pipeline._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._pipeline._t("notices.empty_tool_result"),
            start_retrieval_message=self._pipeline._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._pipeline._t),
            trace_id_prefix=self._trace_id_prefix,
        )
        # Track KB retrieval for the relevance-gate safety net: an
        # "unrelated" verdict from a loop that never queried the mounted
        # knowledge base triggers one forced re-explore.
        retrieval_tools = {"rag", *self._pipeline._pageindex_tool_names()}
        if any(
            (tc.get("function") or {}).get("name") in retrieval_tools for tc in tool_calls
        ):
            self._pipeline._retrieval_used = True
        # 转发全部带 type 的引用(rag / pageindex / web),供前端引用展示
        forwarded_sources = [
            source
            for source in outcome.sources
            if isinstance(source, dict) and source.get("type")
        ]
        if forwarded_sources:
            await self._stream.sources(forwarded_sources, source=SOURCE, stage=self._stage)
        return outcome

    async def resolve_pause(self, dispatch: DispatchOutcome) -> bool:
        # ``ask_user`` would pause the run — the generation pipeline doesn't
        # wire the wait/resume path; terminate the loop instead.
        return False

    async def emit_terminator(self, payload: dict[str, Any] | None) -> None:
        return

    def protocol_retry_notice(self) -> str:
        return self._pipeline._t(
            "notices.protocol_retry",
            default="The model violated the action-label protocol; retrying.",
        )

    def protocol_repair_message(self, violation: str) -> str:
        return self._pipeline._t(
            f"protocol.{violation}",
            default=f"Protocol violation: {violation}.",
        )

    _stage: str = ""
    _trace_id_prefix: str = "iter"


class _ExploreLoopHost(_BaseLoopHost):
    """Drives the Explore phase; FINISH streams live to the page."""

    _stage = STAGE_EXPLORING
    _trace_id_prefix = "testcase-explore-iter"

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"testcase-explore-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group="stage",
        )
        final_call_id = new_call_id("testcase-explore-final")
        final_meta = build_trace_metadata(
            call_id=final_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.explore", default="Explore"),
            call_kind="llm_final_response",
            trace_id=final_call_id,
            trace_role="response",
            trace_group="stage",
        )
        return iter_meta, final_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Reached only if ``stream_body_live`` were off; the explore loop runs
        # with it on, so ``run_agentic_loop`` skips this. Protocol compliance.
        if not text:
            return
        await self._stream.content(
            text,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(final_meta, {"trace_kind": "llm_output"}),
        )

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_EXPLORING,
            trace_root="testcase-explore",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": "stage",
            },
            stream_body_live=True,
        )


class _GenerateLoopHost(_BaseLoopHost):
    """Drives one case's loop; FINISH is buffered for JSON parsing."""

    _stage = STAGE_GENERATING

    def __init__(
        self,
        *,
        pipeline: TestCasePipeline,
        template: CaseTemplate,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        super().__init__(pipeline=pipeline, stream=stream, context=context, client=client)
        self._template = template
        self._trace_id_prefix = f"testcase-{template.case_id}-iter"

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"testcase-{self._template.case_id}-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_GENERATING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group=TRACE_GROUP_CASES,
            case_id=self._template.case_id,
        )
        # The visible case card is emitted by the pipeline after the loop
        # returns; ``final_meta`` is never consumed because
        # ``stream_body_live=False`` and ``emit_final`` is a no-op.
        return iter_meta, iter_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Intentional no-op — the raw FINISH JSON must not reach the page.
        return

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_GENERATING,
            trace_root=f"testcase-{self._template.case_id}",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": TRACE_GROUP_CASES,
                "case_id": self._template.case_id,
            },
            stream_body_live=False,
        )
