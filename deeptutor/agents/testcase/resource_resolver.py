"""Expand resource-center picks into prompt-ready text blocks.

The ``notebook`` / ``question_bank`` / ``reading_material`` / ``book`` /
``chat_history`` / ``attachment`` source kinds are references into the
resource center (学习空间/资源中心) or user-provided uploads, not inline
text. Resolution needs store access (async for the question bank and chat
history), so it happens here — the WS router calls
:func:`expand_resource_specs` before handing the plain-text sources to
``sources.resolve_sources``.

Each kind accepts both its legacy plain-string payload and the structured
``dict`` payload the design workbench now sends (see ``sources.SourceSpec``
for the shapes). All caps are defensive: a huge notebook or a long book
outline must never blow up the explore prompt.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

from deeptutor.agents.testcase.models import SourceKind
from deeptutor.agents.testcase.sources import SourceSpec

logger = logging.getLogger(__name__)

_NOTEBOOK_MAX_RECORDS = 40
_RECORD_TEXT_MAX_CHARS = 1500
_QUESTION_BANK_MAX_ENTRIES = 100
_ENTRY_TEXT_MAX_CHARS = 800
_OUTLINE_MAX_CHARS = 6000
_READING_UNIT_MAX_CHARS = 6000
_CHAT_HISTORY_MAX_SESSIONS = 5
_CHAT_TRANSCRIPT_MAX_CHARS = 8000
_BLOCK_MAX_CHARS = 16_000


async def expand_resource_specs(
    specs: list[SourceSpec],
    *,
    language: str = "en",
) -> list[str]:
    """Render each resource spec as a markdown briefing block.

    Missing/unreadable resources are skipped with a log line rather than
    failing the run — a deleted notebook shouldn't take down generation.
    """
    zh = language == "zh"
    blocks: list[str] = []
    for spec in specs:
        try:
            if spec.kind == SourceKind.NOTEBOOK:
                block = _render_notebook_source(spec.payload, zh=zh)
            elif spec.kind == SourceKind.QUESTION_BANK:
                block = await _render_question_bank_source(spec.payload, zh=zh)
            elif spec.kind == SourceKind.READING_MATERIAL:
                block = _render_reading_material_source(spec.payload, zh=zh)
            elif spec.kind == SourceKind.BOOK:
                block = _render_book(spec.payload, zh=zh)
            elif spec.kind == SourceKind.CHAT_HISTORY:
                block = await _render_chat_history(spec.payload, zh=zh)
            elif spec.kind == SourceKind.ATTACHMENT:
                block = _render_attachment(spec.payload, zh=zh)
            else:
                continue
        except Exception as exc:
            logger.warning(
                "resource expansion failed (%s %s): %s", spec.kind, spec.payload, exc
            )
            continue
        if block:
            blocks.append(block[:_BLOCK_MAX_CHARS])
    return blocks


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


def _render_notebook_source(payload: Any, *, zh: bool) -> str:
    """Structured dict pins specific records; a bare id keeps the old render."""
    if isinstance(payload, dict):
        notebook_id = str(payload.get("notebook_id") or "").strip()
        record_ids = payload.get("record_ids")
        if isinstance(record_ids, list) and record_ids:
            return _render_notebook_records(notebook_id, record_ids, zh=zh)
        return _render_notebook(notebook_id, zh=zh) if notebook_id else ""
    return _render_notebook(str(payload or ""), zh=zh)


def _render_notebook_records(notebook_id: str, record_ids: list[Any], *, zh: bool) -> str:
    """Render only the referenced records of one notebook."""
    from deeptutor.services.notebook import notebook_manager

    records = notebook_manager.get_records_by_references(
        [{"notebook_id": notebook_id, "record_ids": record_ids}]
    )
    if not records:
        return ""
    heading = "笔记本" if zh else "Notebook"
    # 按笔记本分组渲染,标题沿用整本渲染的格式
    lines: list[str] = []
    current_name: str | None = None
    shown = 0
    for record in records:
        if shown >= _NOTEBOOK_MAX_RECORDS:
            lines.append(f"… ({len(records)} records total, first {_NOTEBOOK_MAX_RECORDS} shown)")
            break
        name = str(record.get("notebook_name") or notebook_id)
        if name != current_name:
            lines.append(f"## {heading}:{name}")
            current_name = name
        title = str(record.get("title") or "").strip()
        body = str(
            record.get("summary") or record.get("output") or record.get("user_query") or ""
        ).strip()
        if not body:
            continue
        entry = f"### {title}" if title else "### -"
        lines.append(f"{entry}\n{body[:_RECORD_TEXT_MAX_CHARS]}")
        shown += 1
    return "\n\n".join(lines)


def _render_notebook(notebook_id: str, *, zh: bool) -> str:
    from deeptutor.services.notebook import notebook_manager

    notebook = notebook_manager.get_notebook(notebook_id.strip())
    if not notebook:
        return ""
    heading = "笔记本" if zh else "Notebook"
    lines = [f"## {heading}:{notebook.get('name', '')}"]
    records = notebook.get("records") or []
    for record in records[:_NOTEBOOK_MAX_RECORDS]:
        title = str(record.get("title") or "").strip()
        body = str(
            record.get("summary") or record.get("output") or record.get("user_query") or ""
        ).strip()
        if not body:
            continue
        entry = f"### {title}" if title else "### -"
        lines.append(f"{entry}\n{body[:_RECORD_TEXT_MAX_CHARS]}")
    if len(records) > _NOTEBOOK_MAX_RECORDS:
        lines.append(f"… ({len(records)} records total, first {_NOTEBOOK_MAX_RECORDS} shown)")
    return "\n\n".join(lines)


# ---------------------------------------------------------------------------
# Question bank (题库)
# ---------------------------------------------------------------------------


async def _render_question_bank_source(payload: Any, *, zh: bool) -> str:
    """Structured dict pins specific entries; anything else keeps the old render."""
    if isinstance(payload, dict):
        entry_ids = payload.get("entry_ids")
        if isinstance(entry_ids, list) and entry_ids:
            return await _render_question_bank_entries(entry_ids, zh=zh)
    return await _render_question_bank(zh=zh)


async def _render_question_bank_entries(entry_ids: list[Any], *, zh: bool) -> str:
    """Render the pinned question-bank entries in full (选项/答案/解析)."""
    from deeptutor.services.session import get_sqlite_session_store

    try:
        from deeptutor.services.session._turn_runtime_shared import (
            _build_question_bank_context,
        )
    except ImportError:
        # 内部函数不可用时回退到全量渲染,保持 fail-closed
        return await _render_question_bank(zh=zh)

    store = get_sqlite_session_store()
    text = await _build_question_bank_context(store, entry_ids)
    if not text:
        return ""
    heading = "题库精选条目" if zh else "Selected question bank entries"
    return f"## {heading}\n\n{text}"


async def _render_question_bank(zh: bool) -> str:
    from deeptutor.services.session import get_sqlite_session_store

    store = get_sqlite_session_store()
    listing: dict[str, Any] = await store.list_notebook_entries(limit=_QUESTION_BANK_MAX_ENTRIES)
    items = listing.get("items") or []
    if not items:
        return ""
    heading = "题库问答记录(领域素材)" if zh else "Question bank entries (domain material)"
    lines = [f"## {heading}"]
    for item in items:
        question = str(item.get("question") or "").strip()
        answer = str(item.get("correct_answer") or "").strip()
        if not question:
            continue
        line = f"- Q: {question[:_ENTRY_TEXT_MAX_CHARS]}"
        if answer:
            line += f"\n  A: {answer[:_ENTRY_TEXT_MAX_CHARS]}"
        lines.append(line)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reading materials (阅读材料)
# ---------------------------------------------------------------------------


def _render_reading_material_source(payload: Any, *, zh: bool) -> str:
    """Structured dict with locators resolves exact units; otherwise the outline."""
    if isinstance(payload, dict):
        locators = payload.get("locators")
        material_id = str(payload.get("material_id") or "").strip()
        if isinstance(locators, list) and locators:
            return _render_reading_units(payload, zh=zh)
        return _render_reading_material(material_id, zh=zh) if material_id else ""
    return _render_reading_material(str(payload or ""), zh=zh)


def _render_reading_units(reference: dict[str, Any], *, zh: bool) -> str:
    """Resolve the pinned reading units into full text blocks."""
    from deeptutor.reading.references import resolve_reading_sources

    sources = resolve_reading_sources([reference])
    if not sources:
        return ""
    heading = "阅读材料" if zh else "Reading material"
    lines = [f"## {heading}:{sources[0].name}"]
    for source in sources:
        lines.append(source.full_text[:_READING_UNIT_MAX_CHARS])
    return "\n\n".join(lines)


def _render_reading_material(material_id: str, *, zh: bool) -> str:
    from deeptutor.reading import ReadingStore, render_outline

    store = ReadingStore()
    manifest = store.manifest(material_id.strip())
    heading = "阅读材料" if zh else "Reading material"
    title = getattr(manifest, "title", "") or material_id
    lines = [f"## {heading}:{title}"]
    author = getattr(manifest, "author", "") or ""
    if author:
        lines.append(f"author: {author}")
    outline = render_outline(store, manifest.material_id) or ""
    if outline:
        lines.append(outline[:_OUTLINE_MAX_CHARS])
    return "\n\n".join(lines)


# ---------------------------------------------------------------------------
# Books (方案书)
# ---------------------------------------------------------------------------


def _render_book(payload: Any, *, zh: bool) -> str:
    """Render selected book pages via the shared book-context builder."""
    from deeptutor.book.context import build_book_context

    if isinstance(payload, dict):
        references = [payload]
    elif isinstance(payload, list):
        references = [item for item in payload if isinstance(item, dict)]
    else:
        return ""
    if not references:
        return ""
    result = build_book_context(references)
    for warning in result.warnings:
        logger.warning("book context: %s", warning)
    if not result.text.strip():
        return ""
    heading = "方案书" if zh else "Book references"
    return f"## {heading}\n\n{result.text.strip()}"


# ---------------------------------------------------------------------------
# Chat history (历史对话)
# ---------------------------------------------------------------------------


async def _render_chat_history(payload: Any, *, zh: bool) -> str:
    """Serialize referenced conversations (chat + imported agent sessions)."""
    from deeptutor.services.session import get_sqlite_session_store
    from deeptutor.services.session.source_inventory import serialize_referenced_transcript

    session_ids = _extract_session_ids(payload)
    if not session_ids:
        return ""
    store = get_sqlite_session_store()
    language = "zh" if zh else "en"
    blocks: list[str] = []
    for session_id in session_ids:
        meta = await store.get_session(session_id)
        if not meta:
            logger.warning("chat history source skipped: session %s not found", session_id)
            continue
        messages = await store.get_messages_for_context(session_id)
        transcript = serialize_referenced_transcript(meta, messages, language=language)
        if not transcript.strip():
            continue
        title = str(meta.get("title") or session_id)
        heading = f"## 历史对话:{title}" if zh else f"## Referenced conversation: {title}"
        blocks.append(f"{heading}\n\n{transcript[:_CHAT_TRANSCRIPT_MAX_CHARS]}")
    return "\n\n".join(blocks)


def _extract_session_ids(payload: Any) -> list[str]:
    """Normalize str / dict / list payloads into a deduped, capped id list."""
    raw: list[Any]
    if isinstance(payload, str):
        raw = [payload]
    elif isinstance(payload, dict):
        value = payload.get("session_ids")
        raw = value if isinstance(value, list) else []
    elif isinstance(payload, list):
        raw = payload
    else:
        return []
    seen: set[str] = set()
    session_ids: list[str] = []
    for item in raw:
        session_id = str(item or "").strip()
        if session_id and session_id not in seen:
            seen.add(session_id)
            session_ids.append(session_id)
        if len(session_ids) >= _CHAT_HISTORY_MAX_SESSIONS:
            break
    return session_ids


# ---------------------------------------------------------------------------
# Attachments (上传附件)
# ---------------------------------------------------------------------------


def _render_attachment(payload: Any, *, zh: bool) -> str:
    """Decode a base64 attachment and extract its text."""
    from deeptutor.utils.document_extractor import (
        DocumentExtractionError,
        extract_text_from_bytes,
    )

    if not isinstance(payload, dict):
        return ""
    filename = str(payload.get("filename") or "").strip()
    content_base64 = str(payload.get("content_base64") or "").strip()
    if not filename or not content_base64:
        return ""
    try:
        data = base64.b64decode(content_base64, validate=False)
    except Exception:
        logger.warning("attachment source skipped: %s is not valid base64", filename)
        return ""
    try:
        text = extract_text_from_bytes(filename, data)
    except DocumentExtractionError as exc:
        logger.warning("attachment source skipped: %s", exc)
        return ""
    if not text.strip():
        return ""
    heading = f"## 附件:{filename}" if zh else f"## Attachment: {filename}"
    return f"{heading}\n\n{text.strip()}"


__all__ = ["expand_resource_specs"]
