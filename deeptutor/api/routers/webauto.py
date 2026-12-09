"""Web-automation API: exploration runs + script library (REST), explore and
generate pipelines (WebSocket).

Additive module of the intelligent-testing surface — sibling of
``deeptutor/api/routers/testcase.py``, reusing the shared StreamBus / agentic
runtime and the same task registry (kind = ``webauto_explore`` /
``webauto_generate`` / ``webauto_setup``).

Pipeline shape (see ``docs/design/web-automation-agent-design.md``):

* ``WS /ws/webauto/explore`` — target URL → structured exploration record
  (pages/elements/flows/screenshots), persisted as a run row.
* ``WS /ws/webauto/generate`` — three modes:
    * exploration mode: ``{exploration_run_id}`` generates scripts from a
      stored exploration record;
    * review mode: ``{point_ids, target_url}`` generates from reviewed
      playwright_web test points (traceability written server-side);
    * direct mode: neither — explores first, then generates in one stream.

Generated scripts are persisted with ``status="draft"``; headless validation
is user-triggered per script (``POST /scripts/{id}/validate``) and flips the
status to ``validated`` / ``failed``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import io
import logging
import re
import time
from typing import Any
import zipfile

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel

from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.logging import bind_log_context, capture_process_logs
from deeptutor.services.path_service import (
    get_path_service,  # noqa: F401  (per-user resolution side effect)
)
from deeptutor.services.webauto import get_webauto_store
from deeptutor.utils.error_utils import format_exception_message

logger = logging.getLogger(__name__)

router = APIRouter()
ws_router = APIRouter()


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class ScriptUpdateRequest(BaseModel):
    title: str | None = None
    module: str | None = None
    notes: str | None = None
    content: str | None = None
    status: str | None = None
    # Version bookkeeping for content edits: edit (default) | repair.
    version_source: str | None = None
    version_notes: str | None = None


class BulkIdsRequest(BaseModel):
    ids: list[int]


class SetupRequest(BaseModel):
    pass


class BrowserSettingsRequest(BaseModel):
    mode: str | None = None
    public_url: str | None = None
    listen: str | None = None
    tls_cert: str | None = None
    tls_key: str | None = None


class BrowserPairRequest(BaseModel):
    origin: str = ""


class BrowserRevokeRequest(BaseModel):
    device_id: str = ""
    all: bool = False


# ---------------------------------------------------------------------------
# REST: browser connection (BrowserSkill pairing, devices, daemon)
# ---------------------------------------------------------------------------


@router.get("/browser/connection")
async def browser_connection_status():
    """Full browser-connection status for the connection panel (daemon probe,
    paired devices, connection state, settings, extension store links)."""
    from deeptutor.services.webauto import browser_connection

    return await browser_connection.get_connection_status()


@router.get("/browser/settings")
async def browser_connection_get_settings():
    from deeptutor.services.webauto import browser_connection

    return browser_connection.get_browser_settings()


@router.put("/browser/settings")
async def browser_connection_update_settings(payload: BrowserSettingsRequest):
    from deeptutor.services.webauto import browser_connection

    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        return browser_connection.update_browser_settings(patch)
    except browser_connection.BrowserConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/browser/daemon/restart")
async def browser_connection_restart_daemon():
    """Apply the stored settings: restart the bsk daemon in the configured
    mode (local → managed restart; remote → detached ``--mode server``)."""
    from deeptutor.services.webauto import browser_connection

    try:
        daemon = await browser_connection.restart_daemon()
    except browser_connection.BrowserConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"daemon": daemon, "settings": browser_connection.get_browser_settings()}


@router.post("/browser/pair")
async def browser_connection_pair(payload: BrowserPairRequest | None = None):
    """Generate a one-use pairing link (5-minute TTL). 409 with bsk's own
    guidance when the daemon is not running in server mode."""
    from deeptutor.services.webauto import browser_connection

    try:
        return await browser_connection.create_pairing_link(
            origin=(payload.origin if payload else "") or ""
        )
    except browser_connection.BrowserConnectionError as exc:
        detail = str(exc) + (f" ({exc.hint})" if exc.hint else "")
        raise HTTPException(status_code=409, detail=detail) from exc


@router.post("/browser/revoke")
async def browser_connection_revoke(payload: BrowserRevokeRequest):
    from deeptutor.services.webauto import browser_connection

    try:
        return await browser_connection.revoke_devices(payload.device_id, revoke_all=payload.all)
    except browser_connection.BrowserConnectionError as exc:
        detail = str(exc) + (f" ({exc.hint})" if exc.hint else "")
        raise HTTPException(status_code=409, detail=detail) from exc


# ---------------------------------------------------------------------------
# REST: environment (browser backends + validation toolchain)
# ---------------------------------------------------------------------------


@router.get("/environment")
async def webauto_environment():
    """Probe what this host can do: bsk CLI (+ live browser connections),
    Playwright (exploration), and the validation toolchains (TS runner
    workspace, Chromium). The browser-connection probe is a short-timeout
    ``bsk browsers`` call: ``None`` means "unknown", never "zero"."""
    from deeptutor.services.webauto.backends import bsk_available, playwright_available
    from deeptutor.services.webauto.runner import ValidationRunner

    runner = ValidationRunner()
    status = runner.environment_status()
    installed = bsk_available()
    browsers_connected: int | None = None
    if installed:
        try:
            from deeptutor.services.webauto.backends.bsk import BskBackend

            browsers_connected = await BskBackend().connected_browsers()
        except Exception:
            browsers_connected = None
    active = "bsk" if installed else ("playwright" if playwright_available() else "")
    from deeptutor.services.webauto.sandbox import get_sandbox

    sandbox = get_sandbox(get_path_service().get_user_root() / "webauto" / "sandbox").status()
    # The execution engine runs scripts in the sandbox toolchain: surface its
    # readiness as the validation status the UI already understands.
    status = {
        **status,
        "typescript_ready": sandbox["typescript_ready"],
        "python_ready": sandbox["python_ready"],
        "chromium_installed": sandbox["chromium_installed"] or status.get("chromium_installed"),
    }
    return {
        "bsk": {"installed": installed, "browsers_connected": browsers_connected},
        "playwright_explore": playwright_available(),
        "active_backend": active,
        "validation": status,
        "sandbox": sandbox,
    }


@router.post("/environment/setup", status_code=202)
async def webauto_environment_setup(payload: SetupRequest | None = None):
    """Initialize the validation toolchains as a background task.

    Long-running (npm install + Chromium download); the page polls
    ``GET /tasks`` for progress and re-reads ``GET /environment`` afterwards.
    """
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    task_manager = TaskIDManager.get_instance()
    task_id = task_manager.generate_task_id(
        "webauto_setup", f"webauto_setup_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    )
    registry = get_testcase_task_registry()

    webauto_root = get_path_service().get_user_root() / "webauto"

    async def _runner(entry: Any) -> dict[str, Any]:

        async def progress(line: str) -> None:
            await entry.bus.progress(line, source="webauto", stage="setup")

        from deeptutor.services.webauto.sandbox import get_sandbox

        # Execution sandbox (low-privilege user toolchain) — what runs scripts.
        sandbox = get_sandbox(webauto_root / "sandbox")
        results = await sandbox.setup(progress=progress)
        results["environment"] = sandbox.status()
        return {
            "final_type": "setup_done",
            "payload": {
                "ok": bool(results.get("ok")),
                "environment": results.get("environment") or {},
            },
        }

    entry = await registry.start(
        task_id,
        kind="webauto_setup",
        objective="Initialize web-automation validation environment",
        meta={"request": {}},
        runner=_runner,
    )
    return {"task_id": entry.id, "status": entry.status}


# ---------------------------------------------------------------------------
# REST: exploration runs
# ---------------------------------------------------------------------------


@router.get("/runs")
async def list_runs(limit: int = Query(default=20, ge=1, le=100)):
    store = get_webauto_store()
    return {"runs": store.list_runs(limit=limit)}


@router.get("/runs/{run_id}")
async def get_run(run_id: str):
    run = get_webauto_store().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Exploration run not found")
    return run


@router.delete("/runs/{run_id}")
async def delete_run(run_id: str):
    deleted = get_webauto_store().delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Exploration run not found")
    return {"deleted": True}


_SHOT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@router.get("/runs/{run_id}/shots/{filename}")
async def get_run_shot(run_id: str, filename: str):
    """Serve one exploration screenshot (path traversal guarded)."""
    if not _SHOT_NAME_RE.match(filename) or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    safe_run = re.sub(r"[^A-Za-z0-9_-]", "_", run_id)
    path = get_path_service().get_user_root() / "webauto" / "shots" / safe_run / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(path)


# ---------------------------------------------------------------------------
# REST: script library
# ---------------------------------------------------------------------------


@router.get("/scripts")
async def list_scripts(
    status: str = Query(default=""),
    language: str = Query(default=""),
    run_id: str = Query(default=""),
    q: str = Query(default=""),
    app_id: int | None = Query(default=None, description="0 = scripts without an app"),
    env_id: int | None = Query(default=None),
    tag: str = Query(default=""),
    sort: str = Query(default="updated"),
    include_archived: bool = Query(default=True),
    with_stability: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    store = get_webauto_store()
    scripts, total = store.list_scripts(
        status=status,
        language=language,
        run_id=run_id,
        q=q,
        app_id=app_id,
        env_id=env_id,
        tag=tag,
        sort=sort,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    if with_stability and scripts:
        stability = store.script_stability([s["id"] for s in scripts])
        for script in scripts:
            script["stability"] = stability.get(script["id"])
    return {"scripts": scripts, "total": total}


@router.get("/scripts/{script_id}")
async def get_script(script_id: int):
    script = get_webauto_store().get_script(script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")
    return script


@router.patch("/scripts/{script_id}")
async def update_script(script_id: int, payload: ScriptUpdateRequest):
    """Edit a script. A content edit resets trust: status falls back to
    ``draft`` and the last validation verdict is dropped (enforced by the
    store, not the caller)."""
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    if fields.get("status") and fields["status"] not in ("draft", "archived"):
        raise HTTPException(status_code=422, detail="status must be draft|archived")
    source = fields.pop("version_source", None) or "edit"
    if source not in ("edit", "repair"):
        source = "edit"
    from deeptutor.multi_user.context import get_current_user

    store = get_webauto_store()
    if not store.update_script(
        script_id, fields, version_source=source, author=get_current_user().username
    ):
        raise HTTPException(status_code=404, detail="Script not found")
    return {"updated": True, "script": store.get_script(script_id)}


@router.post("/scripts/delete")
async def delete_scripts(payload: BulkIdsRequest):
    deleted = get_webauto_store().delete_scripts(payload.ids)
    return {"deleted": deleted}


@router.get("/scripts/{script_id}/runs")
async def list_script_runs(script_id: int, limit: int = Query(default=20, ge=1, le=100)):
    return {"runs": get_webauto_store().list_script_runs(script_id, limit=limit)}


@router.post("/scripts/{script_id}/repair")
async def repair_script(script_id: int, run_id: str = Query(default=""), item_id: int | None = Query(default=None)):
    """AI self-healing: propose a fixed script from the latest failed run.

    Returns the suggestion (``content``/``notes``/``issues``) WITHOUT saving —
    the user reviews the diff and applies explicitly, then re-validates by
    hand. Never touches scripts whose latest run passed (nothing to heal)."""
    from deeptutor.agents.webauto.pipeline import WebAutoPipeline
    from deeptutor.runtime.stream_bus import StreamBus
    from deeptutor.services.settings.interface_settings import get_response_language

    store = get_webauto_store()
    script = store.get_script(script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")
    latest: dict[str, Any] | None = None
    if run_id and item_id is not None:
        # Repair from a specific execution item (report page → "AI 修复").
        for item in store.list_exec_items(run_id):
            if item["id"] == item_id and item["script_id"] == script_id:
                latest = {"status": item["status"], "report": item["report"], "log_tail": item["log_tail"]}
    if latest is None:
        runs = store.list_script_runs(script_id, limit=1)
        if not runs:
            raise HTTPException(
                status_code=409, detail="No validation run yet — validate the script first."
            )
        latest = runs[0]
    if latest["status"] == "passed":
        raise HTTPException(status_code=409, detail="Latest run passed — nothing to repair.")

    exploration = None
    if script.get("run_id"):
        run = store.get_run(str(script["run_id"]))
        if run:
            exploration = run.get("exploration") or None

    language = get_response_language(default="en")
    pipeline = WebAutoPipeline(language=language)
    from deeptutor.runtime.agentic import build_openai_client

    bus = StreamBus()  # no subscribers — REST path; the bus exists only for the step API
    try:
        suggestion = await pipeline.repair_script(
            script=script,
            report=latest.get("report") or {},
            log_tail=str(latest.get("log_tail") or ""),
            exploration=exploration,
            stream=bus,
            client=build_openai_client(pipeline.client_config),
        )
    finally:
        await bus.close()
    if not suggestion.get("content"):
        raise HTTPException(status_code=502, detail="The model produced no usable repair.")
    return {"suggestion": suggestion, "script_id": script_id}


@router.post("/scripts/{script_id}/validate", status_code=202)
async def validate_script(
    script_id: int,
    env_id: int | None = Query(default=None),
    credential_id: int | None = Query(default=None),
):
    """Queue one script for execution (R1) and return the execution id
    immediately; poll ``GET /exec/runs/{run_id}`` for the verdict.

    Without ``env_id`` the script's own environment (if any) is used.
    409 when the execution toolchain is not set up."""
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.webauto.executor import get_execution_engine
    from deeptutor.services.webauto.sandbox import get_sandbox

    store = get_webauto_store()
    script = store.get_script(script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")
    if not str(script.get("content") or "").strip():
        raise HTTPException(status_code=422, detail="Script has no content to run")
    webauto_root = get_path_service().get_user_root() / "webauto"
    status = get_sandbox(webauto_root / "sandbox").status()
    ready = status["typescript_ready"] if script.get("language") == "typescript" else status["python_ready"]
    if not ready:
        raise HTTPException(
            status_code=409,
            detail="Execution environment is not initialised — Settings → Automation → Initialise.",
        )
    env_id = env_id if env_id is not None else script.get("env_id")
    run_id = get_execution_engine().submit(
        store,
        webauto_root,
        scripts=[script],
        env_id=env_id,
        credential_id=credential_id,
        kind="script",
        title=str(script.get("title") or ""),
        trigger="manual",
        triggered_by=get_current_user().username,
    )
    return {"run_id": run_id, "script": script}


_EXPORT_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")
_EXPORT_EXTENSIONS = {"typescript": ".spec.ts", "python": ".py"}


def _export_filename(script: dict[str, Any]) -> str:
    slug = (
        _EXPORT_NAME_RE.sub("-", str(script.get("title") or "script")).strip("-").lower()
        or "script"
    )
    ext = _EXPORT_EXTENSIONS.get(str(script.get("language") or "typescript"), ".txt")
    return f"{slug[:60]}{ext}"


@router.get("/scripts/{script_id}/export")
async def export_script(script_id: int):
    script = get_webauto_store().get_script(script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")
    filename = _export_filename(script)
    return PlainTextResponse(
        str(script.get("content") or ""),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/scripts/export")
async def export_scripts_zip(payload: BulkIdsRequest):
    store = get_webauto_store()
    buffer = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for script_id in payload.ids:
            script = store.get_script(int(script_id))
            if script is None:
                continue
            archive.writestr(_export_filename(script), str(script.get("content") or ""))
            count += 1
    if count == 0:
        raise HTTPException(status_code=404, detail="No scripts found for export")
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="webauto-scripts.zip"'},
    )


# ---------------------------------------------------------------------------
# REST: task center (shared registry)
# ---------------------------------------------------------------------------


@router.get("/tasks")
async def list_webauto_tasks(limit: int = Query(default=20, ge=1, le=100)):
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    kinds = {"webauto_explore", "webauto_generate", "webauto_setup"}
    tasks = [t for t in registry.list_recent(limit=100) if t.get("kind") in kinds]
    return {"tasks": tasks[:limit], "running": registry.running_count()}


@router.post("/tasks/{task_id}/cancel")
async def cancel_webauto_task(task_id: str):
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    registry = get_testcase_task_registry()
    entry = registry.get(task_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Task not found or expired")
    return {"cancelled": registry.cancel(task_id)}


_KIND_RUNNERS: dict[str, Any] = {}  # kind → runner(entry, data=..., task_id=...), bound below


@router.post("/tasks/{task_id}/retry")
async def retry_webauto_task(task_id: str):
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
        entry.kind, f"{entry.kind}_retry_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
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


async def _resolve_webauto_sources(
    raw_sources: Any, language_hint: str
) -> tuple[list[Any], str, list[str]]:
    """Parse + expand + resolve the WS ``sources`` payload — same contract as
    the testcase router, plus the ``web_exploration`` kind (an earlier
    exploration run rendered as briefing text)."""
    from deeptutor.agents.testcase.models import SourceKind
    from deeptutor.agents.testcase.resource_resolver import expand_resource_specs
    from deeptutor.agents.testcase.sources import parse_source_specs, resolve_sources
    from deeptutor.agents.webauto.sources import render_exploration_source

    specs = parse_source_specs(raw_sources)
    exploration_specs = [s for s in specs if s.kind == SourceKind.WEB_EXPLORATION]
    resource_blocks = await expand_resource_specs(specs, language=language_hint)
    source_briefing, kb_names = resolve_sources(specs, language=language_hint)
    for spec in exploration_specs:
        block = render_exploration_source(spec.payload, zh=language_hint == "zh")
        if block:
            resource_blocks.append(block)
    if kb_names:
        try:
            from deeptutor.multi_user.knowledge_access import list_visible_knowledge_bases

            visible = {str(item.get("name") or "") for item in list_visible_knowledge_bases()}
            missing = [name for name in kb_names if name not in visible]
            if missing:
                logger.warning("Dropping nonexistent KB sources: %s", missing)
                kb_names = [name for name in kb_names if name in visible]
        except Exception:
            logger.debug("KB existence check failed; keeping names as-is", exc_info=True)
    if resource_blocks:
        source_briefing = (f"{source_briefing}\n\n" if source_briefing else "") + "\n\n".join(
            resource_blocks
        )
    return specs, source_briefing, kb_names


async def _forward_bus_events(websocket: WebSocket, bus: Any) -> None:
    """Forward StreamBus events to the socket, deriving card-ready frames for
    the exploration record and emitted scripts."""
    from deeptutor.agents.webauto.pipeline import CALL_KIND_EXPLORATION, CALL_KIND_SCRIPT

    try:
        async for event in bus.subscribe():
            event_type = event.type.value
            metadata = event.metadata or {}
            if event_type == "content":
                call_kind = metadata.get("call_kind")
                if call_kind == CALL_KIND_EXPLORATION:
                    await websocket.send_json(
                        {
                            "type": "exploration",
                            "exploration": metadata.get("exploration") or {},
                            "summary": event.content or "",
                        }
                    )
                    continue
                if call_kind == CALL_KIND_SCRIPT:
                    await websocket.send_json(
                        {
                            "type": "script",
                            "script": metadata.get("web_script") or {},
                            "index": metadata.get("script_index", 0),
                            "total": metadata.get("total_scripts", 0),
                        }
                    )
                    continue
            if event_type == "sources":
                await websocket.send_json(
                    {
                        "type": "sources",
                        "stage": event.stage,
                        "sources": metadata.get("sources") or [],
                    }
                )
                continue
            if event_type in _FORWARDED_EVENTS:
                # Trace-lifecycle progress frames (sub-trace open/close) carry
                # the iteration's trace label ("推理"/"Reasoning") as content —
                # they are CallTracePanel plumbing, not user-facing notices.
                if event_type == "progress" and metadata.get("trace_kind") == "call_status":
                    continue
                await websocket.send_json(
                    {
                        "type": event_type,
                        "stage": event.stage,
                        "content": event.content,
                        "metadata": {
                            k: v
                            for k, v in metadata.items()
                            if k
                            in ("label", "tool", "trace_kind", "call_state", "args", "frame", "frame_run", "url", "ok")
                        },
                    }
                )
    except (RuntimeError, WebSocketDisconnect):
        pass
    except Exception:
        logger.debug("webauto event forwarder stopped", exc_info=True)


async def _ws_lifecycle(websocket: WebSocket, handler: Any) -> None:
    """Shared auth / accept / error / user-reset scaffolding for the WS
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


