"""Test-design API: case library + test-point review (REST), analysis and
generation (WebSocket).

Additive module of the intelligent-testing surface — it reuses the shared
StreamBus / agentic runtime but never touches the chat or question routers.

Pipeline shape (v2, see ``docs/design/test-point-review-design.md``):

* ``WS /ws/testcase/analyze`` — requirement → scenario tree → test points
  (with verbatim, server-verified source quotes), persisted as an analysis
  batch for human review.
* ``WS /ws/testcase/generate`` — two modes:
    * review mode: ``{analysis_batch_id, point_ids}`` expands the approved
      points into cases (N:M-linked back to them);
    * direct mode (legacy contract): objective + sources runs analysis
      internally, auto-approves all points, and generates in one stream.

Generated cases are persisted with ``status="draft"``; the library UI flips
them to ``adopted`` explicitly.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.logging import (
    bind_log_context,
    capture_process_logs,
)
from deeptutor.services.path_service import get_path_service  # noqa: F401  (per-user resolution side effect)
from deeptutor.services.testcase import get_testcase_store
from deeptutor.utils.error_utils import format_exception_message

logger = logging.getLogger(__name__)

router = APIRouter()
ws_router = APIRouter()


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class CaseStepModel(BaseModel):
    action: str = ""
    expected: str = ""


class CaseCreateRequest(BaseModel):
    title: str
    module: str = ""
    case_type: str = "functional"
    test_category: str = ""
    priority: str = "P1"
    design_method: str = "scenario"
    preconditions: str = ""
    steps: list[CaseStepModel] = Field(default_factory=list)
    requirement_ref: str = ""


class CaseUpdateRequest(BaseModel):
    title: str | None = None
    module: str | None = None
    case_type: str | None = None
    test_category: str | None = None
    priority: str | None = None
    design_method: str | None = None
    preconditions: str | None = None
    steps: list[CaseStepModel] | None = None
    requirement_ref: str | None = None
    status: str | None = None
    type_payload: dict[str, Any] | None = None


class BulkIdsRequest(BaseModel):
    ids: list[int]


class BulkStatusRequest(BaseModel):
    ids: list[int]
    status: str


class ModuleCreateRequest(BaseModel):
    name: str
    parent_id: int | None = None


class PointUpdateRequest(BaseModel):
    title: str | None = None
    intent: str | None = None
    module: str | None = None
    test_category: str | None = None
    design_methods: list[str] | None = None
    priority_suggested: str | None = None
    scenario_id: int | None = None
    type_payload: dict[str, Any] | None = None
    source_quotes: list[dict[str, Any]] | None = None
    review_comment: str | None = None


class BulkReviewRequest(BaseModel):
    ids: list[int]
    action: str  # "approve" | "reject"
    comment: str = ""


class PointCreateRequest(BaseModel):
    batch_id: str
    scenario_id: int | None = None
    title: str
    intent: str = ""
    module: str = ""
    test_category: str = "functional"
    design_methods: list[str] = Field(default_factory=list)
    priority_suggested: str = "P1"
    type_payload: dict[str, Any] = Field(default_factory=dict)
    source_quotes: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# REST: case library
# ---------------------------------------------------------------------------


@router.get("/cases")
async def list_cases(
    module: str = Query(default=""),
    case_type: str = Query(default=""),
    test_category: str = Query(default=""),
    priority: str = Query(default=""),
    status: str = Query(default=""),
    q: str = Query(default=""),
    batch_id: str = Query(default=""),
    analysis_batch_id: str = Query(default=""),
    stale: bool = Query(default=False),
    point_id: int | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    store = get_testcase_store()
    rows, total = store.list_cases(
        module=module,
        case_type=case_type,
        test_category=test_category,
        priority=priority,
        status=status,
        query=q,
        batch_id=batch_id,
        analysis_batch_id=analysis_batch_id,
        stale=stale,
        point_id=point_id,
        limit=limit,
        offset=offset,
    )
    point_map = store.point_ids_for_cases(
        [int(c["id"]) for c in rows if c.get("id") is not None]
    )
    all_point_ids = sorted({pid for ids in point_map.values() for pid in ids})
    point_brief = {
        int(p["id"]): p for p in store.get_points(all_point_ids)
    } if all_point_ids else {}
    for case in rows:
        ids = point_map.get(int(case["id"]), [])
        case["point_ids"] = ids
        case["test_points"] = [
            {
                "id": pid,
                "batch_id": point_brief[pid]["batch_id"],
                "title": point_brief[pid]["title"],
                "intent": point_brief[pid]["intent"],
            }
            for pid in ids
            if pid in point_brief
        ]
    return {"cases": rows, "total": total}


@router.post("/cases", status_code=201)
async def create_case(payload: CaseCreateRequest):
    store = get_testcase_store()
    ids = store.insert_cases(
        [
            {
                "title": payload.title,
                "module": payload.module,
                "case_type": payload.case_type,
                "test_category": payload.test_category,
                "priority": payload.priority,
                "design_method": payload.design_method,
                "preconditions": payload.preconditions,
                "steps": [s.model_dump() for s in payload.steps],
                "requirement_ref": payload.requirement_ref,
                "source": "manual",
            }
        ],
        status="adopted",
    )
    return {"id": ids[0]}


@router.patch("/cases/{case_id}")
async def update_case(case_id: int, payload: CaseUpdateRequest):
    store = get_testcase_store()
    fields = payload.model_dump(exclude_none=True)
    if "steps" in fields and fields["steps"] is not None:
        fields["steps"] = [
            s if isinstance(s, dict) else s for s in fields["steps"]
        ]
    if not fields:
        return {"updated": False}
    updated = store.update_case(case_id, fields)
    return {"updated": updated, "case": store.get_case(case_id)}


@router.post("/cases/status")
async def bulk_set_status(payload: BulkStatusRequest):
    store = get_testcase_store()
    updated = store.set_status(payload.ids, payload.status)
    return {"updated": updated}


@router.post("/cases/delete")
async def bulk_delete(payload: BulkIdsRequest):
    store = get_testcase_store()
    deleted = store.delete_cases(payload.ids)
    return {"deleted": deleted}


@router.get("/cases/{case_id}")
async def get_case(case_id: int):
    store = get_testcase_store()
    case = store.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    case["point_ids"] = [int(p["id"]) for p in case.get("test_points") or []]
    return case


@router.get("/modules")
async def list_modules():
    return {"modules": get_testcase_store().list_modules()}


@router.post("/modules", status_code=201)
async def create_module(payload: ModuleCreateRequest):
    return get_testcase_store().create_module(payload.name, payload.parent_id)


@router.delete("/modules/{module_id}")
async def delete_module(module_id: int):
    deleted = get_testcase_store().delete_module(module_id)
    return {"deleted": deleted}


@router.get("/stats")
async def testcase_stats():
    return get_testcase_store().stats()


@router.get("/batches")
async def list_batches(limit: int = Query(default=20, ge=1, le=100)):
    return {"batches": get_testcase_store().list_batches(limit=limit)}


@router.get("/resources")
async def list_generation_resources():
    """Resource-center picks available as generation sources.

    Aggregates notebooks, reading materials, the question-bank size, and the
    LLM-Wiki spaces so the design workbench renders its pickers in one fetch.
    """
    notebooks: list[dict[str, Any]] = []
    try:
        from deeptutor.services.notebook import notebook_manager

        for nb in notebook_manager.list_notebooks():
            notebooks.append(
                {
                    "id": str(nb.get("id") or ""),
                    "name": str(nb.get("name") or ""),
                    "record_count": int(nb.get("record_count") or 0),
                }
            )
    except Exception:
        logger.debug("notebook listing failed for resources", exc_info=True)

    materials: list[dict[str, Any]] = []
    try:
        from deeptutor.reading import ReadingStore

        for manifest in ReadingStore().list_materials():
            materials.append(
                {
                    "id": str(getattr(manifest, "material_id", "") or ""),
                    "title": str(
                        getattr(manifest, "title", "")
                        or getattr(manifest, "filename", "")
                        or ""
                    ),
                    "format": str(getattr(manifest, "content_format", "") or ""),
                }
            )
    except Exception:
        logger.debug("reading material listing failed for resources", exc_info=True)

    question_bank_total = 0
    try:
        from deeptutor.services.session import get_sqlite_session_store

        listing = await get_sqlite_session_store().list_notebook_entries(limit=1)
        question_bank_total = int(listing.get("total") or 0)
    except Exception:
        logger.debug("question bank count failed for resources", exc_info=True)

    wiki_spaces: list[dict[str, Any]] = []
    try:
        from deeptutor.services.wiki import get_wiki_store

        for space in get_wiki_store().list_spaces():
            wiki_spaces.append(
                {
                    "id": space["id"],
                    "name": space["name"],
                    "status": space["status"],
                    "page_count": space.get("page_count", 0),
                }
            )
    except Exception:
        logger.debug("wiki space listing failed for resources", exc_info=True)

    return {
        "notebooks": notebooks,
        "reading_materials": materials,
        "question_bank_total": question_bank_total,
        "wiki_spaces": wiki_spaces,
    }


# ---------------------------------------------------------------------------
# REST: analysis batches (test-point review)
# ---------------------------------------------------------------------------


@router.get("/analysis-batches")
async def list_analysis_batches(limit: int = Query(default=20, ge=1, le=100)):
    return {"batches": get_testcase_store().list_analysis_batches(limit=limit)}


@router.get("/analysis-batches/{batch_id}")
async def get_analysis_batch(batch_id: str):
    store = get_testcase_store()
    batch = store.get_analysis_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Analysis batch not found")
    return {
        "batch": batch,
        "scenarios": store.list_scenarios(batch_id),
        "coverage": store.coverage_matrix(batch_id),
    }


@router.delete("/analysis-batches/{batch_id}")
async def delete_analysis_batch(batch_id: str):
    """Delete an analysis batch with its scenarios and test points (case↔
    point links are removed; the generated cases themselves are kept)."""
    store = get_testcase_store()
    batch = store.get_analysis_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Analysis batch not found")
    if batch.get("status") == "running":
        raise HTTPException(status_code=409, detail="Analysis batch is still running")
    store.delete_analysis_batch(batch_id)
    return {"deleted": True}


@router.get("/points")
async def list_points(
    batch_id: str = Query(default=""),
    review_status: str = Query(default=""),
    test_category: str = Query(default=""),
    needs_attention: bool = Query(default=False),
    attention_reason: str = Query(default=""),
    scenario_id: int | None = Query(default=None),
    q: str = Query(default=""),
    expert_verdict: str = Query(default=""),
    expert_disagrees: bool = Query(default=False),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    if not batch_id:
        raise HTTPException(status_code=400, detail="batch_id is required")
    points, total = get_testcase_store().list_points(
        batch_id=batch_id,
        review_status=review_status,
        test_category=test_category,
        needs_attention=needs_attention,
        attention_reason=attention_reason,
        scenario_id=scenario_id,
        query=q,
        expert_verdict=expert_verdict,
        expert_disagrees=expert_disagrees,
        limit=limit,
        offset=offset,
    )
    return {"points": points, "total": total}


@router.get("/points/{point_id}")
async def get_point(point_id: int):
    store = get_testcase_store()
    point = store.get_point(point_id)
    if point is None:
        raise HTTPException(status_code=404, detail="Test point not found")
    return {"point": point, "cases": store.list_cases_for_point(point_id)}


@router.patch("/points/{point_id}")
async def update_point(point_id: int, payload: PointUpdateRequest):
    store = get_testcase_store()
    fields = payload.model_dump(exclude_none=True)
    if not fields:
        return {"updated": False, "point": store.get_point(point_id)}
    updated = store.update_point(point_id, fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Test point not found")
    return {"updated": True, "point": store.get_point(point_id)}


@router.post("/points/review")
async def review_points(payload: BulkReviewRequest):
    updated = get_testcase_store().review_points(
        payload.ids, payload.action, payload.comment
    )
    return {"updated": updated}


# ---------------------------------------------------------------------------
# REST: expert review (Partner / Partner Group advisory verdicts)
# ---------------------------------------------------------------------------


class ExpertReviewerSpec(BaseModel):
    kind: str = Field(pattern="^(partner|group)$")
    id: str


class ExpertReviewRequest(BaseModel):
    batch_id: str
    point_ids: list[int] | None = None
    reviewer: ExpertReviewerSpec


def _validate_expert_reviewer(payload: ExpertReviewRequest, user: Any) -> None:
    """Synchronous access checks so 403/404 surface on the POST, not mid-task."""
    from deeptutor.multi_user.partner_access import can_use_partner
    from deeptutor.services.partners import get_partner_manager

    if payload.reviewer.kind == "partner":
        manager = get_partner_manager()
        if manager.load_config(payload.reviewer.id) is None:
            raise HTTPException(status_code=404, detail="Partner not found")
        if not can_use_partner(payload.reviewer.id, user):
            raise HTTPException(status_code=403, detail="Partner is not assigned to you")
        return
    from deeptutor.services.partner_groups.manager import get_partner_group_manager

    group = get_partner_group_manager().get_group(payload.reviewer.id)
    if group is None:
        raise HTTPException(status_code=404, detail="Partner Group not found")
    if not user.is_admin and str(getattr(group, "owner_id", "") or "") != user.id:
        raise HTTPException(status_code=403, detail="You cannot use this Partner Group")
    if not any(can_use_partner(pid, user) for pid in group.member_ids):
        raise HTTPException(
            status_code=403, detail="No usable Partner in this group"
        )


async def _run_expert_review_task(entry: Any, *, payload: ExpertReviewRequest, user: Any) -> dict[str, Any]:
    """Registry runner for ``POST /points/expert-review`` (no socket access)."""
    from deeptutor.services.settings.interface_settings import get_response_language
    from deeptutor.services.testcase.expert_reviewer import (
        ExpertReviewerRef,
        run_expert_review,
    )

    task_manager = TaskIDManager.get_instance()
    task_id = entry.id
    try:
        summary = await run_expert_review(
            batch_id=payload.batch_id,
            point_ids=payload.point_ids,
            reviewer=ExpertReviewerRef(
                kind=payload.reviewer.kind, id=payload.reviewer.id  # type: ignore[arg-type]
            ),
            run_id=task_id,
            user=user,
            bus=entry.bus,
            language=get_response_language(default="zh"),
        )
        task_manager.update_task_status(task_id, "completed")
        return {"final_type": "expert_review_summary", "payload": summary}
    except asyncio.CancelledError:
        task_manager.update_task_status(task_id, "cancelled")
        raise
    except Exception as exc:
        error_msg = format_exception_message(exc)
        logger.error("[%s] Expert review error: %s", task_id, error_msg)
        task_manager.update_task_status(task_id, "error", error=error_msg)
        raise


@router.post("/points/expert-review", status_code=202)
async def start_expert_review(payload: ExpertReviewRequest):
    """Start an advisory expert review over a batch's points.

    Returns a task id; clients attach over the existing testcase task socket
    for ``expert_review_progress`` frames and the terminal
    ``expert_review_summary``. Verdicts land in each point's ``ai_review`` —
    never in ``review_status``, which stays human-only.
    """
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    store = get_testcase_store()
    if store.get_analysis_batch(payload.batch_id) is None:
        raise HTTPException(status_code=404, detail="Analysis batch not found")
    user = get_current_user()
    _validate_expert_reviewer(payload, user)

    task_manager = TaskIDManager.get_instance()
    task_id = task_manager.generate_task_id(
        "testcase_expert_review",
        f"expert_review_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}",
    )
    reviewer_label = f"{payload.reviewer.kind}:{payload.reviewer.id}"
    await get_testcase_task_registry().start(
        task_id,
        kind="expert_review",
        objective=f"expert review by {reviewer_label}",
        meta={"request": payload.model_dump()},
        runner=lambda entry: _run_expert_review_task(entry, payload=payload, user=user),
    )
    return {"task_id": task_id}


@router.post("/points", status_code=201)
async def create_point(payload: PointCreateRequest):
    store = get_testcase_store()
    if store.get_analysis_batch(payload.batch_id) is None:
        raise HTTPException(status_code=404, detail="Analysis batch not found")
    point_id = store.create_manual_point(
        payload.batch_id,
        {
            "scenario_id": payload.scenario_id,
            "title": payload.title,
            "intent": payload.intent,
            "module": payload.module,
            "test_category": payload.test_category,
            "design_methods": payload.design_methods,
            "priority_suggested": payload.priority_suggested,
            "type_payload": payload.type_payload,
            "source_quotes": payload.source_quotes,
        },
    )
    return {"id": point_id, "point": store.get_point(point_id)}


class MovePointsRequest(BaseModel):
    ids: list[int]
    scenario_id: int | None = None


@router.post("/points/move")
async def move_points(payload: MovePointsRequest):
    """Bulk-assign points to a scenario (null → cross-cutting bucket)."""
    moved = get_testcase_store().move_points(payload.ids, payload.scenario_id)
    return {"moved": moved}


@router.post("/points/delete")
async def delete_points(payload: BulkIdsRequest):
    deleted = get_testcase_store().delete_points(payload.ids)
    return {"deleted": deleted}


class ClearPointsRequest(BaseModel):
    batch_id: str


@router.post("/points/clear")
async def clear_points(payload: ClearPointsRequest):
    """Delete all test points of one analysis batch (their case links go too;
    the cases themselves are kept)."""
    deleted = get_testcase_store().clear_points(payload.batch_id)
    return {"deleted": deleted}


@router.delete("/scenarios/{scenario_id}")
async def delete_scenario(scenario_id: int):
    """Delete a scenario grouping; its test points become unscoped."""
    deleted = get_testcase_store().delete_scenario(scenario_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"deleted": deleted}


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: int):
    """The exact source briefing an analysis anchored on — the review UI
    fetches it to preview + highlight a quote's origin."""
    snapshot = get_testcase_store().get_snapshot(snapshot_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return snapshot


# ---------------------------------------------------------------------------
# REST: automation export (channel-grouped, for downstream harnesses)
# ---------------------------------------------------------------------------


@router.get("/export/automation")
async def export_automation(
    test_category: str = Query(default=""),
    status: str = Query(default="adopted"),
    limit: int = Query(default=1000, ge=1, le=5000),
):
    cases = get_testcase_store().export_automation(
        test_category=test_category, status=status, limit=limit
    )
    return {"cases": cases, "total": len(cases), "test_category": test_category, "status": status}


@router.get("/tasks")
async def list_testcase_tasks(limit: int = Query(default=20, ge=1, le=100)):
    """Task center: recent analysis/generation runs with live progress.

    Tasks live in the process-wide registry and outlive their socket, so the
    page can navigate away and re-attach later (WS ``{"attach": task_id}``).
    """
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    return {
        "tasks": registry.list_recent(limit=limit),
        "running": registry.running_count(),
    }


@router.post("/tasks/{task_id}/cancel")
async def cancel_testcase_task(task_id: str):
    """Cooperatively cancel a running analysis/generation task.

    The runner aborts at its next await; subscribers receive a ``cancelled``
    frame, and anything already persisted (scenarios, points, draft cases)
    is kept.
    """
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    entry = registry.get(task_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Task not found or expired")
    return {"cancelled": registry.cancel(task_id)}


_KIND_RUNNERS = {"analyze": None, "generate": None}  # bound lazily below


@router.post("/tasks/{task_id}/retry")
async def retry_testcase_task(task_id: str):
    """Re-run a failed/cancelled/finished task with its original request."""
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    entry = registry.get(task_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Task not found or expired")
    if entry.status in ("running", "queued"):
        raise HTTPException(status_code=409, detail="Task is still running")
    request = entry.meta.get("request")
    if not isinstance(request, dict) or not request:
        raise HTTPException(status_code=422, detail="Original request not recorded")
    runner_fn = _KIND_RUNNERS.get(entry.kind)
    if runner_fn is None:
        raise HTTPException(status_code=422, detail=f"Unknown task kind: {entry.kind}")

    task_manager = TaskIDManager.get_instance()
    new_task_id = task_manager.generate_task_id(
        f"testcase_{entry.kind}",
        f"{entry.kind}_retry_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}",
    )
    new_entry = await registry.start(
        new_task_id,
        kind=entry.kind,
        objective=entry.objective,
        meta=entry.meta,
        runner=lambda e: runner_fn(e, data=request, task_id=e.id),
    )
    return {"task_id": new_entry.id, "status": new_entry.status}


# ---------------------------------------------------------------------------
# WS helpers
# ---------------------------------------------------------------------------

# StreamEvent types forwarded to the page as-is (plus derived ``case`` /
# ``scenario_map`` / ``test_point`` events). Everything else stays server-side.
_FORWARDED_EVENTS = {
    "stage_start",
    "stage_end",
    "thinking",
    "content",
    "progress",
    "tool_call",
    "tool_result",
    "sources",
    "error",
}


async def _resolve_generation_sources(
    raw_sources: Any, language_hint: str
) -> tuple[list[Any], str, list[str]]:
    """Parse + expand + resolve the WS ``sources`` payload into the prompt
    briefing and the mounted KB list (shared by both WS handlers)."""
    from deeptutor.agents.testcase.resource_resolver import expand_resource_specs
    from deeptutor.agents.testcase.sources import parse_source_specs, resolve_sources

    specs = parse_source_specs(raw_sources)
    resource_blocks = await expand_resource_specs(specs, language=language_hint)
    source_briefing, kb_names = resolve_sources(specs, language=language_hint)
    # Drop KB names that no longer exist (renamed/deleted after the selection
    # was saved): mounting them would put a phantom name in the tool schema
    # and the prompt, and the model's call against it ends in a 404.
    if kb_names:
        try:
            from deeptutor.multi_user.knowledge_access import list_visible_knowledge_bases

            visible = {str(item.get("name") or "") for item in list_visible_knowledge_bases()}
            missing = [name for name in kb_names if name not in visible]
            if missing:
                logger.warning("Dropping nonexistent KB sources: %s", missing)
                kb_names = [name for name in kb_names if name in visible]
                note = (
                    f"注意:知识库 {', '.join(missing)} 不存在或已删除,本轮已忽略。"
                    if language_hint == "zh"
                    else f"Note: knowledge base(s) {', '.join(missing)} no longer exist and were ignored."
                )
                source_briefing = f"{source_briefing}\n\n{note}" if source_briefing else note
        except Exception:
            logger.debug("KB existence check failed; keeping names as-is", exc_info=True)
    if resource_blocks:
        source_briefing = (
            f"{source_briefing}\n\n" if source_briefing else ""
        ) + "\n\n".join(resource_blocks)
    return specs, source_briefing, kb_names


def _persist_analysis_result(
    *,
    store: Any,
    analysis_batch_id: str,
    objective: str,
    specs: list[Any],
    config: dict[str, Any],
    source_briefing: str,
    result: dict[str, Any],
    review_status: str,
) -> list[dict[str, Any]]:
    """Persist snapshot + analysis batch + scenarios + points from a
    ``run_analysis`` result; returns the persisted point rows (with ids)."""
    snapshot_id = (
        store.get_or_create_snapshot(source_briefing) if source_briefing.strip() else None
    )
    store.create_analysis_batch(
        analysis_batch_id,
        objective=objective,
        source_kinds=[spec.kind.value for spec in specs],
        config=config,
        source_snapshot_id=snapshot_id,
    )
    scenarios = result.get("scenarios") or []
    key_to_scenario_id = store.insert_scenarios(analysis_batch_id, scenarios)
    store.insert_points(
        analysis_batch_id,
        result.get("points") or [],
        scenario_key_to_id=key_to_scenario_id,
        review_status=review_status,
    )
    store.finish_analysis_batch(
        analysis_batch_id,
        status="points_ready",
        scenario_map=scenarios,
        exploration_trace=str(result.get("exploration_trace") or ""),
        finish_text=str(result.get("finish_text") or ""),
    )
    points, _ = store.list_points(batch_id=analysis_batch_id, limit=1000)
    return points


def _find_reusable_exploration(store: Any, snapshot_id: int | None) -> dict[str, str] | None:
    """Latest exploration trace anchored on the same source snapshot — lets
    a re-analysis skip the expensive explore phase (same material, new run)."""
    if snapshot_id is None:
        return None
    try:
        with store._lock:  # same-store query; keeps the SQL in one place
            row = store._conn.execute(
                "SELECT exploration_trace, finish_text FROM testcase_analysis_batches "
                "WHERE source_snapshot_id = ? AND exploration_trace != '' "
                "ORDER BY created_at DESC LIMIT 1",
                (snapshot_id,),
            ).fetchone()
    except Exception:
        return None
    if row and row["exploration_trace"]:
        return {
            "trace": row["exploration_trace"],
            "finish_text": row["finish_text"] or "",
        }
    return None


def _propagate_stale_points(store: Any, *, new_briefing: str, exclude_batch_id: str) -> int:
    """Requirement-change propagation: re-verify the *verified* quotes of
    recent earlier batches against the new source material. Points whose
    quotes no longer match are marked ``stale`` (and their cases via the
    link table). Returns the number of points flagged."""
    if not new_briefing.strip():
        return 0
    from deeptutor.services.testcase.point_validator import verify_quote

    flagged = 0
    try:
        recent = store.list_analysis_batches(limit=5)
    except Exception:
        return 0
    for batch in recent:
        if batch["id"] == exclude_batch_id:
            continue
        points, _ = store.list_points(
            batch_id=batch["id"], review_status="", limit=1000
        )
        stale_ids: list[int] = []
        for point in points:
            if point["quote_status"] not in ("verified", "partial", "manual"):
                continue
            quotes = [q for q in point["source_quotes"] if q.get("quote")]
            if not quotes:
                continue
            if any(
                verify_quote(str(q["quote"]), new_briefing)["verified"] for q in quotes
            ):
                continue
            stale_ids.append(int(point["id"]))
        if stale_ids:
            flagged += store.mark_points_stale(stale_ids)
    return flagged


async def _forward_bus_events(websocket: WebSocket, bus: Any) -> None:
    """Forward StreamBus events to the socket, deriving card-ready frames
    for emitted scenarios / test points / cases."""
    from deeptutor.agents.testcase.pipeline import (
        CALL_KIND_SCENARIO_MAP,
        CALL_KIND_TEST_CASE,
        CALL_KIND_TEST_POINT,
    )

    try:
        async for event in bus.subscribe():
            event_type = event.type.value
            metadata = event.metadata or {}
            if event_type == "content":
                call_kind = metadata.get("call_kind")
                if call_kind == CALL_KIND_TEST_CASE:
                    await websocket.send_json(
                        {
                            "type": "case",
                            "case": metadata.get("test_case") or {},
                            "index": metadata.get("case_index", 0),
                            "total": metadata.get("total_cases", 0),
                        }
                    )
                    continue
                if call_kind == CALL_KIND_SCENARIO_MAP:
                    await websocket.send_json(
                        {
                            "type": "scenario_map",
                            "scenarios": metadata.get("scenarios") or [],
                        }
                    )
                    continue
                if call_kind == CALL_KIND_TEST_POINT:
                    await websocket.send_json(
                        {
                            "type": "test_point",
                            "point": metadata.get("test_point") or {},
                            "index": metadata.get("point_index", 0),
                            "total": metadata.get("total_points", 0),
                        }
                    )
                    continue
            # 引用列表走专用分支:通用 metadata 白名单会丢弃 sources
            if event_type == "sources":
                await websocket.send_json(
                    {
                        "type": "sources",
                        "stage": event.stage,
                        "sources": metadata.get("sources") or [],
                    }
                )
                continue
            # Expert-review progress rides a PROGRESS event's metadata (the
            # StreamEvent type enum is closed); forward it as its own frame —
            # the generic path below would whitelist the payload away.
            if event_type == "progress" and isinstance(
                metadata.get("expert_review"), dict
            ):
                await websocket.send_json(
                    {"type": "expert_review_progress", **metadata["expert_review"]}
                )
                continue
            if event_type in _FORWARDED_EVENTS:
                await websocket.send_json(
                    {
                        "type": event_type,
                        "stage": event.stage,
                        "content": event.content,
                        "metadata": {
                            k: v
                            for k, v in metadata.items()
                            if k in ("label", "tool", "trace_kind", "call_state")
                        },
                    }
                )
    except (RuntimeError, WebSocketDisconnect):
        pass
    except Exception:
        logger.debug("testcase event forwarder stopped", exc_info=True)


async def _ws_lifecycle(websocket: WebSocket, handler: Any) -> None:
    """Shared auth / accept / error / user-reset scaffolding for the two WS
    handlers; ``handler(websocket)`` runs the actual protocol."""
    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(websocket)
    if user_token is ws_auth_failed:
        return
    await websocket.accept()
    try:
        await handler(websocket)
    except WebSocketDisconnect:
        logger.debug("Client disconnected")
    except Exception as exc:
        logger.error("WebSocket error: %s", format_exception_message(exc))
    finally:
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# WS: task registry plumbing (start / attach / subscribe)
# ---------------------------------------------------------------------------


async def _subscribe_to_task(ws: WebSocket, entry: Any) -> None:
    """Attach this socket to a registry-owned task.

    Replays the bus history, forwards live events, then emits the terminal
    frame from the stored summary. If the client drops mid-run the forwarder
    just ends — the task keeps running in the registry and the page can
    re-attach later.
    """
    try:
        await ws.send_json(
            {"type": "task_id", "task_id": entry.id, "kind": entry.kind}
        )
        await ws.send_json({"type": "status", "content": "started"})
    except (RuntimeError, WebSocketDisconnect):
        return

    forwarder = asyncio.create_task(_forward_bus_events(ws, entry.bus))
    try:
        # Ends when the bus closes (task finished) or the client disconnects
        # (forwarder exits on send failure). No timeout: tasks may run long.
        await forwarder
    except asyncio.CancelledError:
        forwarder.cancel()
        raise

    try:
        if entry.status == "completed":
            final_type = entry.summary.get("final_type")
            payload = entry.summary.get("payload") or {}
            if final_type:
                await ws.send_json({"type": final_type, **payload})
            await ws.send_json({"type": "complete"})
        elif entry.status == "cancelled":
            await ws.send_json({"type": "cancelled", "task_id": entry.id})
        elif entry.status == "failed":
            await ws.send_json(
                {"type": "error", "content": entry.error or "task failed"}
            )
    except (RuntimeError, WebSocketDisconnect):
        pass


async def _start_or_attach(
    ws: WebSocket,
    data: dict[str, Any],
    *,
    kind: str,
    objective: str,
    meta: dict[str, Any],
    runner: Any,
    task_prefix: str,
    task_label: str,
) -> None:
    """Shared WS prologue: ``{"attach": task_id}`` re-subscribes to an
    existing task; anything else starts a new registry-owned one."""
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    attach_id = str(data.get("attach") or "").strip()
    if attach_id:
        entry = registry.get(attach_id)
        if entry is None:
            try:
                await ws.send_json(
                    {"type": "error", "content": "task not found or already expired"}
                )
            except (RuntimeError, WebSocketDisconnect):
                pass
            return
        await _subscribe_to_task(ws, entry)
        return

    task_manager = TaskIDManager.get_instance()
    task_id = task_manager.generate_task_id(
        task_prefix, f"{task_label}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    )
    meta = dict(meta)
    meta["request"] = {k: v for k, v in data.items() if k != "attach"}
    entry = await registry.start(
        task_id,
        kind=kind,
        objective=objective,
        meta=meta,
        runner=runner,
    )
    await _subscribe_to_task(ws, entry)


# ---------------------------------------------------------------------------
# WS: analysis (requirement → scenario tree → test points)
# ---------------------------------------------------------------------------


async def _run_analysis_task(entry: Any, *, data: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Registry runner for ``/ws/testcase/analyze`` (no socket access)."""
    from deeptutor.agents.testcase.pipeline import TestCasePipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.services.settings.interface_settings import get_response_language

    task_manager = TaskIDManager.get_instance()
    objective = str(data.get("objective") or "").strip()
    case_types = data.get("case_types") or []
    priority = str(data.get("priority") or "").strip()
    num_points = max(1, min(int(data.get("count", 20) or 20), 100))
    reuse_cached = bool(data.get("reuse_cached", True))

    language_hint = data.get("language") or "en"
    specs, source_briefing, kb_names = await _resolve_generation_sources(
        data.get("sources") or [], language_hint
    )
    language = data.get("language") or get_response_language(default="en")
    if not objective:
        objective = (
            "根据提供的素材提取测试点"
            if language == "zh"
            else "Extract test points from the provided material"
        )
    entry.objective = objective
    logger.info("[%s] Test-point analysis started: %s", task_id, objective[:120])

    store = get_testcase_store()
    context = UnifiedContext(
        session_id=task_id,
        user_message=objective,
        language=language,
        knowledge_bases=list(kb_names),
        metadata={"turn_id": task_id},
    )
    pipeline = TestCasePipeline(
        language=language,
        kb_names=kb_names,
        enabled_tools=list(data.get("enabled_tools") or []),
    )

    # Cheap re-analysis: same source snapshot → reuse the explore trace.
    reuse = None
    if reuse_cached and source_briefing.strip():
        snapshot_id = store.get_or_create_snapshot(source_briefing)
        reuse = _find_reusable_exploration(store, snapshot_id)

    try:
        with capture_process_logs(lambda e: None, task_id=task_id):
            with bind_log_context(task_id=task_id, capability="test_design", sink="ui"):
                result = await pipeline.run_analysis(
                    context=context,
                    objective=objective,
                    source_briefing=source_briefing,
                    num_points=num_points,
                    case_types=case_types,
                    priority_hint=priority,
                    reuse_exploration=reuse,
                    stream=entry.bus,
                )

        points = _persist_analysis_result(
            store=store,
            analysis_batch_id=task_id,
            objective=objective,
            specs=specs,
            config={"count": num_points, "case_types": case_types, "priority": priority},
            source_briefing=source_briefing,
            result=result,
            review_status="pending",
        )
        coverage = store.coverage_matrix(task_id)
        summary = store.points_summary(task_id)
        # Requirement changed? Flag older batches' points whose verified
        # quotes no longer match the new material.
        stale_flagged = _propagate_stale_points(
            store, new_briefing=source_briefing, exclude_batch_id=task_id
        )
        task_manager.update_task_status(task_id, "completed")
        return {
            "final_type": "analysis_summary",
            "payload": {
                "analysis_batch_id": task_id,
                "overview": result.get("overview") or "",
                "scenario_count": len(result.get("scenarios") or []),
                "point_count": len(points),
                # The modeler's objective-vs-material verdict; "unrelated"
                # means zero points BY DESIGN — the frontend should surface
                # this as a guidance banner, not an empty review page.
                "relevance": result.get("relevance") or {"status": "relevant", "reason": ""},
                "needs_attention_count": summary["needs_attention_count"],
                "stale_flagged": stale_flagged,
                "coverage_gaps": coverage.get("gaps") or [],
            },
        }
    except asyncio.CancelledError:
        try:
            store.finish_analysis_batch(task_id, status="failed", error="cancelled by user")
        except Exception:
            pass
        task_manager.update_task_status(task_id, "cancelled")
        raise
    except Exception as exc:
        error_msg = format_exception_message(exc)
        logger.error("[%s] Test-point analysis error: %s", task_id, error_msg)
        try:
            store.finish_analysis_batch(task_id, status="failed", error=error_msg)
        except Exception:
            pass
        task_manager.update_task_status(task_id, "error", error=error_msg)
        raise


@ws_router.websocket("/analyze")
async def websocket_testcase_analyze(websocket: WebSocket):
    async def _handler(ws: WebSocket) -> None:
        data = await ws.receive_json()
        if not isinstance(data, dict):
            data = {}
        # Attach short-circuits validation — no objective needed to watch.
        if not str(data.get("attach") or "").strip():
            objective = str(data.get("objective") or "").strip()
            raw_sources = data.get("sources") or []
            if not objective and not any(
                isinstance(s, dict) and bool(s.get("payload"))
                for s in (raw_sources if isinstance(raw_sources, list) else [])
            ):
                try:
                    await ws.send_json(
                        {"type": "error", "content": "objective or sources is required"}
                    )
                except (RuntimeError, WebSocketDisconnect):
                    pass
                return

        await _start_or_attach(
            ws,
            data,
            kind="analyze",
            objective=str(data.get("objective") or "").strip(),
            meta={"count": data.get("count"), "case_types": data.get("case_types") or []},
            runner=lambda entry: _run_analysis_task(entry, data=data, task_id=entry.id),
            task_prefix="testcase_analysis",
            task_label="analysis",
        )

    await _ws_lifecycle(websocket, _handler)


# ---------------------------------------------------------------------------
# WS: generation (review mode from points / direct one-shot mode)
# ---------------------------------------------------------------------------


async def _run_generate_task(entry: Any, *, data: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Registry runner for ``/ws/testcase/generate`` (no socket access)."""
    from deeptutor.agents.testcase.models import POINT_GENERATABLE_STATUSES
    from deeptutor.agents.testcase.pipeline import TestCasePipeline, _auto_replicas
    from deeptutor.core.context import UnifiedContext
    from deeptutor.services.settings.interface_settings import get_response_language

    task_manager = TaskIDManager.get_instance()
    objective = str(data.get("objective") or "").strip()
    raw_sources = data.get("sources") or []
    count = max(1, min(int(data.get("count", 10) or 10), 50))
    case_types = data.get("case_types") or []
    per_type_counts = data.get("per_type_counts") or {}
    priority = str(data.get("priority") or "").strip()
    analysis_batch_id = str(data.get("analysis_batch_id") or "").strip()
    raw_point_ids = data.get("point_ids") or []
    point_ids = [int(p) for p in raw_point_ids if isinstance(p, (int, float))]
    # cases_per_point: 0 = let the pipeline auto-size per design method.
    raw_cpp = data.get("cases_per_point", 1)
    cases_per_point = max(0, min(int(raw_cpp if raw_cpp is not None else 1), 5))

    review_mode = bool(point_ids)
    language = data.get("language") or get_response_language(default="en")
    store = get_testcase_store()

    try:
        # ------------------------------------------------ review mode
        if review_mode:
            points = [
                p
                for p in store.get_points(point_ids)
                if p["review_status"] in POINT_GENERATABLE_STATUSES
            ]
            if not points:
                raise RuntimeError("no approved test points to generate from")
            analysis_batch = (
                store.get_analysis_batch(analysis_batch_id) if analysis_batch_id else None
            )
            if analysis_batch is None and points:
                analysis_batch = store.get_analysis_batch(str(points[0]["batch_id"]))
            if not objective:
                objective = str((analysis_batch or {}).get("objective") or "") or (
                    "根据评审通过的测试点生成用例"
                    if language == "zh"
                    else "Generate cases from the approved test points"
                )
            entry.objective = objective

            context = UnifiedContext(
                session_id=task_id,
                user_message=objective,
                language=language,
                metadata={"turn_id": task_id},
            )
            store.create_batch(
                task_id,
                objective=objective,
                source_kinds=["test_points"],
                config={"cases_per_point": cases_per_point},
                requested=(
                    len(points) * cases_per_point
                    if cases_per_point > 0
                    # Auto mode: the blueprint planner decides per-point
                    # counts at runtime; the heuristic sum is the expected-
                    # total estimate shown in task progress.
                    else sum(_auto_replicas(p) for p in points)
                ),
                analysis_batch_id=str((analysis_batch or {}).get("id") or ""),
                point_ids=[int(p["id"]) for p in points],
                mode="review",
            )

            pipeline = TestCasePipeline(
                language=language,
                kb_names=[],
                enabled_tools=list(data.get("enabled_tools") or []),
            )
            with capture_process_logs(lambda e: None, task_id=task_id):
                with bind_log_context(task_id=task_id, capability="test_design", sink="ui"):
                    result = await pipeline.run_generate(
                        context=context,
                        objective=objective,
                        points=points,
                        cases_per_point=cases_per_point,
                        exploration_trace=str(
                            (analysis_batch or {}).get("exploration_trace") or ""
                        ),
                        analysis=str((analysis_batch or {}).get("objective") or ""),
                        stream=entry.bus,
                    )
            try:
                store.finish_analysis_batch(
                    str((analysis_batch or {}).get("id") or ""),
                    status="consumed",
                    scenario_map=(analysis_batch or {}).get("scenario_map") or [],
                    exploration_trace=str((analysis_batch or {}).get("exploration_trace") or ""),
                )
            except Exception:
                pass

        # ------------------------------------------------- direct mode
        else:
            language_hint = data.get("language") or "en"
            specs, source_briefing, kb_names = await _resolve_generation_sources(
                raw_sources, language_hint
            )
            if not objective:
                objective = (
                    "根据提供的素材生成测试用例"
                    if language == "zh"
                    else "Generate test cases from the provided material"
                )
            entry.objective = objective
            logger.info("[%s] Test case generation started: %s", task_id, objective[:120])

            context = UnifiedContext(
                session_id=task_id,
                user_message=objective,
                language=language,
                knowledge_bases=list(kb_names),
                metadata={"turn_id": task_id},
            )
            pipeline = TestCasePipeline(
                language=language,
                kb_names=kb_names,
                enabled_tools=list(data.get("enabled_tools") or []),
            )

            with capture_process_logs(lambda e: None, task_id=task_id):
                with bind_log_context(task_id=task_id, capability="test_design", sink="ui"):
                    analysis_task_id = f"{task_id}_analysis"
                    analysis_result = await pipeline.run_analysis(
                        context=context,
                        objective=objective,
                        source_briefing=source_briefing,
                        num_points=count,
                        case_types=case_types,
                        priority_hint=priority,
                        next_step="generate",
                        stream=entry.bus,
                    )
                    # Auto-approved points persist exactly like the review
                    # path, so direct-mode cases keep full traceability.
                    points = _persist_analysis_result(
                        store=store,
                        analysis_batch_id=analysis_task_id,
                        objective=objective,
                        specs=specs,
                        config={"count": count, "auto_approve": True},
                        source_briefing=source_briefing,
                        result=analysis_result,
                        review_status="auto_approved",
                    )
                    if not points:
                        relevance = analysis_result.get("relevance") or {}
                        if relevance.get("status") == "unrelated":
                            raise RuntimeError(
                                pipeline._t(
                                    "notices.objective_unrelated",
                                    default="The retrieved material is unrelated to the test objective; no test points were generated.",
                                )
                            )
                        raise RuntimeError(
                            "test-point extraction produced nothing to generate from"
                        )
                    store.create_batch(
                        task_id,
                        objective=objective,
                        source_kinds=[spec.kind.value for spec in specs],
                        config={
                            "count": count,
                            "case_types": case_types,
                            "per_type_counts": per_type_counts,
                            "priority": priority,
                        },
                        requested=len(points),
                        analysis_batch_id=analysis_task_id,
                        point_ids=[int(p["id"]) for p in points],
                        mode="direct",
                    )
                    result = await pipeline.run_generate(
                        context=context,
                        objective=objective,
                        points=points,
                        exploration_trace=str(
                            analysis_result.get("exploration_trace") or ""
                        ),
                        analysis=str(analysis_result.get("overview") or ""),
                        stream=entry.bus,
                    )

        # Persist the generated batch as draft cases
        summary = (result or {}).get("summary") or {}
        results = summary.get("results") or []
        try:
            store.insert_cases(results, batch_id=task_id, status="draft")
            store.finish_batch(
                task_id,
                completed=int(summary.get("completed") or 0),
                analysis=str(summary.get("analysis") or ""),
            )
        except Exception:
            logger.exception("[%s] failed to persist generated cases", task_id)

        task_manager.update_task_status(task_id, "completed")
        return {
            "final_type": "batch_summary",
            "payload": {
                "batch_id": task_id,
                "requested": summary.get("requested", count),
                "completed": summary.get("completed", 0),
                "failed": summary.get("failed", 0),
                "analysis": summary.get("analysis", ""),
            },
        }
    except asyncio.CancelledError:
        task_manager.update_task_status(task_id, "cancelled")
        raise
    except Exception as exc:
        error_msg = format_exception_message(exc)
        logger.error("[%s] Test case generation error: %s", task_id, error_msg)
        task_manager.update_task_status(task_id, "error", error=error_msg)
        raise


@ws_router.websocket("/generate")
async def websocket_testcase_generate(websocket: WebSocket):
    async def _handler(ws: WebSocket) -> None:
        data = await ws.receive_json()
        if not isinstance(data, dict):
            data = {}
        if not str(data.get("attach") or "").strip():
            objective = str(data.get("objective") or "").strip()
            raw_sources = data.get("sources") or []
            raw_point_ids = data.get("point_ids") or []
            review_mode = bool(raw_point_ids)
            if not review_mode and not objective and not any(
                isinstance(s, dict) and bool(s.get("payload"))
                for s in (raw_sources if isinstance(raw_sources, list) else [])
            ):
                try:
                    await ws.send_json(
                        {"type": "error", "content": "objective or sources is required"}
                    )
                except (RuntimeError, WebSocketDisconnect):
                    pass
                return

        await _start_or_attach(
            ws,
            data,
            kind="generate",
            objective=str(data.get("objective") or "").strip(),
            meta={
                "count": data.get("count"),
                "point_ids": data.get("point_ids") or [],
                "analysis_batch_id": data.get("analysis_batch_id") or "",
            },
            runner=lambda entry: _run_generate_task(entry, data=data, task_id=entry.id),
            task_prefix="testcase_gen",
            task_label="testcase",
        )

    await _ws_lifecycle(websocket, _handler)


_KIND_RUNNERS["analyze"] = _run_analysis_task
_KIND_RUNNERS["generate"] = _run_generate_task


__all__ = ["router", "ws_router"]
