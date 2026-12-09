"""WebAutoPipeline — agentic web exploration + Playwright script generation.

Structural sibling of ``deeptutor.agents.testcase.pipeline.TestCasePipeline``:
same phase shape over the shared ``runtime.agentic`` primitives, with a
web-automation vocabulary (see ``docs/design/web-automation-agent-design.md``).

* **Phase 1 (Explore)** — one agentic loop over ``THINK`` / ``TOOL`` /
  ``FINISH`` whose tools drive a :class:`BrowserBackend` (BrowserSkill on the
  user's real browser, or headless Playwright). The structured exploration
  record (pages / elements / flows / screenshots) is assembled **server-side**
  from the tool log — the model only writes the narrative summary.
* **Phase 2 (Plan)** — one ``PLAN`` labeled step turns the record + sources +
  (optionally) reviewed test points into script blueprints.
* **Phase 3 (Generate)** — per blueprint, one agentic loop whose ``FINISH``
  is a strict JSON payload (title/module/content/notes); the pipeline parses,
  normalizes, validates, repairs once on schema violation, and emits a
  ``script_emitted`` card per script.

The two public entry points — :meth:`run_explore` and :meth:`run_generate` —
let the router persist the exploration run between them; :meth:`run` chains
both for the one-shot "direct" mode. Script *validation* (headless execution)
is deliberately not part of the pipeline: it is user-triggered per script via
``services.webauto.runner.ValidationRunner``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
from typing import Any

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.agents.webauto.models import (
    DEFAULT_SCRIPT_LANGUAGE,
    ExplorationRecord,
    ExploredFlow,
    FlowStep,
    GeneratedScript,
    PageObservation,
    ScriptBlueprint,
    normalize_backend,
    normalize_script_language,
)
from deeptutor.core.context import UnifiedContext
from deeptutor.core.trace import (
    build_trace_metadata,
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
from deeptutor.services.llm import get_llm_config
from deeptutor.services.path_service import get_path_service
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.prompt.language import append_language_directive
from deeptutor.services.webauto.backends import (
    BackendUnavailableError,
    BrowserBackend,
    BrowserSession,
    resolve_backend,
)
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)


SOURCE = "webauto"
FEATURE = "webauto"

STAGE_EXPLORING = "exploring"
STAGE_PLANNING = "planning"
STAGE_GENERATING = "generating"

LABEL_THINK = "THINK"
LABEL_TOOL = "TOOL"
LABEL_FINISH = "FINISH"
LABEL_PLAN = "PLAN"

# Card kinds the frontend renders (and the task registry counts).
CALL_KIND_EXPLORATION = "exploration_emitted"
CALL_KIND_SCRIPT = "script_emitted"
TRACE_GROUP_SCRIPTS = "webscripts"
TRACE_ROLE_SCRIPT = "web_script"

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

DEFAULT_MAX_EXPLORE_ITERATIONS = 15

# Selector-extraction generation. Records at an older version are re-observed
# headlessly before generation (see ``_reobserve_with_headless``).
EVIDENCE_VERSION = 2
DEFAULT_MAX_GENERATE_ITERATIONS_PER_SCRIPT = 5
DEFAULT_MAX_SCRIPTS = 10
FINALIZATION_REPAIR_ATTEMPTS = 2

# Pages / steps kept in the exploration record (defensive caps).
_RECORD_MAX_PAGES = 40
_RECORD_MAX_STEPS = 120
_OBSERVATION_MAX_CHARS = 6000

BROWSER_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "browser_navigate",
        "browser_observe",
        "browser_click",
        "browser_fill",
        "browser_select",
        "browser_wait_for",
        "browser_back",
        "browser_screenshot",
    }
)


class _PassthroughFormatDict(dict):
    """Missing keys render as their literal ``{name}`` instead of raising."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _browser_tool_schemas() -> list[dict[str, Any]]:
    """Native (OpenAI function-calling) schemas for the ``browser_*`` tool group.

    These tools are not in the shared registry — the explore loop host
    intercepts them and drives the active :class:`BrowserBackend` directly.
    """

    def _fn(
        name: str, description: str, properties: dict[str, Any], required: list[str]
    ) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            },
        }

    _selector = {
        "type": "string",
        "description": "A selector candidate from the latest browser_observe result (data-testid > role+name > text > css).",
    }
    return [
        _fn(
            "browser_navigate",
            "Navigate the browser to a URL (same origin as the target unless explicitly required).",
            {"url": {"type": "string", "description": "Absolute URL."}},
            ["url"],
        ),
        _fn(
            "browser_observe",
            "Observe the current page: url, title, and interactive elements with stability-ordered selector candidates. Call after every navigation or DOM-changing action.",
            {},
            [],
        ),
        _fn("browser_click", "Click an element.", {"selector": _selector}, ["selector"]),
        _fn(
            "browser_fill",
            "Clear and fill a text input/textarea. Set submit=true to press Enter afterwards (add an item, run a search, submit a one-field form) instead of embedding a newline.",
            {
                "selector": _selector,
                "value": {"type": "string", "description": "Text to enter."},
                "submit": {"type": "boolean", "description": "Press Enter after filling."},
            },
            ["selector", "value"],
        ),
        _fn(
            "browser_select",
            "Select an option in a <select>.",
            {
                "selector": _selector,
                "value": {"type": "string", "description": "Option value or label."},
            },
            ["selector", "value"],
        ),
        _fn(
            "browser_wait_for",
            "Wait until an element becomes visible (deterministic wait — never sleep blindly).",
            {
                "selector": _selector,
                "timeout_ms": {
                    "type": "integer",
                    "description": "Max wait in milliseconds (default 10000).",
                },
            },
            ["selector"],
        ),
        _fn("browser_back", "Navigate back in history.", {}, []),
        _fn(
            "browser_screenshot",
            "Capture a screenshot of the current page for the record.",
            {
                "full_page": {
                    "type": "boolean",
                    "description": "Capture the full scrollable page (default false = viewport).",
                }
            },
            [],
        ),
    ]