async def _subscribe_to_task(ws: WebSocket, entry: Any) -> None:
    """Attach this socket to a registry-owned task (history replay + live
    events + terminal frame). The task keeps running if the socket drops."""
    try:
        await ws.send_json({"type": "task_id", "task_id": entry.id, "kind": entry.kind})
        await ws.send_json({"type": "status", "content": "started"})
    except (RuntimeError, WebSocketDisconnect):
        return

    forwarder = asyncio.create_task(_forward_bus_events(ws, entry.bus))
    try:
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
            await ws.send_json({"type": "error", "content": entry.error or "task failed"})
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
        kind, f"{kind}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    )
    meta = dict(meta)
    meta["request"] = {k: v for k, v in data.items() if k != "attach"}
    entry = await registry.start(task_id, kind=kind, objective=objective, meta=meta, runner=runner)
    await _subscribe_to_task(ws, entry)


# ---------------------------------------------------------------------------
# WS: explore (target URL → exploration record)
# ---------------------------------------------------------------------------


def _validate_target_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if not url:
        raise RuntimeError("target_url is required")
    if not re.match(r"^https?://", url):
        raise RuntimeError("target_url must start with http:// or https://")
    return url


async def _resolve_environment(data: dict[str, Any], store: Any) -> dict[str, Any]:
    """Environment injection for explore / generate (E1–E3).

    With ``env_id`` the target becomes ``env.base_url + start_path`` and, when
    the environment has a login method and a test account, a fresh (or cached)
    storageState is produced in the sandbox so login-protected pages can be
    explored headlessly. Without ``env_id`` the legacy ``target_url`` is used.
    """
    import json as _json

    env_id = data.get("env_id")
    if not env_id:
        return {"env": None, "storage_state": None}
    env = store.get_env(int(env_id))
    if env is None:
        raise RuntimeError(f"environment not found: {env_id}")
    start = str(data.get("start_path") or "").strip()
    if start.startswith(("http://", "https://")):
        target_url = start
    else:
        target_url = env["base_url"] + ("/" + start.lstrip("/") if start else "/")
    storage_state = None
    credential_id = data.get("credential_id") or store.default_credential_id(env["id"])
    if credential_id and (env.get("login") or {}).get("mode", "none") != "none":
        from deeptutor.services.webauto.executor import LoginError, ensure_login_state

        cred = store.get_credential_secret(int(credential_id))
        if cred:
            try:
                state = await ensure_login_state(
                    store, get_path_service().get_user_root() / "webauto", env, cred
                )
            except LoginError as exc:
                raise RuntimeError(f"登录失败 / login failed: {exc}") from exc
            storage_state = _json.loads(state) if state else None
    return {
        "env": env,
        "target_url": target_url,
        "storage_state": storage_state,
        "credential_id": credential_id,
    }


