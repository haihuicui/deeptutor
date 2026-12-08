"""LLM-Wiki API: space/document/page CRUD (REST) + digest build (WebSocket).

REST (``/api/wiki``):

* ``GET/POST /spaces`` — list / create wiki spaces
* ``GET/DELETE /spaces/{id}`` — detail (with documents + page metadata) / delete
* ``POST /spaces/{id}/documents`` — import a document (raw text or base64 file)
* ``DELETE /documents/{id}`` — remove a document
* ``GET /spaces/{id}/pages`` / ``GET/PATCH/DELETE /pages/{id}`` — page access + manual edits

WS (``/ws/wiki/build``): first frame ``{"space_id": "..."}`` → stage/progress
events → one ``page`` event per written wiki page → ``build_summary`` →
``complete``.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.logging import bind_log_context
from deeptutor.services.path_service import get_path_service  # noqa: F401  (per-user resolution side effect)
from deeptutor.services.wiki import get_wiki_store
from deeptutor.utils.error_utils import format_exception_message

logger = logging.getLogger(__name__)

router = APIRouter()
ws_router = APIRouter()

_MAX_DOCUMENT_CHARS = 200_000


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class SpaceCreateRequest(BaseModel):
    name: str
    description: str = ""
    language: str = "zh"


class DocumentCreateRequest(BaseModel):
    filename: str = ""
    mime_type: str = ""
    content_text: str = ""
    content_base64: str = ""


class PageUpdateRequest(BaseModel):
    title: str | None = None
    content_md: str | None = None


# ---------------------------------------------------------------------------
# REST: spaces
# ---------------------------------------------------------------------------


@router.get("/spaces")
async def list_spaces():
    return {"spaces": get_wiki_store().list_spaces()}


@router.post("/spaces", status_code=201)
async def create_space(payload: SpaceCreateRequest):
    try:
        return get_wiki_store().create_space(
            payload.name, payload.description, payload.language
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/spaces/{space_id}")
async def get_space(space_id: str):
    store = get_wiki_store()
    space = store.get_space(space_id)
    if space is None:
        raise HTTPException(status_code=404, detail="Wiki space not found")
    return {
        "space": space,
        "documents": store.list_documents(space_id),
        "pages": store.list_pages(space_id, include_content=False),
    }


@router.delete("/spaces/{space_id}")
async def delete_space(space_id: str):
    return {"deleted": get_wiki_store().delete_space(space_id)}


# ---------------------------------------------------------------------------
# REST: documents
# ---------------------------------------------------------------------------


@router.post("/spaces/{space_id}/documents", status_code=201)
async def add_document(space_id: str, payload: DocumentCreateRequest):
    store = get_wiki_store()
    if store.get_space(space_id) is None:
        raise HTTPException(status_code=404, detail="Wiki space not found")

    text = payload.content_text.strip()
    filename = payload.filename.strip()
    if not text and payload.content_base64:
        try:
            from deeptutor.utils.document_extractor import extract_text_from_bytes

            data = base64.b64decode(payload.content_base64)
            text = (extract_text_from_bytes(filename or "document", data) or "").strip()
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Failed to extract document text: {exc}"
            ) from exc
    if not text:
        raise HTTPException(status_code=400, detail="document text is required")
    if len(text) > _MAX_DOCUMENT_CHARS:
        text = text[:_MAX_DOCUMENT_CHARS]

    doc_id = store.add_document(
        space_id,
        filename=filename or "untitled",
        content_text=text,
        mime_type=payload.mime_type,
    )
    if doc_id is None:
        return {"id": None, "duplicate": True}
    return {"id": doc_id, "duplicate": False}


@router.delete("/documents/{document_id}")
async def delete_document(document_id: int):
    return {"deleted": get_wiki_store().delete_document(document_id)}


# ---------------------------------------------------------------------------
# REST: pages
# ---------------------------------------------------------------------------


@router.get("/spaces/{space_id}/pages")
async def list_pages(space_id: str):
    return {"pages": get_wiki_store().list_pages(space_id)}


@router.get("/pages/{page_id}")
async def get_page(page_id: int):
    page = get_wiki_store().get_page(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return page


@router.patch("/pages/{page_id}")
async def update_page(page_id: int, payload: PageUpdateRequest):
    """Manual page edit (bumps the version so downstream consumers can tell
    human-edited content apart from generated)."""
    store = get_wiki_store()
    page = store.get_page(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    store.upsert_page(
        page["space_id"],
        page_key=page["page_key"],
        title=payload.title if payload.title is not None else page["title"],
        page_kind=page["page_kind"],
        content_md=payload.content_md if payload.content_md is not None else page["content_md"],
        source_doc_ids=page["source_doc_ids"],
        sort=page["sort"],
        bump_version=True,
    )
    return {"page": store.get_page(page_id)}


@router.delete("/pages/{page_id}")
async def delete_page(page_id: int):
    return {"deleted": get_wiki_store().delete_page(page_id)}


# ---------------------------------------------------------------------------
# WS: digest build
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------


async def _run_wiki_build_task(entry, *, space_id: str, task_id: str) -> dict:
    """Registry runner for ``/ws/wiki/build`` (no socket access)."""
    from deeptutor.agents.wiki.pipeline import WikiDigestPipeline

    task_manager = TaskIDManager.get_instance()
    space = get_wiki_store().get_space(space_id)
    if space is None:
        raise ValueError(f"wiki space not found: {space_id}")
    entry.objective = space["name"]
    pipeline = WikiDigestPipeline(language=space.get("language") or "zh")
    try:
        with bind_log_context(task_id=task_id, capability="wiki", sink="ui"):
            summary = await pipeline.build(space_id=space_id, stream=entry.bus)
        task_manager.update_task_status(task_id, "completed")
        return {"final_type": "build_summary", "payload": summary}
    except asyncio.CancelledError:
        get_wiki_store().set_space_status(space_id, "failed", error="cancelled by user")
        task_manager.update_task_status(task_id, "cancelled")
        raise
    except Exception as exc:
        task_manager.update_task_status(task_id, "error", error=str(exc))
        raise


async def _subscribe_to_build(websocket: WebSocket, entry) -> None:
    """Attach this socket to a registry-owned build (replay + live + final)."""
    from deeptutor.agents.wiki.pipeline import CALL_KIND_WIKI_PAGE

    try:
        await websocket.send_json(
            {"type": "task_id", "task_id": entry.id, "kind": entry.kind}
        )
        await websocket.send_json({"type": "status", "content": "started"})
    except (RuntimeError, WebSocketDisconnect):
        return

    async def forward_events() -> None:
        try:
            async for event in entry.bus.subscribe():
                event_type = event.type.value
                metadata = event.metadata or {}
                if (
                    event_type == "content"
                    and metadata.get("call_kind") == CALL_KIND_WIKI_PAGE
                ):
                    await websocket.send_json(
                        {
                            "type": "page",
                            "page": metadata.get("wiki_page") or {},
                            "index": metadata.get("page_index", 0),
                            "total": metadata.get("total_pages", 0),
                        }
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
            logger.debug("wiki event forwarder stopped", exc_info=True)

    forwarder = asyncio.create_task(forward_events())
    try:
        await forwarder
    except asyncio.CancelledError:
        forwarder.cancel()
        raise

    try:
        if entry.status == "completed":
            payload = entry.summary.get("payload") or {}
            await websocket.send_json({"type": "build_summary", **payload})
            await websocket.send_json({"type": "complete"})
        elif entry.status == "cancelled":
            await websocket.send_json({"type": "cancelled", "task_id": entry.id})
        elif entry.status == "failed":
            await websocket.send_json(
                {"type": "error", "content": entry.error or "build failed"}
            )
    except (RuntimeError, WebSocketDisconnect):
        pass


@ws_router.websocket("/build")
async def websocket_wiki_build(websocket: WebSocket):
    from deeptutor.api.routers.testcase import _ws_lifecycle
    from deeptutor.services.testcase.tasks import get_testcase_task_registry

    async def _handler(ws: WebSocket) -> None:
        data = await ws.receive_json()
        if not isinstance(data, dict):
            data = {}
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
            await _subscribe_to_build(ws, entry)
            return

        space_id = str(data.get("space_id") or "").strip()
        if not space_id:
            try:
                await ws.send_json({"type": "error", "content": "space_id is required"})
            except (RuntimeError, WebSocketDisconnect):
                pass
            return

        task_manager = TaskIDManager.get_instance()
        task_id = task_manager.generate_task_id("wiki_build", f"wiki_{space_id}")
        entry = await registry.start(
            task_id,
            kind="wiki",
            objective=space_id,
            meta={"request": {"space_id": space_id}, "space_id": space_id},
            runner=lambda e: _run_wiki_build_task(e, space_id=space_id, task_id=e.id),
        )
        await _subscribe_to_build(ws, entry)

    await _ws_lifecycle(websocket, _handler)


# wiki builds are retryable from the task center too.
from deeptutor.api.routers.testcase import _KIND_RUNNERS  # noqa: E402


async def _wiki_runner_from_request(entry, *, data: dict, task_id: str) -> dict:
    return await _run_wiki_build_task(
        entry, space_id=str(data.get("space_id") or ""), task_id=task_id
    )


_KIND_RUNNERS["wiki"] = _wiki_runner_from_request


__all__ = ["router", "ws_router"]