class ExplorationRecorder:
    """Server-side assembler of the structured exploration record.

    Every browser tool call lands here; the record therefore reflects what
    actually happened in the browser, never what the model claims happened.
    """

    def __init__(self, target_url: str, backend: str) -> None:
        self._record = ExplorationRecord(target_url=target_url, backend=backend)
        self._steps: list[FlowStep] = []

    @property
    def page_count(self) -> int:
        return len(self._record.pages)

    def observe(self, page: PageObservation) -> None:
        # Re-observing the same URL replaces the earlier snapshot (elements
        # drift after actions) — except an empty one: a hollow sync result
        # (overlay interference, mid-navigation timing) must never overwrite
        # the richer observation the generator grounds its selectors on.
        for index, existing in enumerate(self._record.pages):
            if existing.url == page.url:
                if not page.elements and existing.elements:
                    if page.screenshot:
                        existing.screenshot = page.screenshot
                    break
                if page.screenshot:
                    pass
                else:
                    page.screenshot = existing.screenshot
                self._record.pages[index] = page
                break
        else:
            if len(self._record.pages) < _RECORD_MAX_PAGES:
                self._record.pages.append(page)

    def action(
        self, action: str, *, selector: str = "", value: str = "", url_after: str = ""
    ) -> None:
        if len(self._steps) >= _RECORD_MAX_STEPS:
            return
        self._steps.append(
            FlowStep(action=action, selector=selector, value=value, url_after=url_after)
        )

    def attach_screenshot(self, filename: str) -> None:
        if self._record.pages:
            self._record.pages[-1].screenshot = filename

    def build(self, *, notes: str = "") -> ExplorationRecord:
        """Finalize: group the sequential action log into flows split on
        navigations (each navigation starts a new segment named by its URL)."""
        flows: list[ExploredFlow] = []
        current: ExploredFlow | None = None
        for step in self._steps:
            if step.action == "navigate" or current is None:
                if current is not None and current.steps:
                    current.end_url = step.url_after or current.end_url
                    flows.append(current)
                label = step.url_after or step.value or self._record.target_url
                current = ExploredFlow(name=f"flow: {label}", start_url=step.url_after)
            current.steps.append(step)
        if current is not None and current.steps:
            last_page_url = self._record.pages[-1].url if self._record.pages else ""
            current.end_url = current.end_url or last_page_url
            flows.append(current)
        self._record.flows = flows[:20]
        self._record.notes = notes
        return self._record


