"""Domain model for test case generation.

This module is the single source of truth for the test-case taxonomy used
by the generation pipeline (planner + per-case prompts), the WS/REST API
contracts, and the case-library store. It deliberately mirrors the shape of
``deeptutor.agents.question.pipeline``'s taxonomy so the two subsystems
stay structurally aligned, but the vocabulary here is QA: case *types*,
*priorities*, and *design methods* instead of question types and difficulty.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class TestCaseType(StrEnum):
    """Canonical test-case type taxonomy."""

    FUNCTIONAL = "functional"
    BOUNDARY = "boundary"
    EXCEPTION = "exception"
    SCENARIO = "scenario"
    UI = "ui"
    API = "api"
    PERFORMANCE = "performance"
    SECURITY = "security"


VALID_CASE_TYPES: frozenset[str] = frozenset(t.value for t in TestCaseType)

VALID_PRIORITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
DEFAULT_PRIORITY = "P1"


class DesignMethod(StrEnum):
    """Test design technique a case was derived with."""

    EQUIVALENCE = "equivalence"  # 等价类划分
    BOUNDARY_VALUE = "boundary_value"  # 边界值分析
    SCENARIO = "scenario"  # 场景法
    ERROR_GUESSING = "error_guessing"  # 错误推测
    STATE_TRANSITION = "state_transition"  # 状态迁移
    DECISION_TABLE = "decision_table"  # 判定表


VALID_DESIGN_METHODS: frozenset[str] = frozenset(m.value for m in DesignMethod)
DEFAULT_DESIGN_METHOD = DesignMethod.SCENARIO.value


# ---------------------------------------------------------------------------
# Test category (execution channel) — orthogonal to design methods
# ---------------------------------------------------------------------------


class TestCategory(StrEnum):
    """Execution channel a test point / case routes to downstream.

    The channel decides *who runs the test*: manual QA, web UI automation
    (Playwright), API automation, a performance tool, or a security test.
    Unlike the legacy 8-value ``TestCaseType`` (which mixes design
    perspectives like ``boundary`` with channels like ``api``), this
    taxonomy is strictly about the execution surface.
    """

    FUNCTIONAL = "functional"
    UI = "ui"
    API = "api"
    PERFORMANCE = "performance"
    SECURITY = "security"


VALID_TEST_CATEGORIES: frozenset[str] = frozenset(c.value for c in TestCategory)
DEFAULT_TEST_CATEGORY = TestCategory.FUNCTIONAL.value


class AutomationTarget(StrEnum):
    """Downstream automation surface a test point is a candidate for."""

    PLAYWRIGHT_WEB = "playwright_web"
    API = "api"
    PERFORMANCE = "performance"
    SECURITY = "security"
    MANUAL = "manual"


VALID_AUTOMATION_TARGETS: frozenset[str] = frozenset(t.value for t in AutomationTarget)

# Legacy 8-value case type → (category, design method) split. Channel-like
# values map to a category; design-perspective values fold into methods.
_CASE_TYPE_TO_CATEGORY: dict[str, str] = {
    "functional": TestCategory.FUNCTIONAL.value,
    "ui": TestCategory.UI.value,
    "api": TestCategory.API.value,
    "performance": TestCategory.PERFORMANCE.value,
    "security": TestCategory.SECURITY.value,
    "boundary": TestCategory.FUNCTIONAL.value,
    "exception": TestCategory.FUNCTIONAL.value,
    "scenario": TestCategory.FUNCTIONAL.value,
}
_CASE_TYPE_TO_METHOD: dict[str, str] = {
    "boundary": DesignMethod.BOUNDARY_VALUE.value,
    "exception": DesignMethod.ERROR_GUESSING.value,
    "scenario": DesignMethod.SCENARIO.value,
}


def case_type_to_category(case_type: str) -> str:
    """Map a legacy ``case_type`` (or an already-valid category) to a channel."""
    value = str(case_type or "").strip().lower()
    if value in VALID_TEST_CATEGORIES:
        return value
    return _CASE_TYPE_TO_CATEGORY.get(value, DEFAULT_TEST_CATEGORY)


def case_type_to_design_method(case_type: str, fallback: str = "") -> str:
    """Fold design-perspective legacy types (boundary/exception/scenario)
    into a design method; channel-like types keep the caller's fallback."""
    value = str(case_type or "").strip().lower()
    if value in _CASE_TYPE_TO_METHOD:
        return _CASE_TYPE_TO_METHOD[value]
    return fallback if fallback in VALID_DESIGN_METHODS else DEFAULT_DESIGN_METHOD