# ---------------------------------------------------------------------------
# Generation-time self-test (delivery gate)
# ---------------------------------------------------------------------------

SELF_TEST_TIMEOUT_S = 420


async def _self_test_generated_scripts(
    *,
    entry: Any,
    store: Any,
    scripts: list[dict[str, Any]],
    env: dict[str, Any] | None,
    target_url: str,
    credential_id: int | None,
) -> dict[str, Any]:
    """Run every freshly generated script once, headless, before delivery.

    Only scripts whose self-test passes are returned as ``delivered``; the
    rest stay in the library flagged ``failed`` / ``skipped`` with a reason.
    This is the delivery gate — it never calls the AI repair path.
    """
    from deeptutor.services.webauto.executor import get_execution_engine
    from deeptutor.services.webauto.sandbox import get_sandbox

    delivered: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    if not scripts:
        return {"delivered": delivered, "rejected": rejected}

    webauto_root = get_path_service().get_user_root() / "webauto"
    sandbox_status = get_sandbox(webauto_root / "sandbox").status()
    engine = get_execution_engine()
    base_url = (env["base_url"] if env and env.get("base_url") else "") or target_url
    extra_env = {"BASE_URL": base_url} if base_url else {}

    def _reject(script: dict[str, Any], status: str, note: str) -> None:
        store.mark_self_test(script["id"], status=status, note=note)
        rejected.append(
            {
                "id": script.get("id"),
                "title": script.get("title"),
                "language": script.get("language"),
                "self_test_status": status,
                "self_test_note": note,
            }
        )

    from deeptutor.core.stream import StreamEvent, StreamEventType

    await entry.bus.emit(
        StreamEvent(type=StreamEventType.STAGE_START, source="webauto", stage="self_testing")
    )
    for index, script in enumerate(scripts, 1):
        title = str(script.get("title") or f"script {index}")
        await entry.bus.progress(
            f"[{index}/{len(scripts)}] Self-testing: {title}",
            source="webauto",
            stage="self_testing",
        )
        ready = (
            sandbox_status["typescript_ready"]
            if script.get("language") == "typescript"
            else sandbox_status["python_ready"]
        )
        if not ready:
            _reject(script, "skipped", "execution_environment_not_initialised")
            continue
        if not base_url:
            _reject(script, "skipped", "no_base_url")
            continue

        try:
            run_id = engine.submit(
                store,
                webauto_root,
                scripts=[script],
                env_id=env["id"] if env else None,
                credential_id=credential_id,
                kind="script",
                title=title,
                trigger="self_test",
                triggered_by="generator",
                extra_env=extra_env,
            )
        except Exception as exc:
            logger.exception("self-test submit failed for script %s", script.get("id"))
            _reject(script, "failed", f"submit_failed: {str(exc)[:200]}")
            continue

        deadline = time.time() + SELF_TEST_TIMEOUT_S
        next_beat = time.time() + 45
        final: dict[str, Any] = {}
        while time.time() < deadline:
            await asyncio.sleep(2)
            # Keep the UI socket alive: the client finalises after 5 minutes
            # without any frame, and one headless run can take that long.
            if time.time() >= next_beat:
                next_beat = time.time() + 45
                await entry.bus.progress(
                    f"[{index}/{len(scripts)}] Self-test still running: {title}",
                    source="webauto",
                    stage="self_testing",
                )
            run = store.get_exec_run(run_id) or {}
            if str(run.get("status") or "") in ("passed", "failed", "error", "cancelled"):
                final = run
                break
        if not final:
            engine.cancel(run_id)
            _reject(script, "failed", "self_test_timeout")
            continue

        items = final.get("items") or []
        item = items[0] if items else {}
        item_status = str(item.get("status") or "")
        if item_status == "passed":
            store.mark_self_test(script["id"], status="passed", note="")
            row = store.get_script(int(script["id"]))
            if row:
                delivered.append(row)
            await entry.bus.progress(
                f"[{index}/{len(scripts)}] Self-test passed: {title}",
                source="webauto",
                stage="self_testing",
            )
        else:
            note = str(item.get("error") or final.get("error") or item_status or "failed")
            _reject(script, "failed", note[:800])
            await entry.bus.progress(
                f"[{index}/{len(scripts)}] Self-test failed: {title}",
                source="webauto",
                stage="self_testing",
            )

    await entry.bus.emit(
        StreamEvent(type=StreamEventType.STAGE_END, source="webauto", stage="self_testing")
    )
    return {"delivered": delivered, "rejected": rejected}