class WebAutoPipeline:
    """One-shot orchestrator: instantiate per run, call an entry point once."""

    def __init__(
        self,
        *,
        language: str = "en",
        kb_names: list[str] | None = None,
        enabled_tools: list[str] | None = None,
        backend: str = "auto",
        max_explore_iterations: int = DEFAULT_MAX_EXPLORE_ITERATIONS,
        max_generate_iterations_per_script: int = DEFAULT_MAX_GENERATE_ITERATIONS_PER_SCRIPT,
        storage_state: dict[str, Any] | None = None,
        base_url: str = "",
    ) -> None:
        self.language = parse_language(language)
        # Pre-authenticated Playwright storageState of the selected
        # environment × test account (E3). Only the headless backend consumes
        # it — the real-browser backend already carries the user's session.
        self.storage_state = storage_state
        # Environment root URL (E4): generated scripts navigate relative to it,
        # even when exploration started on a deeper entry page.
        self.base_url = (base_url or "").rstrip("/")
        self.kb_names = [n.strip() for n in (kb_names or []) if n and n.strip()]
        self.kb_name = self.kb_names[0] if len(self.kb_names) == 1 else None
        self.enabled_tools = list(enabled_tools or [])
        self.backend_preference = normalize_backend(backend)
        self.max_explore_iterations = max(1, int(max_explore_iterations))
        self.max_generate_iterations_per_script = max(1, int(max_generate_iterations_per_script))

        self._budgets = get_capability_params("webauto")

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
        self._temperature = 0.4

        try:
            self._prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="webauto",
                    agent_name="pipeline",
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load webauto pipeline prompts: %s", exc)
            self._prompts = {}

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------
    async def run_explore(
        self,
        *,
        context: UnifiedContext,
        target_url: str,
        objective: str = "",
        source_briefing: str = "",
        run_id: str = "",
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Phase 1: drive a browser through the target and record it.

        Returns ``{"exploration", "summary_text", "backend", "finish_text"}``;
        the router persists the record on the run row.
        """
        client = build_openai_client(self.client_config)
        backend: BrowserBackend | None = None
        session: BrowserSession | None = None
        recorder = ExplorationRecorder(target_url, backend="unknown")
        try:
            backend = await resolve_backend(self.backend_preference)
            recorder = ExplorationRecorder(target_url, backend=backend.name)
            shots_dir = _shots_dir(run_id or context.session_id)

            async with stream.stage(STAGE_EXPLORING, source=SOURCE):
                await stream.progress(
                    self._t(
                        "notices.backend_selected",
                        backend=backend.name,
                        default=f"Browser backend: {backend.name}",
                    ),
                    source=SOURCE,
                    stage=STAGE_EXPLORING,
                )
                if self.storage_state and backend.name == "playwright":
                    backend.storage_state = self.storage_state
                session = await backend.open(target_url)
                # Record the entry page server-side: the open-navigation never
                # passes through a tool call, so without this the record stays
                # empty when the model only observes and thinks.
                recorder.action("navigate", value=target_url, url_after=session.current_url)
                try:
                    recorder.observe(await backend.observe(session))
                except Exception as exc:
                    logger.info("initial observation failed (%s): %s", target_url, exc)

                backend_note_key = (
                    "explore.backend_bsk" if backend.name == "bsk" else "explore.backend_playwright"
                )
                system_prompt = self._t(
                    "explore.system",
                    target_url=target_url,
                    max_steps=self.max_explore_iterations,
                    backend_note=self._t(backend_note_key),
                    tool_list=_browser_tool_list_text(),
                )
                system_prompt = append_language_directive(system_prompt, self.language)
                user_prompt = self._t(
                    "explore.user_template",
                    objective=objective.strip() or self._t("empty.no_objective"),
                    target_url=target_url,
                    source_briefing=source_briefing or self._t("empty.no_source_briefing"),
                )
                messages = self._build_system_user_messages(system_prompt, user_prompt)

                host = _ExploreLoopHost(
                    pipeline=self,
                    backend=backend,
                    session=session,
                    recorder=recorder,
                    shots_dir=shots_dir,
                    stream=stream,
                    context=context,
                    client=client,
                )
                outcome = await run_agentic_loop(
                    initial_messages=messages,
                    protocol=_PROTOCOL_EXPLORE,
                    client=client,
                    model=self.model,
                    completion_kwargs=self._completion_kwargs(
                        self._budgets["explore"]["max_tokens"]
                    ),
                    binding=self.binding,
                    tool_schemas=_browser_tool_schemas(),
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
            record = recorder.build()
            record.evidence_version = EVIDENCE_VERSION
            if not record.pages:
                await stream.progress(
                    self._t("notices.explore_empty"),
                    source=SOURCE,
                    stage=STAGE_EXPLORING,
                    metadata={"trace_kind": "warning"},
                )
            await self._emit_exploration_card(stream, record, finish_text)
            return {
                "exploration": record.to_dict(),
                "summary_text": finish_text,
                "finish_text": finish_text,
                "backend": backend.name,
            }
        except BackendUnavailableError as exc:
            await stream.progress(
                str(exc),
                source=SOURCE,
                stage=STAGE_EXPLORING,
                metadata={"trace_kind": "warning"},
            )
            await self._emit_visible_failure(stream, exc, stage=STAGE_EXPLORING)
            raise
        except Exception as exc:
            logger.exception("WebAutoPipeline.run_explore failed: %s", exc)
            await self._emit_visible_failure(stream, exc, stage=STAGE_EXPLORING)
            raise
        finally:
            if session is not None and backend is not None:
                try:
                    await backend.close(session)
                except Exception:
                    pass
            shutdown = getattr(backend, "shutdown", None)
            if shutdown is not None:
                try:
                    await shutdown()
                except Exception:
                    pass

    async def run_generate(
        self,
        *,
        context: UnifiedContext,
        target_url: str,
        objective: str = "",
        exploration: dict[str, Any] | None = None,
        points: list[dict[str, Any]] | None = None,
        source_briefing: str = "",
        script_language: str = DEFAULT_SCRIPT_LANGUAGE,
        num_scripts: int = DEFAULT_MAX_SCRIPTS,
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Phases 2+3: plan script blueprints, then generate each script.

        ``exploration`` is a stored record dict (``webauto_runs.exploration``);
        ``points`` are reviewed test-point rows from the testcase store.
        Traceability ids (point_ids / case_ids) are written server-side.
        """
        language = normalize_script_language(script_language)
        points = list(points or [])
        record = ExplorationRecord.from_dict(exploration or {})
        # Real-browser observations only carry ``@eN`` refs; re-capture the
        # same URLs headlessly so the generator gets data-testid / label /
        # placeholder evidence instead of guessing.
        record = await self._reobserve_with_headless(record, stream)
        exploration_briefing = (
            record.render_briefing()
            if (record.pages or record.flows)
            else self._t("empty.no_exploration")
        )
        max_scripts = max(1, min(int(num_scripts or DEFAULT_MAX_SCRIPTS), DEFAULT_MAX_SCRIPTS))

        client = build_openai_client(self.client_config)
        try:
            async with stream.stage(STAGE_PLANNING, source=SOURCE):
                blueprints = await self._plan_scripts(
                    target_url=target_url,
                    objective=objective,
                    exploration_briefing=exploration_briefing,
                    points=points,
                    source_briefing=source_briefing,
                    language=language,
                    num_scripts=max_scripts,
                    stream=stream,
                    client=client,
                )
            if not blueprints:
                raise RuntimeError(self._t("notices.plan_unusable"))

            scripts: list[GeneratedScript] = []
            async with stream.stage(STAGE_GENERATING, source=SOURCE):
                for index, blueprint in enumerate(blueprints):
                    script = await self._generate_one(
                        blueprint=blueprint,
                        target_url=target_url,
                        exploration_briefing=exploration_briefing,
                        record=record,
                        points=points,
                        previous_scripts=scripts,
                        script_number=index + 1,
                        total_scripts=len(blueprints),
                        context=context,
                        stream=stream,
                        client=client,
                    )
                    await self._emit_script(
                        stream=stream, script=script, index=index, total=len(blueprints)
                    )
                    scripts.append(script)

            result_payload = {
                "response": self._render_summary_markdown(scripts),
                "summary": {
                    "success": bool(scripts),
                    "requested": len(blueprints),
                    "completed": len(scripts),
                    "language": language,
                    "target_url": target_url,
                    "results": [s.to_dict() for s in scripts],
                },
                "mode": "scripts",
            }
            await emit_capability_result(stream, result_payload, source=SOURCE, usage=self.usage)
            return result_payload
        except Exception as exc:
            logger.exception("WebAutoPipeline.run_generate failed: %s", exc)
            await self._emit_visible_failure(stream, exc, stage=STAGE_GENERATING)
            raise

    async def run(
        self,
        *,
        context: UnifiedContext,
        target_url: str,
        objective: str = "",
        source_briefing: str = "",
        script_language: str = DEFAULT_SCRIPT_LANGUAGE,
        num_scripts: int = DEFAULT_MAX_SCRIPTS,
        run_id: str = "",
        stream: StreamBus,
    ) -> dict[str, Any]:
        """One-shot direct mode: explore, then generate from the fresh record."""
        explore_result = await self.run_explore(
            context=context,
            target_url=target_url,
            objective=objective,
            source_briefing=source_briefing,
            run_id=run_id,
            stream=stream,
        )
        result = await self.run_generate(
            context=context,
            target_url=target_url,
            objective=objective,
            exploration=explore_result.get("exploration"),
            source_briefing=source_briefing,
            script_language=script_language,
            num_scripts=num_scripts,
            stream=stream,
        )
        result["exploration"] = explore_result.get("exploration")
        result["backend"] = explore_result.get("backend")
        result["summary_text"] = explore_result.get("summary_text")
        return result

    async def _reobserve_with_headless(
        self, record: ExplorationRecord, stream: StreamBus
    ) -> ExplorationRecord:
        """Swap ``@eN``-only page observations for fresh headless ones.

        Only runs when the record came from the real-browser backend (its
        candidates lead with ``@e``) and Playwright is importable. Pages whose
        URL redirects (e.g. an expired login) keep their original observation;
        a failed re-observation is logged, never fatal.
        """
        if not record.pages:
            return record
        uses_refs = any(
            str(candidate).startswith("@")
            for page in record.pages
            for element in page.elements
            for candidate in element.selector_candidates
        )
        if not uses_refs and record.evidence_version >= EVIDENCE_VERSION:
            return record
        try:
            from deeptutor.services.webauto.backends import playwright_available

            if not playwright_available():
                return record
            from deeptutor.services.webauto.backends.playwright import PlaywrightBackend
        except Exception:
            return record

        backend = PlaywrightBackend()
        if self.storage_state:
            backend.storage_state = self.storage_state
        session = None
        replaced = 0
        try:
            for page in record.pages[:20]:
                url = str(page.url or "")
                if not url.startswith(("http://", "https://")):
                    continue
                try:
                    if session is None:
                        session = await backend.open(url)
                    else:
                        await backend.navigate(session, url)
                    fresh = await backend.observe(session)
                except Exception as exc:
                    logger.debug("headless re-observe failed for %s: %s", url, exc)
                    continue
                # A redirect means the page is not reachable without the
                # user's session — keep the original observation instead.
                if str(fresh.url or "").rstrip("/") != url.rstrip("/"):
                    continue
                if not fresh.elements:
                    continue
                fresh.screenshot = page.screenshot
                fresh.captured_at = page.captured_at or fresh.captured_at
                page.elements = fresh.elements
                page.title = fresh.title or page.title
                replaced += 1
        finally:
            if session is not None:
                try:
                    await backend.close(session)
                except Exception:
                    pass
            try:
                await backend.shutdown()
            except Exception:
                pass
        if replaced:
            record.evidence_version = EVIDENCE_VERSION
            await stream.progress(
                self._t("notices.headless_reobserved", count=replaced),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "info"},
            )
        return record

    # ------------------------------------------------------------------
    # Phase 2: Plan
    # ------------------------------------------------------------------
    async def _plan_scripts(
        self,
        *,
        target_url: str,
        objective: str,
        exploration_briefing: str,
        points: list[dict[str, Any]],
        source_briefing: str,
        language: str,
        num_scripts: int,
        stream: StreamBus,
        client: Any,
    ) -> list[ScriptBlueprint]:
        system_prompt = append_language_directive(
            self._t("plan.system", num_scripts=num_scripts), self.language
        )
        user_prompt = self._t(
            "plan.user_template",
            objective=objective.strip() or self._t("empty.no_objective"),
            target_url=target_url,
            exploration_briefing=exploration_briefing,
            points_block=self._render_points_block(points),
            source_briefing=source_briefing or self._t("empty.no_source_briefing"),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root="webauto-plan",
            label=self._t("labels.plan", default="Plan scripts"),
            stage=STAGE_PLANNING,
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_PLAN,
            stream=stream,
            stage=STAGE_PLANNING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["planning"]["max_tokens"],
        )
        return self._parse_blueprints(
            step.text, points=points, num_scripts=num_scripts, language=language
        )

    @staticmethod
    def _parse_blueprints(
        raw: str,
        *,
        points: list[dict[str, Any]],
        num_scripts: int,
        language: str,
    ) -> list[ScriptBlueprint]:
        """Validate the planner's JSON: unknown point ids are dropped, script
        keys de-duplicated, the count clamped. The model is not trusted."""
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict):
            return []
        raw_blueprints = data.get("blueprints")
        if not isinstance(raw_blueprints, list):
            return []
        known_point_ids = {int(p["id"]) for p in points if isinstance(p.get("id"), (int, float))}
        blueprints: list[ScriptBlueprint] = []
        seen_keys: set[str] = set()
        for item in raw_blueprints:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            key = str(item.get("script_key") or "").strip() or f"sc_{len(blueprints) + 1}"
            if key in seen_keys:
                key = f"{key}_{len(blueprints) + 1}"
            seen_keys.add(key)
            raw_ids = item.get("point_ids")
            point_ids: tuple[int, ...] = (
                tuple(
                    int(pid)
                    for pid in raw_ids
                    if isinstance(pid, (int, float)) and int(pid) in known_point_ids
                )
                if isinstance(raw_ids, list)
                else ()
            )
            blueprints.append(
                ScriptBlueprint(
                    script_key=key,
                    title=title[:200],
                    module=str(item.get("module") or "").strip()[:120],
                    language=language,
                    flow_ref=str(item.get("flow_ref") or "").strip()[:200],
                    assertions_hint=str(item.get("assertions_hint") or "").strip()[:500],
                    point_ids=point_ids,
                )
            )
            if len(blueprints) >= num_scripts:
                break
        return blueprints

    # ------------------------------------------------------------------
    # Phase 3: Generate one script
    # ------------------------------------------------------------------
    async def _generate_one(
        self,
        *,
        blueprint: ScriptBlueprint,
        target_url: str,
        exploration_briefing: str,
        record: ExplorationRecord,
        points: list[dict[str, Any]],
        previous_scripts: list[GeneratedScript],
        script_number: int,
        total_scripts: int,
        context: UnifiedContext,
        stream: StreamBus,
        client: Any,
    ) -> GeneratedScript:
        guide_key = (
            "script.guide_typescript"
            if blueprint.language == "typescript"
            else "script.guide_python"
        )
        prompt_base = self.base_url or target_url
        system_prompt = self._t(
            "script.system",
            language=blueprint.language,
            target_url=prompt_base,
            # Render the guide with the same kwargs: unformatted it leaked
            # literal ``{{ test, expect }}`` / ``{target_url}`` into the prompt.
            language_guide=self._t(guide_key, target_url=prompt_base),
        )
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "script.user_template",
            script_key=blueprint.script_key,
            title=blueprint.title,
            module=blueprint.module or self._t("empty.no_module"),
            language=blueprint.language,
            flow_ref=blueprint.flow_ref or "(no flow reference)",
            assertions_hint=blueprint.assertions_hint or "(no hint — derive from the record)",
            points_block=self._render_point_detail_block(blueprint, points),
            exploration_briefing=exploration_briefing,
            previous_scripts=self._render_previous_scripts(previous_scripts),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)

        host = _GenerateLoopHost(
            pipeline=self,
            blueprint=blueprint,
            stream=stream,
            context=context,
            client=client,
        )
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_GENERATE,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["script_finish"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=None,
            stream=stream,
            source=SOURCE,
            stage=STAGE_GENERATING,
            max_iterations=self.max_generate_iterations_per_script,
            host=host,
            usage=self.usage,
            stream_body_live=False,
            eager_sub_trace=True,
        )
        payload = _parse_script_payload(outcome.final_text)
        normalized = self._normalize_script_payload(blueprint, payload)
        issues = _collect_script_issues(normalized)
        if issues:
            await stream.progress(
                self._t("notices.repair_attempted"),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "warning"},
            )
            repaired = await self._repair_script_payload(
                blueprint=blueprint,
                payload=normalized,
                issues=issues,
                stream=stream,
                client=client,
            )
            if repaired:
                normalized = self._normalize_script_payload(blueprint, repaired)
                issues = _collect_script_issues(normalized)
            if issues:
                await stream.progress(
                    self._t("notices.repair_failed"),
                    source=SOURCE,
                    stage=STAGE_GENERATING,
                    metadata={"trace_kind": "warning"},
                )

        # Generation-side locator gate: every selector must be backed by an
        # element the explorer observed. One bounded rewrite with the evidence
        # digest follows; anything still unverified is reported, never hidden.
        unverified = verify_script_locators(str(normalized.get("content") or ""), record)
        if unverified and record.pages:
            await stream.progress(
                self._t("notices.evidence_rewrite_attempted"),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "warning", "unverified": unverified[:8]},
            )
            rewritten = await self._rewrite_with_evidence(
                blueprint=blueprint,
                payload=normalized,
                unverified=unverified,
                record=record,
                stream=stream,
                client=client,
            )
            if rewritten:
                normalized = self._normalize_script_payload(blueprint, rewritten)
                issues = _collect_script_issues(normalized)
            unverified = verify_script_locators(str(normalized.get("content") or ""), record)
        if unverified:
            issues = [*issues, *[f"unverified_locator:{item}" for item in unverified[:10]]]
            await stream.progress(
                self._t("notices.evidence_rewrite_failed"),
                source=SOURCE,
                stage=STAGE_GENERATING,
                metadata={"trace_kind": "warning", "unverified": unverified[:8]},
            )
        return self._payload_to_script(blueprint, normalized, issues=issues, target_url=target_url)

    async def _repair_script_payload(
        self,
        *,
        blueprint: ScriptBlueprint,
        payload: dict[str, Any],
        issues: list[str],
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any] | None:
        system_prompt = append_language_directive(self._t("repair.system"), self.language)
        user_prompt = self._t(
            "repair.user_template",
            title=blueprint.title,
            language=blueprint.language,
            invalid_payload=json.dumps(payload, ensure_ascii=False, indent=2)[:12_000],
            issues=json.dumps(issues, ensure_ascii=False),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"webauto-repair-{blueprint.script_key}",
            label=self._t("labels.repair", default="Repair script format"),
            stage=STAGE_GENERATING,
            trace_group=TRACE_GROUP_SCRIPTS,
            script_key=blueprint.script_key,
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
        return _parse_script_payload(step.text)

    async def _rewrite_with_evidence(
        self,
        *,
        blueprint: ScriptBlueprint,
        payload: dict[str, Any],
        unverified: list[str],
        record: ExplorationRecord,
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any] | None:
        """One bounded rewrite that replaces unobserved locators with the
        explorer's evidence. Part of generation — not the post-failure repair
        path — so delivery never depends on an LLM "healing" a broken run."""
        system_prompt = append_language_directive(self._t("script.evidence_fix_system"), self.language)
        user_prompt = self._t(
            "script.evidence_fix_user_template",
            title=blueprint.title,
            language=blueprint.language,
            content=str(payload.get("content") or "")[:16_000],
            unverified=json.dumps(unverified[:20], ensure_ascii=False),
            evidence=_locator_evidence_digest(record),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"webauto-evidence-{blueprint.script_key}",
            label=self._t("labels.evidence_fix", default="Evidence-based locator rewrite"),
            stage=STAGE_GENERATING,
            trace_group=TRACE_GROUP_SCRIPTS,
            script_key=blueprint.script_key,
        )
        try:
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=STAGE_GENERATING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["script_finish"]["max_tokens"],
            )
        except Exception:
            logger.exception("evidence rewrite failed for %s", blueprint.script_key)
            return None
        return _parse_script_payload(step.text)

    # ------------------------------------------------------------------
    # Failure self-healing (user-triggered, after a failed validation run)
    # ------------------------------------------------------------------
    async def repair_script(
        self,
        *,
        script: dict[str, Any],
        report: dict[str, Any],
        log_tail: str,
        exploration: dict[str, Any] | None = None,
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any]:
        """Propose a fix for a failed script: one bounded FINISH step whose
        input is the script + the structured failure report + the exploration
        record (fresh selectors). Returns ``{"content", "notes", "issues"}`` —
        the caller (router) never auto-applies; the user reviews the diff and
        confirms, then re-validates explicitly.
        """
        language = normalize_script_language(str(script.get("language") or ""))
        record = ExplorationRecord.from_dict(exploration or {})
        exploration_briefing = (
            record.render_briefing(max_chars=10_000)
            if (record.pages or record.flows)
            else self._t("empty.no_exploration")
        )
        failed_tests = [
            test
            for test in (report.get("tests") or [])
            if isinstance(test, dict) and test.get("status") not in ("passed", "skipped")
        ]
        failures_text = json.dumps(failed_tests[:10], ensure_ascii=False, indent=2)

        system_prompt = append_language_directive(
            self._t("repair_script.system", language=language), self.language
        )
        user_prompt = self._t(
            "repair_script.user_template",
            title=str(script.get("title") or ""),
            language=language,
            target_url=str(script.get("target_url") or ""),
            content=str(script.get("content") or ""),
            failures=failures_text,
            log_tail=log_tail[-4000:],
            exploration_briefing=exploration_briefing,
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"webauto-heal-{script.get('id') or 'x'}",
            label=self._t("labels.repair", default="Repair script format"),
            stage=STAGE_GENERATING,
            trace_group=TRACE_GROUP_SCRIPTS,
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
        payload = _parse_script_payload(step.text)
        content = str(payload.get("content") or "")
        issues = _collect_script_issues({"title": script.get("title"), "content": content})
        if issues and "missing_content" not in issues:
            # One format-repair pass for structural problems (e.g. a stray
            # wait_for_timeout slipped back in).
            repaired = await self._repair_script_payload(
                blueprint=ScriptBlueprint(
                    script_key=f"heal-{script.get('id') or 'x'}",
                    title=str(script.get("title") or ""),
                    language=language,
                ),
                payload={
                    "title": script.get("title"),
                    "content": content,
                    "notes": payload.get("notes") or "",
                },
                issues=issues,
                stream=stream,
                client=client,
            )
            if repaired and str(repaired.get("content") or "").strip():
                content = str(repaired["content"])
                issues = _collect_script_issues({"title": script.get("title"), "content": content})
        return {
            "content": content,
            "notes": str(payload.get("notes") or "").strip(),
            "issues": issues,
        }

    # ------------------------------------------------------------------
    # Payload parsing / normalization / validation
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_script_payload(
        blueprint: ScriptBlueprint, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = dict(payload or {})
        normalized["title"] = str(normalized.get("title") or "").strip() or blueprint.title
        normalized["module"] = str(normalized.get("module") or "").strip() or blueprint.module
        normalized["content"] = str(normalized.get("content") or "")
        normalized["notes"] = str(normalized.get("notes") or "").strip()
        return normalized

    def _payload_to_script(
        self,
        blueprint: ScriptBlueprint,
        payload: dict[str, Any],
        *,
        issues: list[str],
        target_url: str,
    ) -> GeneratedScript:
        return GeneratedScript(
            script_key=blueprint.script_key,
            title=str(payload.get("title") or "").strip()
            or f"[Generation failed] {blueprint.title}",
            module=str(payload.get("module") or "").strip(),
            target_url=target_url,
            language=blueprint.language,
            content=str(payload.get("content") or ""),
            notes=str(payload.get("notes") or "").strip(),
            point_ids=list(blueprint.point_ids),
            case_ids=[],
            metadata={"issues": issues} if issues else {},
        )

    # ------------------------------------------------------------------
    # Incremental emission
    # ------------------------------------------------------------------
    async def _emit_exploration_card(
        self, stream: StreamBus, record: ExplorationRecord, summary: str
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id("webauto-exploration"),
            phase=STAGE_EXPLORING,
            label=self._t("labels.explore", default="Explore pages"),
            call_kind=CALL_KIND_EXPLORATION,
            trace_id=record.target_url,
            trace_role="exploration",
            trace_group="stage",
            exploration=record.to_dict(),
        )
        await stream.content(
            summary or record.render_briefing(max_chars=4000),
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    async def _emit_script(
        self,
        *,
        stream: StreamBus,
        script: GeneratedScript,
        index: int,
        total: int,
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id(f"webauto-script-{index + 1}"),
            phase=STAGE_GENERATING,
            label=f"{self._t('labels.script', default='Script')} {index + 1}",
            call_kind=CALL_KIND_SCRIPT,
            trace_id=script.script_key,
            trace_role=TRACE_ROLE_SCRIPT,
            trace_group=TRACE_GROUP_SCRIPTS,
            script_index=index,
            total_scripts=total,
            web_script=script.to_dict(),
        )
        await stream.content(
            self._render_script_markdown(script, index + 1),
            source=SOURCE,
            stage=STAGE_GENERATING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------
    def _render_points_block(self, points: list[dict[str, Any]]) -> str:
        if not points:
            return self._t("empty.no_points")
        lines = []
        for point in points:
            point_id = point.get("id")
            title = str(point.get("title") or "").strip()
            intent = str(point.get("intent") or "").strip()
            line = f"- [id={point_id}] {title}"
            if intent:
                line += f" — {intent[:200]}"
            lines.append(line)
        return "\n".join(lines)

    def _render_point_detail_block(
        self, blueprint: ScriptBlueprint, points: list[dict[str, Any]]
    ) -> str:
        if not blueprint.point_ids:
            return ""
        by_id = {int(p["id"]): p for p in points if isinstance(p.get("id"), (int, float))}
        header = (
            "# Covered test points (the script must automate their behaviour)"
            if self.language == "en"
            else "# 覆盖的测试点(脚本必须自动化其行为)"
        )
        lines = [header]
        for point_id in blueprint.point_ids:
            point = by_id.get(point_id)
            if not point:
                continue
            lines.append(f"- [id={point_id}] {point.get('title') or ''}")
            intent = str(point.get("intent") or "").strip()
            if intent:
                lines.append(f"  intent: {intent[:400]}")
            steps_hint = point.get("type_payload")
            if isinstance(steps_hint, dict) and steps_hint.get("steps"):
                lines.append(f"  steps: {str(steps_hint['steps'])[:400]}")
        return "\n".join(lines)

    def _render_previous_scripts(self, scripts: list[GeneratedScript]) -> str:
        if not scripts:
            return self._t("empty.no_previous_scripts")
        return "\n".join(f"{i}. {s.title}" for i, s in enumerate(scripts, 1))

    def _render_script_markdown(self, script: GeneratedScript, ordinal: int) -> str:
        header = "脚本" if self.language == "zh" else "Script"
        lines = [
            f"### {header} {ordinal}: {script.title}",
            f"`{script.language}`" + (f" — {script.module}" if script.module else ""),
            "",
            f"```{'typescript' if script.language == 'typescript' else 'python'}",
            script.content,
            "```",
        ]
        if script.notes:
            label = "说明" if self.language == "zh" else "Notes"
            lines.append(f"\n**{label}:** {script.notes}")
        return "\n".join(lines).strip()

    def _render_summary_markdown(self, scripts: list[GeneratedScript]) -> str:
        return "\n\n".join(
            self._render_script_markdown(script, i + 1) for i, script in enumerate(scripts)
        )

    # ------------------------------------------------------------------
    # Visible failure
    # ------------------------------------------------------------------
    async def _emit_visible_failure(
        self, stream: StreamBus, exc: BaseException, *, stage: str
    ) -> None:
        call_id = new_call_id("webauto-failure")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label=self._t("labels.script", default="Script"),
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        )
        message = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        await stream.error(
            message,
            source=SOURCE,
            stage=stage,
            metadata=merge_trace_metadata(meta, {"trace_kind": "error"}),
        )

    # ------------------------------------------------------------------
    # Loop plumbing (mirrors the testcase pipeline's helpers)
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
            max_tokens = int(self._budgets["explore"]["max_tokens"])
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
                    label=self._t("labels.explore", default="Explore pages"),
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
                max_tokens=self._budgets["explore"]["max_tokens"],
                final_meta=final_meta,
            )
            calls += 1
            if step.label == LABEL_FINISH and not find_inline_labels(
                step.text, allowed_labels=_PROTOCOL_EXPLORE.allowed
            ):
                return step.text, True, calls
            messages.append(assistant_message(step.text[:500]))
            messages.append({"role": "user", "content": self._t("protocol.force_finish_repair")})
        return self._t("protocol.fallback_final"), False, calls

    def _build_system_user_messages(
        self, system_prompt: str, user_prompt: str
    ) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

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
                return value.format_map(_PassthroughFormatDict(kwargs))
            except (IndexError, ValueError):
                return value
        return value


# ---------------------------------------------------------------------------
# Script payload parsing / validation (module-level, testable)
# ---------------------------------------------------------------------------


def _parse_script_payload(raw: str) -> dict[str, Any]:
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


def _collect_script_issues(payload: dict[str, Any]) -> list[str]:
    """Schema + determinism checks on one generated script payload."""
    issues: list[str] = []
    if not str(payload.get("title") or "").strip():
        issues.append("missing_title")
    content = str(payload.get("content") or "")
    if not content.strip():
        issues.append("missing_content")
        return issues
    if "wait_for_timeout" in content or "waitForTimeout" in content:
        issues.append("forbidden_wait_for_timeout")
    if "expect(" not in content and "assert " not in content and "assert(" not in content:
        issues.append("missing_assertion")
    if "playwright" not in content:
        issues.append("missing_playwright_import")
    # Environment portability (E4): the runner injects baseURL + login state,
    # so absolute navigation pins a script to one environment.
    if _HARDCODED_GOTO_RE.search(content):
        issues.append("hardcoded_url_use_relative_path")
    # baseURL always ends with "/"; a leading "/" would drop its own path
    # (https://host/app + "/login" -> https://host/login).
    if _LEADING_SLASH_GOTO_RE.search(content):
        issues.append("leading_slash_drops_base_path_use_./_or_path_without_slash")
    if _HARDCODED_SECRET_RE.search(content):
        issues.append("hardcoded_credential_use_env_E2E_USERNAME_E2E_PASSWORD")
    return issues


_HARDCODED_GOTO_RE = re.compile(r"""\.goto\(\s*['"`]https?://""")

_LEADING_SLASH_GOTO_RE = re.compile(r"""\.goto\(\s*['"`]/(?!/)""")
# ``password = "secret"`` / ``PASSWORD: 'secret'``-style literals.
_HARDCODED_SECRET_RE = re.compile(r"""(?i)\b(?:password|passwd|pwd)\w*\s*[:=]\s*['"`][^'"`\s]{3,}['"`]""")


# ---------------------------------------------------------------------------
# Locator evidence (generation-side ground truth)
# ---------------------------------------------------------------------------
# Every locator the script uses must be backed by an element the explorer
# actually observed. This is a deterministic comparison — not an LLM repair —
# so a hallucinated selector can never be "fixed" into a passing script by the
# repair path; it simply never reaches the delivery gate.


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


# (kind, group indexes) — one pattern per Playwright locator API, TS + Python.
_LOCATOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("testid", re.compile(r"""get_?[bB]y_?[tT]est_?[iI]d\(\s*['"]([^'"]+)['"]""")),
    ("label", re.compile(r"""get_?[bB]y_?[lL]abel\(\s*['"]([^'"]+)['"]""")),
    ("placeholder", re.compile(r"""get_?[bB]y_?[pP]laceholder\(\s*['"]([^'"]+)['"]""")),
    (
        "role",
        re.compile(
            r"""get_?[bB]y_?[rR]ole\(\s*['"]([^'"]+)['"]\s*,\s*\{?\s*(?:name\s*[:=]\s*)['"]([^'"]+)['"]"""
        ),
    ),
    ("text", re.compile(r"""get_?[bB]y_?[tT]ext\(\s*['"]([^'"]+)['"]""")),
    ("css", re.compile(r"""\.locator\(\s*['"]([^'"]+)['"]""")),
)

_TESTID_IN_CSS_RE = re.compile(r"""\[data-testid\s*=\s*['"]?([^'"\]]+)""")
_ID_IN_CSS_RE = re.compile(r"""#([A-Za-z0-9_-]+)""")


def _record_locator_index(record: ExplorationRecord) -> dict[str, set[Any]]:
    """Build the evidence index from what the explorer actually observed."""
    index: dict[str, set[Any]] = {
        "testid": set(),
        "label": set(),
        "placeholder": set(),
        "role": set(),
        "text": set(),
        "css": set(),
        "id": set(),
    }
    for page in record.pages:
        for element in page.elements:
            if element.role and element.name:
                index["role"].add((_norm(element.role), _norm(element.name)))
            if element.text:
                index["text"].add(_norm(element.text)[:80])
            if element.name:
                index["text"].add(_norm(element.name)[:80])
            for candidate in element.selector_candidates:
                raw = str(candidate or "")
                if not raw or raw.startswith("@"):
                    continue
                matched = False
                for kind, pattern in _LOCATOR_PATTERNS:
                    for hit in pattern.finditer(raw):
                        matched = True
                        if kind == "role":
                            index["role"].add((_norm(hit.group(1)), _norm(hit.group(2))))
                        else:
                            index[kind].add(_norm(hit.group(1)))
                if not matched:
                    # Legacy CSS candidate strings (pre-Playwright form).
                    index["css"].add(_norm(raw))
                for testid in _TESTID_IN_CSS_RE.findall(raw):
                    index["testid"].add(_norm(testid))
                for element_id in _ID_IN_CSS_RE.findall(raw):
                    index["id"].add(_norm(element_id))
    return index


def verify_script_locators(content: str, record: ExplorationRecord) -> list[str]:
    """Return the script locators with no evidence in the exploration record."""
    if not record.pages:
        return []
    index = _record_locator_index(record)
    unverified: list[str] = []
    seen: set[str] = set()
    for kind, pattern in _LOCATOR_PATTERNS:
        for match in pattern.finditer(content or ""):
            if kind == "role":
                key: Any = (_norm(match.group(1)), _norm(match.group(2)))
                label = f"getByRole('{match.group(1)}', {{ name: '{match.group(2)}' }})"
            else:
                key = _norm(match.group(1))
                label = f"{kind}:{match.group(1)}"
            if kind == "css":
                if key in index["css"]:
                    continue
                # Structural CSS is acceptable only when it pins an observed
                # id / testid; a bare positional path is a guess.
                if any(f"#{i}" in key for i in index["id"]) or any(
                    f"data-testid" in key and t in key for t in index["testid"]
                ):
                    continue
            elif key in index[kind]:
                continue
            else:
                # Text locators may target a visible label we captured as a
                # role name instead of raw text.
                if kind == "text" and any(key in t or t in key for t in index["text"]):
                    continue
            if label not in seen:
                seen.add(label)
                unverified.append(label)
    return unverified


def _locator_evidence_digest(record: ExplorationRecord, limit: int = 120) -> str:
    """Compact, deduplicated list of observed locators for the rewrite pass."""
    index = _record_locator_index(record)
    lines: list[str] = []
    for kind in ("testid", "label", "placeholder", "role", "text"):
        for value in sorted(index[kind])[: limit // 5]:
            if kind == "role":
                lines.append(f"getByRole('{value[0]}', {{ name: '{value[1]}' }})")
            else:
                lines.append(f"{kind}:{value}")
    for value in sorted(index["id"])[: limit // 5]:
        lines.append(f"id:{value}")
    return "\n".join(lines[:limit])


def _browser_tool_list_text() -> str:
    """Human-readable tool list for the explore system prompt."""
    lines = []
    for schema in _browser_tool_schemas():
        fn = schema["function"]
        params = ", ".join((fn["parameters"].get("properties") or {}).keys())
        lines.append(f"- {fn['name']}({params}) — {fn['description']}")
    return "\n".join(lines)


def _shots_dir(run_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", run_id or "run")
    path = get_path_service().get_user_root() / "webauto" / "shots" / safe
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# LoopHosts
# ---------------------------------------------------------------------------


class _BaseLoopHost:
    """Common LoopHost wiring shared by explore + generate hosts."""

    _stage: str = ""
    _trace_id_prefix: str = "iter"

    def __init__(
        self,
        *,
        pipeline: WebAutoPipeline,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        self._pipeline = pipeline
        self._stream = stream
        self._context = context
        self._client = client

    async def guard_context_window(self, messages: list[dict[str, Any]]) -> None:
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
        return await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=self._context,
            stream=self._stream,
            source=SOURCE,
            stage=self._stage,
            iteration_index=iteration,
            registry=self._pipeline.registry,
            tool_call_label=self._pipeline._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._pipeline._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._pipeline._t("notices.empty_tool_result"),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._pipeline._t),
            trace_id_prefix=self._trace_id_prefix,
        )

    async def resolve_pause(self, dispatch: DispatchOutcome) -> bool:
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


class _ExploreLoopHost(_BaseLoopHost):
    """Drives the Explore phase; ``browser_*`` calls go straight to the
    backend (sequential, stateful) and update the recorder."""

    _stage = STAGE_EXPLORING
    _trace_id_prefix = "webauto-explore-iter"

    def __init__(
        self,
        *,
        pipeline: WebAutoPipeline,
        backend: BrowserBackend,
        session: BrowserSession,
        recorder: ExplorationRecorder,
        shots_dir: Path,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        super().__init__(pipeline=pipeline, stream=stream, context=context, client=client)
        self._backend = backend
        self._session = session
        self._recorder = recorder
        self._shots_dir = shots_dir
        self._shot_count = 0

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"webauto-explore-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group="stage",
        )
        final_call_id = new_call_id("webauto-explore-final")
        final_meta = build_trace_metadata(
            call_id=final_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.explore", default="Explore pages"),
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
            trace_root="webauto-explore",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": "stage",
            },
            stream_body_live=True,
        )

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        """Browser calls execute sequentially against the backend (browser
        state is inherently serial); any non-browser calls in the same batch
        are delegated to the registry dispatcher afterwards."""
        browser_calls: list[dict[str, Any]] = []
        other_calls: list[dict[str, Any]] = []
        for call in tool_calls:
            name = _tool_call_name(call)
            if name in BROWSER_TOOL_NAMES:
                browser_calls.append(call)
            else:
                other_calls.append(call)

        browser_messages: list[dict[str, Any]] = []
        for call in browser_calls[:3]:  # sequential budget per iteration
            browser_messages.append(await self._execute_browser_tool(call))
        if other_calls:
            delegated = await super().dispatch_tools(iteration=iteration, tool_calls=other_calls)
            # DispatchOutcome is frozen — merge via construction, not assignment.
            return DispatchOutcome(
                sources=list(delegated.sources),
                tool_messages=[*browser_messages, *delegated.tool_messages],
                tool_metadata_by_id=dict(delegated.tool_metadata_by_id),
                terminate=delegated.terminate,
                terminate_payload=delegated.terminate_payload,
                pause=delegated.pause,
                pause_payload=delegated.pause_payload,
                pause_tool_call_id=delegated.pause_tool_call_id,
            )
        return DispatchOutcome(tool_messages=browser_messages)

    async def _execute_browser_tool(self, call: dict[str, Any]) -> dict[str, Any]:
        tc_id = str(call.get("id") or new_call_id("browser"))
        name = _tool_call_name(call)
        raw_args = (call.get("function") or {}).get("arguments") or call.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except (json.JSONDecodeError, TypeError):
            args = {}
        await self._stream.tool_call(
            tool_name=name,
            args=args,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata={"trace_kind": "tool_call"},
        )
        try:
            result_text = await self._run_browser_action(name, args)
        except Exception as exc:
            result_text = f"ERROR: {type(exc).__name__}: {exc}"
            logger.info("browser tool %s failed: %s", name, exc)
        live = await self._capture_live_frame(name)
        await self._stream.tool_result(
            tool_name=name,
            result=result_text[:_OBSERVATION_MAX_CHARS],
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata={"trace_kind": "tool_result", "ok": not result_text.startswith("ERROR"), **live},
        )
        return {
            "role": "tool",
            "tool_call_id": tc_id,
            "name": name,
            "content": result_text[:_OBSERVATION_MAX_CHARS],
        }

    async def _capture_live_frame(self, name: str) -> dict[str, Any]:
        """Small viewport JPEG after each action for the live run view (X3).

        Headless backend only (cheap there; the real-browser backend is the
        user's own window). Never fails the step: returns {} on any error."""
        session = self._session
        meta: dict[str, Any] = {"url": getattr(session, "current_url", "") or ""}
        if self._backend.name != "playwright" or name == "browser_screenshot":
            return meta
        self._live_seq = getattr(self, "_live_seq", 0) + 1
        filename = f"live-{self._live_seq:03d}.jpg"
        try:
            page = session.state.get("page")
            await asyncio.wait_for(
                page.screenshot(path=str(self._shots_dir / filename), type="jpeg", quality=55),
                timeout=8,
            )
            meta["frame"] = filename
            meta["frame_run"] = self._shots_dir.name
        except Exception:
            logger.debug("live frame capture failed", exc_info=True)
        return meta

    async def _run_browser_action(self, name: str, args: dict[str, Any]) -> str:
        backend = self._backend
        session = self._session
        if name == "browser_navigate":
            url = str(args.get("url") or "").strip()
            if not url:
                return "ERROR: url is required"
            text = await backend.navigate(session, url)
            self._recorder.action("navigate", value=url, url_after=session.current_url)
            return text
        if name == "browser_observe":
            page = await backend.observe(session)
            self._recorder.observe(page)
            return _render_observation_for_model(page)
        if name == "browser_click":
            selector = str(args.get("selector") or "").strip()
            text = await backend.click(session, selector)
            self._recorder.action("click", selector=selector, url_after=session.current_url)
            return text
        if name == "browser_fill":
            selector = str(args.get("selector") or "").strip()
            value = str(args.get("value") or "")
            submit = bool(args.get("submit")) or value.endswith("\n")
            text = await backend.fill(session, selector, value.rstrip("\n") if submit else value)
            self._recorder.action(
                "fill", selector=selector, value=value.rstrip("\n"), url_after=session.current_url
            )
            if submit:
                press = getattr(backend, "press", None)
                if press is None:
                    return text + " (this browser backend cannot press keys; click the submit button instead)"
                text += "; " + await press(session, selector, "Enter")
                self._recorder.action("press", selector=selector, value="Enter", url_after=session.current_url)
            return text
        if name == "browser_select":
            selector = str(args.get("selector") or "").strip()
            value = str(args.get("value") or "")
            text = await backend.select(session, selector, value)
            self._recorder.action(
                "select", selector=selector, value=value, url_after=session.current_url
            )
            return text
        if name == "browser_wait_for":
            selector = str(args.get("selector") or "").strip()
            timeout_ms = int(args.get("timeout_ms") or 10_000)
            text = await backend.wait_for(session, selector, timeout_ms)
            self._recorder.action("wait", selector=selector, url_after=session.current_url)
            return text
        if name == "browser_back":
            text = await backend.back(session)
            self._recorder.action("back", url_after=session.current_url)
            return text
        if name == "browser_screenshot":
            self._shot_count += 1
            filename = f"shot_{self._shot_count:02d}.png"
            out_path = self._shots_dir / filename
            full_page = bool(args.get("full_page"))
            await backend.screenshot(session, str(out_path), full_page=full_page)
            self._recorder.attach_screenshot(filename)
            return f"Screenshot saved: {filename}"
        return f"ERROR: unknown browser tool {name}"


class _GenerateLoopHost(_BaseLoopHost):
    """Drives one script's loop; FINISH is buffered for JSON parsing."""

    _stage = STAGE_GENERATING

    def __init__(
        self,
        *,
        pipeline: WebAutoPipeline,
        blueprint: ScriptBlueprint,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        super().__init__(pipeline=pipeline, stream=stream, context=context, client=client)
        self._blueprint = blueprint
        self._trace_id_prefix = f"webauto-{blueprint.script_key}-iter"

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"webauto-{self._blueprint.script_key}-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_GENERATING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group=TRACE_GROUP_SCRIPTS,
            script_key=self._blueprint.script_key,
        )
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
            trace_root=f"webauto-{self._blueprint.script_key}",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": TRACE_GROUP_SCRIPTS,
                "script_key": self._blueprint.script_key,
            },
            stream_body_live=False,
        )


def _tool_call_name(call: dict[str, Any]) -> str:
    """Tool-call entries are flat in label mode (``{"id", "name", "arguments"}``)
    and nested on the wire (``{"function": {"name", ...}}``) — accept both."""
    return str(call.get("name") or (call.get("function") or {}).get("name") or "")


def _render_observation_for_model(page: PageObservation) -> str:
    """Compact text rendering of one observation for the tool-result message."""
    lines = [f"URL: {page.url}", f"Title: {page.title}", "Elements:"]
    for index, element in enumerate(page.elements[:40], 1):
        label = element.name or element.text
        candidates = " | ".join(element.selector_candidates[:3])
        lines.append(f"{index}. <{element.tag or element.role or '?'}> {label} → {candidates}")
    if not page.elements:
        lines.append("(no interactive elements detected)")
    return "\n".join(lines)


__all__ = [
    "WebAutoPipeline",
    "ExplorationRecorder",
    "CALL_KIND_EXPLORATION",
    "CALL_KIND_SCRIPT",
    "STAGE_EXPLORING",
    "STAGE_GENERATING",
    "STAGE_PLANNING",
]