def normalize_test_categories(categories: list[str] | None) -> list[str]:
    """Filter/dedup a caller-supplied category whitelist (same contract as
    :func:`normalize_case_types`: empty means "any channel is fair game")."""
    if not categories:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in categories:
        if not isinstance(raw, str):
            continue
        normalized = raw.strip().lower()
        if normalized in VALID_TEST_CATEGORIES and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def normalize_design_methods(methods: Any) -> list[str]:
    """Coerce a JSON-ish value into a list of valid design methods."""
    if not isinstance(methods, (list, tuple)):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in methods:
        if not isinstance(raw, str):
            continue
        normalized = raw.strip().lower()
        if normalized in VALID_DESIGN_METHODS and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


# ---------------------------------------------------------------------------
# Generation sources (extensible registry — see sources.py for resolution)
# ---------------------------------------------------------------------------


class SourceKind(StrEnum):
    """Where the raw material for generation comes from.

    ``payload`` may be a plain string (legacy contract) or a structured
    object (dict / list) depending on ``kind`` — resource-center kinds accept
    a structured payload pinning the exact selection (record ids, locators,
    page ids, session ids, entry ids) while staying backward compatible with
    the plain-string form (e.g. a bare notebook id). See ``sources.py`` for
    the per-kind payload shapes.

    ``LLM_WIKI`` is reserved: the registry accepts it so clients can
    feature-detect, but resolution raises until the llm-wiki integration
    lands. Adding a new source means one enum member plus one resolver in
    ``sources.py`` — the pipeline itself never changes.
    """

    NATURAL_LANGUAGE = "natural_language"
    REQUIREMENT_TEXT = "requirement_text"
    KNOWLEDGE_BASE = "knowledge_base"
    OPENAPI = "openapi"
    EXISTING_CASES = "existing_cases"
    # Resource-center picks (resolved server-side into text blocks before
    # ``resolve_sources`` runs — see resource_resolver.py):
    NOTEBOOK = "notebook"
    QUESTION_BANK = "question_bank"
    READING_MATERIAL = "reading_material"
    BOOK = "book"
    CHAT_HISTORY = "chat_history"
    ATTACHMENT = "attachment"
    # LLM-Wiki space (``{"space_id": ...}`` or a bare space id/name) — the
    # wiki store renders its pages into briefing text (see sources.py).
    LLM_WIKI = "llm_wiki"
    # Web-automation exploration run (``{"run_id": ...}``) — resolved by the
    # webauto pipeline (``agents/webauto/sources.py``) into a briefing of
    # the recorded pages/flows. The testcase pipeline skips unknown kinds
    # per its graceful-degradation contract.
    WEB_EXPLORATION = "web_exploration"


# ---------------------------------------------------------------------------
# Plan + generated-case shapes
# ---------------------------------------------------------------------------


# Review states for test points (see services/testcase/store.py).
POINT_REVIEW_STATUSES: tuple[str, ...] = (
    "pending",
    "approved",
    "rejected",
    "edited",
    "added_manual",
    "auto_approved",
)
# States that allow a point to be consumed by case generation.
POINT_GENERATABLE_STATUSES: frozenset[str] = frozenset(
    {"approved", "edited", "added_manual", "auto_approved"}
)

# Quote verification outcomes (filled by the server-side validator, never by
# the model).
QUOTE_STATUSES: tuple[str, ...] = ("verified", "partial", "unverified", "manual")


@dataclass
class SourceQuote:
    """One verbatim excerpt anchoring a test point to its source material.

    The model produces ``source_title`` / ``locator`` / ``quote``; the
    server-side validator fills ``match`` (verified/fuzzy score) after
    checking the quote against the actual source snapshot.
    """

    quote: str
    source_kind: str = ""
    source_title: str = ""
    locator: dict[str, Any] = field(default_factory=dict)
    match: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "quote": self.quote,
            "source_kind": self.source_kind,
            "source_title": self.source_title,
            "locator": dict(self.locator),
            "match": dict(self.match),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "SourceQuote | None":
        if not isinstance(raw, dict):
            return None
        quote = str(raw.get("quote") or "").strip()
        if not quote:
            return None
        locator = raw.get("locator")
        match = raw.get("match")
        return cls(
            quote=quote,
            source_kind=str(raw.get("source_kind") or "").strip(),
            source_title=str(raw.get("source_title") or "").strip(),
            locator=dict(locator) if isinstance(locator, dict) else {},
            match=dict(match) if isinstance(match, dict) else {},
        )


@dataclass
class ScenarioOutline:
    """One business scenario from the Model phase — the scenario-level layer
    test points group under."""

    scenario_key: str
    name: str
    module: str = ""
    flow_kind: str = "main"  # main / alternate / exception
    actors: list[str] = field(default_factory=list)
    main_flow: str = ""
    edge_flows: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_key": self.scenario_key,
            "name": self.name,
            "module": self.module,
            "flow_kind": self.flow_kind,
            "actors": list(self.actors),
            "main_flow": self.main_flow,
            "edge_flows": list(self.edge_flows),
        }


