"""Domain model for the web-automation agent.

Single source of truth for the exploration + script-generation taxonomy used
by the webauto pipeline, the WS/REST API contracts, and the script-library
store. Structurally mirrors ``deeptutor.agents.testcase.models`` — a QA
vocabulary over the same shapes — but the artefacts here are *executable*:
page observations, explored flows, and Playwright scripts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# Script taxonomy
# ---------------------------------------------------------------------------

SCRIPT_LANGUAGES: tuple[str, ...] = ("typescript", "python")
DEFAULT_SCRIPT_LANGUAGE = "typescript"

SCRIPT_FILE_EXTENSIONS: dict[str, str] = {
    "typescript": ".spec.ts",
    "python": ".py",
}

# Script lifecycle: draft → validated / failed (via an explicit validation
# run) → archived. Unlike cases (human-adopted), a script's trust state is
# "it ran green", so `adopted` has no place here.
SCRIPT_STATUSES: tuple[str, ...] = ("draft", "validated", "failed", "archived")
SCRIPT_RUN_STATUSES: tuple[str, ...] = ("passed", "failed", "error", "timeout")

# Exploration run lifecycle (mirrors testcase analysis batches).
EXPLORATION_RUN_STATUSES: tuple[str, ...] = ("running", "explored", "consumed", "failed")

# Browser backends. ``auto`` = probe bsk first, fall back to headless
# Playwright (see services/webauto/backends/__init__.py).
BROWSER_BACKENDS: tuple[str, ...] = ("auto", "bsk", "playwright")


def normalize_script_language(raw: str | None) -> str:
    value = str(raw or "").strip().lower()
    return value if value in SCRIPT_LANGUAGES else DEFAULT_SCRIPT_LANGUAGE


def normalize_backend(raw: str | None) -> str:
    value = str(raw or "").strip().lower()
    return value if value in BROWSER_BACKENDS else "auto"


# ---------------------------------------------------------------------------
# Exploration shapes (assembled server-side from tool logs — never model-written)
# ---------------------------------------------------------------------------


@dataclass
class ElementInfo:
    """One interactive element captured during a page observation.

    ``selector_candidates`` is ordered by stability: data-testid first, then
    role+name, then text, then a raw css fallback. The generate phase is
    instructed to consume them in that order.
    """

    tag: str = ""
    role: str = ""
    name: str = ""
    text: str = ""
    selector_candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tag": self.tag,
            "role": self.role,
            "name": self.name,
            "text": self.text,
            "selector_candidates": list(self.selector_candidates),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ElementInfo":
        raw = raw if isinstance(raw, dict) else {}
        candidates = raw.get("selector_candidates")
        return cls(
            tag=str(raw.get("tag") or ""),
            role=str(raw.get("role") or ""),
            name=str(raw.get("name") or ""),
            text=str(raw.get("text") or ""),
            selector_candidates=[str(c) for c in candidates]
            if isinstance(candidates, list)
            else [],
        )


@dataclass
class PageObservation:
    """One observed page state (url + title + interactive elements)."""

    url: str
    title: str = ""
    elements: list[ElementInfo] = field(default_factory=list)
    screenshot: str = ""  # path relative to the run's shots dir ("" = none)
    captured_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "elements": [e.to_dict() for e in self.elements],
            "screenshot": self.screenshot,
            "captured_at": self.captured_at,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "PageObservation":
        raw = raw if isinstance(raw, dict) else {}
        elements = raw.get("elements")
        return cls(
            url=str(raw.get("url") or ""),
            title=str(raw.get("title") or ""),
            elements=[ElementInfo.from_dict(e) for e in elements]
            if isinstance(elements, list)
            else [],
            screenshot=str(raw.get("screenshot") or ""),
            captured_at=float(raw.get("captured_at") or 0.0),
        )


@dataclass
class FlowStep:
    """One recorded browser action inside an explored flow."""

    action: str  # navigate / click / fill / select / wait / back / extract
    selector: str = ""
    value: str = ""
    note: str = ""
    url_after: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "selector": self.selector,
            "value": self.value,
            "note": self.note,
            "url_after": self.url_after,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "FlowStep":
        raw = raw if isinstance(raw, dict) else {}
        return cls(
            action=str(raw.get("action") or ""),
            selector=str(raw.get("selector") or ""),
            value=str(raw.get("value") or ""),
            note=str(raw.get("note") or ""),
            url_after=str(raw.get("url_after") or ""),
        )


@dataclass
class ExploredFlow:
    """One user journey the explorer walked (a named sequence of steps)."""

    name: str
    start_url: str = ""
    end_url: str = ""
    steps: list[FlowStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "start_url": self.start_url,
            "end_url": self.end_url,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ExploredFlow":
        raw = raw if isinstance(raw, dict) else {}
        steps = raw.get("steps")
        return cls(
            name=str(raw.get("name") or ""),
            start_url=str(raw.get("start_url") or ""),
            end_url=str(raw.get("end_url") or ""),
            steps=[FlowStep.from_dict(s) for s in steps] if isinstance(steps, list) else [],
        )


@dataclass
class ExplorationRecord:
    """Full exploration artefact, persisted on the run row (``exploration_json``).

    The pipeline assembles this from the browser tool log (observations,
    actions, screenshots), so the structured content is server-verified
    ground truth; the model's own narrative lives separately in the run's
    ``summary_text``.
    """

    target_url: str
    backend: str = "playwright"
    pages: list[PageObservation] = field(default_factory=list)
    flows: list[ExploredFlow] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_url": self.target_url,
            "backend": self.backend,
            "pages": [p.to_dict() for p in self.pages],
            "flows": [f.to_dict() for f in self.flows],
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ExplorationRecord":
        raw = raw if isinstance(raw, dict) else {}
        pages = raw.get("pages")
        flows = raw.get("flows")
        return cls(
            target_url=str(raw.get("target_url") or ""),
            backend=str(raw.get("backend") or "playwright"),
            pages=[PageObservation.from_dict(p) for p in pages] if isinstance(pages, list) else [],
            flows=[ExploredFlow.from_dict(f) for f in flows] if isinstance(flows, list) else [],
            notes=str(raw.get("notes") or ""),
        )

    # ------------------------------------------------------------------
    # Prompt rendering (also used by the web_exploration generation source)
    # ------------------------------------------------------------------
    def render_briefing(self, *, max_chars: int = 24_000, max_elements: int = 25) -> str:
        """Compress the record into a prompt-ready briefing block."""
        lines: list[str] = [f"Target: {self.target_url} (backend: {self.backend})"]
        for index, page in enumerate(self.pages, 1):
            lines.append(f"\n### Page {index}: {page.title or '(untitled)'} — {page.url}")
            for element in page.elements[:max_elements]:
                label = element.name or element.text
                candidates = ", ".join(element.selector_candidates[:3])
                lines.append(
                    f"- <{element.tag or element.role or '?'}> {label} | selectors: {candidates}"
                )
        for flow in self.flows:
            lines.append(f"\n### Flow: {flow.name} ({flow.start_url} → {flow.end_url})")
            for i, step in enumerate(flow.steps, 1):
                step_line = f"{i}. {step.action}"
                if step.selector:
                    step_line += f" {step.selector}"
                if step.value:
                    step_line += f" = {step.value}"
                if step.url_after:
                    step_line += f" → {step.url_after}"
                lines.append(step_line)
        if self.notes:
            lines.append(f"\n### Notes\n{self.notes}")
        text = "\n".join(lines)
        return text[:max_chars]


# ---------------------------------------------------------------------------
# Generation shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScriptBlueprint:
    """One planned script from the Plan phase — the Generate phase expands
    it into a full Playwright script. ``point_ids`` links back to the
    reviewed test points when generation runs in review mode."""

    script_key: str
    title: str
    module: str = ""
    language: str = DEFAULT_SCRIPT_LANGUAGE
    flow_ref: str = ""  # name of the explored flow this script automates
    assertions_hint: str = ""
    point_ids: tuple[int, ...] = ()


@dataclass
class GeneratedScript:
    """Final shape of one script emitted to the frontend / store."""

    script_key: str
    title: str
    module: str
    target_url: str
    language: str
    content: str
    notes: str = ""
    point_ids: list[int] = field(default_factory=list)
    case_ids: list[int] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "script_key": self.script_key,
            "title": self.title,
            "module": self.module,
            "target_url": self.target_url,
            "language": self.language,
            "content": self.content,
            "notes": self.notes,
            "point_ids": list(self.point_ids),
            "case_ids": list(self.case_ids),
            "metadata": dict(self.metadata),
        }