async def _run_explore_task(entry: Any, *, data: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Registry runner for ``/ws/webauto/explore`` (no socket access)."""
    from deeptutor.agents.webauto.pipeline import WebAutoPipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.services.settings.interface_settings import get_response_language

    store = get_webauto_store()
    resolved = await _resolve_environment(data, store)
    env = resolved["env"]
    target_url = _validate_target_url(resolved.get("target_url") or data.get("target_url"))
    backend = str(data.get("backend") or "auto")
    if resolved["storage_state"] and backend == "auto":
        backend = "playwright"  # the injected login state lives in headless Chromium
    objective = str(data.get("objective") or "").strip()
    language = data.get("language") or get_response_language(default="en")
    language_hint = data.get("language") or "en"
    specs, source_briefing, kb_names = await _resolve_webauto_sources(
        data.get("sources") or [], language_hint
    )
    entry.objective = objective or f"Explore {target_url}"
    logger.info("[%s] Web exploration started: %s", task_id, target_url)

    store.create_run(
        task_id,
        target_url=target_url,
        backend=backend,
        objective=entry.objective,
        source_kinds=[spec.kind.value for spec in specs],
        config={
            "language": language,
            "app_id": env["app_id"] if env else None,
            "env_id": env["id"] if env else None,
            "credential_id": resolved.get("credential_id"),
            "logged_in": bool(resolved["storage_state"]),
        },
    )

    context = UnifiedContext(
        session_id=task_id,
        user_message=entry.objective,
        language=language,
        knowledge_bases=list(kb_names),
        metadata={"turn_id": task_id},
    )
    pipeline = WebAutoPipeline(
        language=language,
        kb_names=kb_names,
        enabled_tools=list(data.get("enabled_tools") or []),
        backend=backend,
        storage_state=resolved["storage_state"],
        base_url=env["base_url"] if env else "",
    )
    try:
        with capture_process_logs(lambda e: None, task_id=task_id):
            with bind_log_context(task_id=task_id, capability="webauto", sink="ui"):
                result = await pipeline.run_explore(
                    context=context,
                    target_url=target_url,
                    objective=objective,
                    source_briefing=source_briefing,
                    run_id=task_id,
                    stream=entry.bus,
                )
    except Exception as exc:
        store.finish_run(task_id, status="failed", error=str(exc))
        raise
    store.finish_run(
        task_id,
        status="explored",
        exploration=result.get("exploration") or {},
        summary_text=str(result.get("summary_text") or ""),
    )
    return {
        "final_type": "explored",
        "payload": {
            "run_id": task_id,
            "backend": result.get("backend"),
            "exploration": result.get("exploration") or {},
            "summary_text": result.get("summary_text") or "",
        },
    }


@ws_router.websocket("/explore")
async def websocket_webauto_explore(websocket: WebSocket):
    async def _handler(ws: WebSocket) -> None:
        try:
            data = await ws.receive_json()
        except Exception:
            await ws.send_json({"type": "error", "content": "invalid request payload"})
            return
        objective = str(data.get("objective") or "").strip() or str(data.get("target_url") or "")
        await _start_or_attach(
            ws,
            data if isinstance(data, dict) else {},
            kind="webauto_explore",
            objective=objective,
            meta={"feature": "webauto"},
            runner=lambda entry: _run_explore_task(entry, data=data, task_id=entry.id),
        )

    await _ws_lifecycle(websocket, _handler)


# ---------------------------------------------------------------------------
# WS: generate (exploration record / test points / direct → scripts)
# ---------------------------------------------------------------------------


async def _run_generate_task(entry: Any, *, data: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Registry runner for ``/ws/webauto/generate`` (no socket access)."""
    from deeptutor.agents.testcase.models import POINT_GENERATABLE_STATUSES
    from deeptutor.agents.webauto.pipeline import WebAutoPipeline
    from deeptutor.core.context import UnifiedContext
    from deeptutor.services.settings.interface_settings import get_response_language

    store = get_webauto_store()
    language = data.get("language") or get_response_language(default="en")
    language_hint = data.get("language") or "en"
    objective = str(data.get("objective") or "").strip()
    exploration_run_id = str(data.get("exploration_run_id") or "").strip()
    raw_point_ids = data.get("point_ids") or []
    point_ids = [int(p) for p in raw_point_ids if isinstance(p, (int, float))]
    script_language = str(data.get("script_language") or "typescript")
    num_scripts = max(1, min(int(data.get("num_scripts", 6) or 6), 10))
    backend = str(data.get("backend") or "auto")

    exploration: dict[str, Any] | None = None
    target_url = str(data.get("target_url") or "").strip()

    if exploration_run_id:
        run = store.get_run(exploration_run_id)
        if run is None:
            raise RuntimeError(f"exploration run not found: {exploration_run_id}")
        exploration = run.get("exploration") or {}
        target_url = target_url or str(run.get("target_url") or "")
        objective = objective or str(run.get("objective") or "")
        # Inherit the exploration's environment unless the caller overrides it.
        run_config = run.get("config") or {}
        if not data.get("env_id") and run_config.get("env_id"):
            data = {**data, "env_id": run_config["env_id"]}

    # Generation from an existing record never re-opens the browser, so no
    # login is needed there; direct mode explores first and needs it.
    if not exploration_run_id and not point_ids:
        resolved = await _resolve_environment(data, store)
    else:
        env_only = store.get_env(int(data["env_id"])) if data.get("env_id") else None
        resolved = {"env": env_only, "storage_state": None}
        if env_only and not target_url:
            target_url = env_only["base_url"]
    env = resolved["env"]
    if resolved.get("target_url"):
        target_url = resolved["target_url"]
    if resolved["storage_state"] and backend == "auto":
        backend = "playwright"

    # Review mode: load approved playwright-web test points (full
    # traceability chain rides along from the testcase store).
    points: list[dict[str, Any]] = []
    if point_ids:
        from deeptutor.services.testcase import get_testcase_store

        testcase_store = get_testcase_store()
        points = [
            p
            for p in testcase_store.get_points(point_ids)
            if p["review_status"] in POINT_GENERATABLE_STATUSES
        ]
        if not points:
            raise RuntimeError("no approved test points to generate from")

    specs, source_briefing, kb_names = await _resolve_webauto_sources(
        data.get("sources") or [], language_hint
    )

    direct_mode = not exploration_run_id and not point_ids
    target_url = _validate_target_url(target_url)

    entry.objective = objective or f"Generate Playwright scripts for {target_url}"
    logger.info("[%s] Web script generation started: %s", task_id, target_url)

    context = UnifiedContext(
        session_id=task_id,
        user_message=entry.objective,
        language=language,
        knowledge_bases=list(kb_names),
        metadata={"turn_id": task_id},
    )
    pipeline = WebAutoPipeline(
        language=language,
        kb_names=kb_names,
        enabled_tools=list(data.get("enabled_tools") or []),
        backend=backend,
        storage_state=resolved["storage_state"],
        base_url=env["base_url"] if env else "",
    )
    env_config = {
        "app_id": env["app_id"] if env else None,
        "env_id": env["id"] if env else None,
        "credential_id": resolved.get("credential_id"),
        "logged_in": bool(resolved["storage_state"]),
    }

    scripts: list[dict[str, Any]] = []
    with capture_process_logs(lambda e: None, task_id=task_id):
        with bind_log_context(task_id=task_id, capability="webauto", sink="ui"):
            if direct_mode:
                # Direct: explore first (persisted as its own run row), then generate.
                explore_run_id = f"{task_id}_explore"
                store.create_run(
                    explore_run_id,
                    target_url=target_url,
                    backend=backend,
                    objective=entry.objective,
                    source_kinds=[spec.kind.value for spec in specs],
                    config={"language": language, **env_config},
                )
                try:
                    result = await pipeline.run(
                        context=context,
                        target_url=target_url,
                        objective=objective,
                        source_briefing=source_briefing,
                        script_language=script_language,
                        num_scripts=num_scripts,
                        run_id=explore_run_id,
                        stream=entry.bus,
                    )
                except Exception as exc:
                    store.finish_run(explore_run_id, status="failed", error=str(exc))
                    raise
                store.finish_run(
                    explore_run_id,
                    status="explored",
                    exploration=result.get("exploration") or {},
                    summary_text=str(result.get("summary_text") or ""),
                )
                exploration_run_id = explore_run_id
            else:
                result = await pipeline.run_generate(
                    context=context,
                    target_url=target_url,
                    objective=objective,
                    exploration=exploration,
                    points=points,
                    source_briefing=source_briefing,
                    script_language=script_language,
                    num_scripts=num_scripts,
                    stream=entry.bus,
                )

    # Persist every generated script (draft; validation is user-triggered).
    for item in (result.get("summary") or {}).get("results") or []:
        row_id = store.insert_script(
            {
                "title": item.get("title"),
                "module": item.get("module"),
                "target_url": (env["base_url"] if env else "") or item.get("target_url") or target_url,
                "app_id": env["app_id"] if env else None,
                "env_id": env["id"] if env else None,
                "tags": list(data.get("tags") or []),
                "language": item.get("language"),
                "content": item.get("content"),
                "notes": item.get("notes"),
                "status": "draft",
                "run_id": exploration_run_id,
                "point_ids": item.get("point_ids") or [],
                "case_ids": item.get("case_ids") or [],
            }
        )
        row = store.get_script(row_id)
        if row:
            scripts.append(row)

    # Delivery gate: only scripts that pass one headless self-test are
    # delivered. Rejected ones stay in the library with a reason.
    self_test = await _self_test_generated_scripts(
        entry=entry,
        store=store,
        scripts=scripts,
        env=env,
        target_url=target_url,
        credential_id=resolved.get("credential_id"),
    )
    if exploration_run_id:
        store.mark_run_consumed(exploration_run_id)

    return {
        "final_type": "generated",
        "payload": {
            "scripts": self_test["delivered"],
            "count": len(self_test["delivered"]),
            "rejected": self_test["rejected"],
            "self_test": {
                "passed": len(self_test["delivered"]),
                "rejected": len(self_test["rejected"]),
            },
            "exploration_run_id": exploration_run_id,
        },
    }


@ws_router.websocket("/generate")
async def websocket_webauto_generate(websocket: WebSocket):
    async def _handler(ws: WebSocket) -> None:
        try:
            data = await ws.receive_json()
        except Exception:
            await ws.send_json({"type": "error", "content": "invalid request payload"})
            return
        objective = str(data.get("objective") or "").strip() or str(data.get("target_url") or "")
        await _start_or_attach(
            ws,
            data if isinstance(data, dict) else {},
            kind="webauto_generate",
            objective=objective,
            meta={"feature": "webauto"},
            runner=lambda entry: _run_generate_task(entry, data=data, task_id=entry.id),
        )

    await _ws_lifecycle(websocket, _handler)


_KIND_RUNNERS.update(
    {
        "webauto_explore": _run_explore_task,
        "webauto_generate": _run_generate_task,
    }
)