@dataclass
class TestPointDraft:
    """One extracted test point, pre-persistence (the Extract phase output).

    ``point_key`` is batch-local ("tp_7"); the store assigns the integer id.
    """

    point_key: str
    title: str
    intent: str = ""
    module: str = ""
    scenario_key: str = ""
    test_category: str = DEFAULT_TEST_CATEGORY
    design_methods: list[str] = field(default_factory=list)
    priority_suggested: str = DEFAULT_PRIORITY
    type_payload: dict[str, Any] = field(default_factory=dict)
    automation_candidate: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.5
    source_quotes: list[SourceQuote] = field(default_factory=list)
    # Filled by the validator:
    quote_status: str = "unverified"
    needs_attention: bool = False
    # Why the point needs attention — drives the review filter and tooltip:
    # quote_unverified / inferred / low_confidence / dedup / element_level
    attention_reasons: list[str] = field(default_factory=list)
    dedup_group: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "point_key": self.point_key,
            "title": self.title,
            "intent": self.intent,
            "module": self.module,
            "scenario_key": self.scenario_key,
            "test_category": self.test_category,
            "design_methods": list(self.design_methods),
            "priority_suggested": self.priority_suggested,
            "type_payload": dict(self.type_payload),
            "automation_candidate": dict(self.automation_candidate),
            "confidence": self.confidence,
            "source_quotes": [q.to_dict() for q in self.source_quotes],
            "quote_status": self.quote_status,
            "needs_attention": self.needs_attention,
            "attention_reasons": list(self.attention_reasons),
            "dedup_group": self.dedup_group,
        }


@dataclass(frozen=True)
class CaseTemplate:
    """One planned case from the Plan phase — the "test point" the
    Generate phase expands into a full case."""

    case_id: str
    title: str
    module: str
    case_type: str
    priority: str
    design_method: str = DEFAULT_DESIGN_METHOD
    # Coverage angle for this specific case when the blueprint planner
    # produced several cases for one point (e.g. "cover the unregistered-
    # email equivalence class") — empty for single-case points.
    focus: str = ""
    # When the plan was derived from existing cases (mimic-style), the
    # reference case text rides along so the generator shadows its style.
    source: str = "custom"
    reference_case: str | None = None


@dataclass(frozen=True)
class CasePlan:
    analysis: str
    templates: list[CaseTemplate] = field(default_factory=list)


@dataclass
class CaseStep:
    """One ordered step of a test case."""

    action: str
    expected: str


@dataclass
class GeneratedCase:
    """Final shape of one test case emitted to the frontend / store."""

    case_id: str
    title: str
    module: str
    case_type: str
    priority: str
    design_method: str
    preconditions: str
    steps: list[CaseStep] = field(default_factory=list)
    requirement_ref: str = ""
    source: str = "generated"
    # JSON 字符串:该用例生成期间检索到的轻量引用列表(空列表则为 "")
    source_ref: str = ""
    # v2: execution channel + structured traceability (assembled server-side
    # from the owning test points' source quotes, never model-written).
    test_category: str = DEFAULT_TEST_CATEGORY
    type_payload: dict[str, Any] = field(default_factory=dict)
    requirement_refs: list[dict[str, Any]] = field(default_factory=list)
    point_ids: list[int] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "title": self.title,
            "module": self.module,
            "case_type": self.case_type,
            "priority": self.priority,
            "design_method": self.design_method,
            "preconditions": self.preconditions,
            "steps": [
                {"action": step.action, "expected": step.expected} for step in self.steps
            ],
            "requirement_ref": self.requirement_ref,
            "source": self.source,
            "source_ref": self.source_ref,
            "test_category": self.test_category,
            "type_payload": dict(self.type_payload),
            "requirement_refs": list(self.requirement_refs),
            "point_ids": list(self.point_ids),
            "metadata": dict(self.metadata),
        }


def normalize_case_types(types: list[str] | None) -> list[str]:
    """Filter/dedup a caller-supplied case-type whitelist.

    ``None`` and ``[]`` both yield ``[]`` which downstream treats as
    "any canonical type is fair game". Unknown entries drop silently.
    """
    if not types:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in types:
        if not isinstance(raw, str):
            continue
        normalized = raw.strip().lower()
        if normalized in VALID_CASE_TYPES and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def normalize_per_type_counts(
    counts: dict[str, int] | None,
    allowed: list[str],
) -> dict[str, int]:
    """Validate and clamp a per-type count map against the taxonomy."""
    if not counts:
        return {}
    allowed_set = frozenset(allowed) if allowed else VALID_CASE_TYPES
    cleaned: dict[str, int] = {}
    for key, value in counts.items():
        if not isinstance(key, str):
            continue
        normalized = key.strip().lower()
        if normalized not in allowed_set:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count > 0:
            cleaned[normalized] = count
    return cleaned


def normalize_priority(raw: str | None) -> str:
    value = str(raw or "").strip().upper()
    return value if value in VALID_PRIORITIES else DEFAULT_PRIORITY
