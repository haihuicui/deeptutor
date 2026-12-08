"""Source registry for test-case generation.

A *source* is one piece of raw material the pipeline grounds generation on:
a natural-language description, pasted requirement text, a mounted knowledge
base (RAG / PageIndex), an OpenAPI document, a set of existing cases to
mimic, or an LLM-Wiki space (``SourceKind.LLM_WIKI``) whose structured pages
are rendered inline.

The pipeline asks this module to *resolve* the caller-supplied source specs
into prompt-ready text blocks; per-source resolution logic lives here so the
pipeline never branches on source kind. Knowledge-base sources are the one
exception: they don't produce text — they mount retrieval tools (rag /
PageIndex) exactly like the question pipeline does, so resolution returns a
note telling the model to use those tools.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from typing import Any

import yaml

from deeptutor.agents.testcase.models import SourceKind

logger = logging.getLogger(__name__)

# Hard caps keep a pathological spec / document from blowing up the prompt.
_OPENAPI_MAX_ENDPOINTS = 200
_OPENAPI_MAX_FIELD_CHARS = 240
_SOURCE_TEXT_MAX_CHARS = 24_000
_EXISTING_CASES_MAX = 20


@dataclass(frozen=True)
class SourceSpec:
    """One caller-supplied generation source.

    ``payload`` shape depends on ``kind``:
      natural_language / requirement_text → free text
      knowledge_base                      → KB name (mounts rag tools)
      openapi                             → raw OpenAPI JSON/YAML text
      existing_cases                      → free text of exported cases
      notebook                            → notebook id (legacy str, whole book)
                                            or ``{"notebook_id", "record_ids": [str]}``
      question_bank                       → ``"all"`` (legacy str) or
                                            ``{"entry_ids": [int]}``
      reading_material                    → material id (legacy str, outline)
                                            or ``{"material_id", "revision", "locators": [int]}``
      book                                → ``{"book_id", "page_ids": [str]}``
      chat_history                        → session id (legacy str) or
                                            ``{"session_ids": [str]}``
      attachment                          → ``{"filename", "content_base64", "mime_type"}``
      llm_wiki                            → space id/name (str) or ``{"space_id": ...}``

    Structured (dict / list) payloads ride through untouched — the resource
    kinds are expanded by ``resource_resolver.expand_resource_specs``, and the
    text kinds here expect strings (guarded with ``isinstance``).
    """

    kind: SourceKind
    payload: Any


class SourceResolutionError(ValueError):
    """A source spec was malformed or its kind is not resolvable yet."""


def parse_source_specs(raw: Any) -> list[SourceSpec]:
    """Coerce the WS/REST ``sources`` payload into validated specs.

    Tolerant by design: non-dict entries and unknown kinds are dropped, so a
    newer frontend talking to this backend degrades instead of erroring.
    """
    if not isinstance(raw, list):
        return []
    specs: list[SourceSpec] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            kind = SourceKind(str(item.get("kind", "")).strip().lower())
        except ValueError:
            continue
        payload = item.get("payload", "")
        if isinstance(payload, str):
            payload = payload.strip()
        # 结构化 payload(dict/list)保持原样,由 resource_resolver 展开
        specs.append(SourceSpec(kind=kind, payload=payload))
    return specs


def resolve_sources(
    specs: list[SourceSpec],
    *,
    language: str = "en",
) -> tuple[str, list[str]]:
    """Render prompt-ready briefing text from the source specs.

    Returns ``(briefing_text, kb_names)`` — ``kb_names`` lists every
    knowledge-base source (the pipeline mounts retrieval tools for them
    instead of inlining text). Unresolvable llm-wiki spaces degrade to a
    skip-with-log instead of failing the run.
    """
    zh = language == "zh"
    blocks: list[str] = []
    kb_names: list[str] = []
    for spec in specs:
        if spec.kind == SourceKind.LLM_WIKI:
            block = render_wiki_source(spec.payload, zh=zh)
            if block:
                blocks.append(block[:_SOURCE_TEXT_MAX_CHARS])
            continue
        if spec.kind == SourceKind.KNOWLEDGE_BASE:
            kb_name = spec.payload if isinstance(spec.payload, str) else ""
            if kb_name and kb_name not in kb_names:
                kb_names.append(kb_name)
            continue
        if spec.kind in (
            SourceKind.NOTEBOOK,
            SourceKind.QUESTION_BANK,
            SourceKind.READING_MATERIAL,
            SourceKind.BOOK,
            SourceKind.CHAT_HISTORY,
            SourceKind.ATTACHMENT,
        ):
            # Resource-center picks are expanded into text blocks by
            # ``resource_resolver.expand_resource_specs`` upstream (the
            # expansion needs async store access); nothing to do here.
            continue
        if not isinstance(spec.payload, str) or not spec.payload:
            continue
        if spec.kind == SourceKind.NATURAL_LANGUAGE:
            heading = "测试目标描述" if zh else "Test objective"
            body = spec.payload
        elif spec.kind == SourceKind.REQUIREMENT_TEXT:
            heading = "需求文档" if zh else "Requirement document"
            body = spec.payload
        elif spec.kind == SourceKind.OPENAPI:
            heading = "接口文档 (OpenAPI)" if zh else "API document (OpenAPI)"
            body = summarize_openapi(spec.payload)
        elif spec.kind == SourceKind.EXISTING_CASES:
            heading = "已有用例（参考风格）" if zh else "Existing cases (style reference)"
            body = spec.payload
        else:  # pragma: no cover - guarded by SourceKind enum
            continue
        blocks.append(f"## {heading}\n\n{body[:_SOURCE_TEXT_MAX_CHARS]}")
    return "\n\n".join(blocks), kb_names


# ---------------------------------------------------------------------------
# OpenAPI summarizer
# ---------------------------------------------------------------------------


def summarize_openapi(raw_text: str) -> str:
    """Parse an OpenAPI 3.x / Swagger 2.x document into a compact endpoint
    inventory the planner can reason over.

    Returns the raw text (truncated) when the document cannot be parsed, so
    generation degrades to "read the doc yourself" instead of failing.
    """
    doc = _load_spec(raw_text)
    if not isinstance(doc, dict):
        return raw_text[:_SOURCE_TEXT_MAX_CHARS]

    info = doc.get("info") or {}
    title = str(info.get("title") or "").strip()
    version = str(info.get("version") or "").strip()
    header = f"{title} {version}".strip()

    paths = doc.get("paths") or {}
    lines: list[str] = [header] if header else []
    count = 0
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            if count >= _OPENAPI_MAX_ENDPOINTS:
                lines.append(f"... ({len(paths)} paths total, truncated)")
                return "\n".join(lines)
            op = op if isinstance(op, dict) else {}
            summary = str(op.get("summary") or op.get("operationId") or "").strip()
            line = f"- {method.upper()} {path}"
            if summary:
                line += f" — {summary}"
            params = _format_parameters(op.get("parameters"))
            if params:
                line += f"\n  params: {params}"
            body = _format_request_body(op.get("requestBody") or op.get("parameters"))
            if body:
                line += f"\n  body: {body}"
            responses = op.get("responses") or {}
            codes = ", ".join(str(c) for c in list(responses.keys())[:6])
            if codes:
                line += f"\n  responses: {codes}"
            lines.append(line)
            count += 1
    return "\n".join(lines) if lines else raw_text[:_SOURCE_TEXT_MAX_CHARS]


def _load_spec(raw_text: str) -> Any:
    text = (raw_text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _short_schema(schema: Any, depth: int = 0) -> str:
    """Render a JSON-schema fragment as ``name:type`` pairs, depth-limited."""
    if depth > 2 or not isinstance(schema, dict):
        return ""
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        if schema.get("type"):
            return str(schema["type"])
        return ""
    parts = []
    required = set(schema.get("required") or [])
    for name, prop in list(properties.items())[:12]:
        if not isinstance(prop, dict):
            continue
        ptype = str(prop.get("type") or "object")
        marker = "*" if name in required else ""
        if ptype == "object" and prop.get("properties"):
            nested = _short_schema(prop, depth + 1)
            parts.append(f"{name}{marker}:{{{nested}}}" if nested else f"{name}{marker}:object")
        else:
            parts.append(f"{name}{marker}:{ptype}")
    return ", ".join(parts)[:_OPENAPI_MAX_FIELD_CHARS]


def _format_parameters(parameters: Any) -> str:
    if not isinstance(parameters, list):
        return ""
    parts = []
    for param in parameters[:12]:
        if not isinstance(param, dict):
            continue
        name = str(param.get("name") or "")
        if not name:
            continue
        where = str(param.get("in") or "")
        ptype = ""
        schema = param.get("schema")
        if isinstance(schema, dict):
            ptype = str(schema.get("type") or "")
        marker = "*" if param.get("required") else ""
        parts.append(f"{name}{marker}({where}:{ptype or 'any'})")
    return ", ".join(parts)


def _format_request_body(body_or_params: Any) -> str:
    """Swagger 2.x keeps the body in ``parameters``; 3.x in ``requestBody``."""
    if isinstance(body_or_params, dict):  # OpenAPI 3.x requestBody
        content = body_or_params.get("content") or {}
        for media in ("application/json", "application/x-www-form-urlencoded", "multipart/form-data"):
            media_obj = content.get(media)
            if isinstance(media_obj, dict):
                rendered = _short_schema(media_obj.get("schema"))
                if rendered:
                    return rendered
        return ""
    if isinstance(body_or_params, list):  # Swagger 2.x body parameter
        for param in body_or_params:
            if isinstance(param, dict) and param.get("in") == "body":
                rendered = _short_schema(param.get("schema"))
                if rendered:
                    return rendered
    return ""


# ---------------------------------------------------------------------------
# LLM-Wiki source
# ---------------------------------------------------------------------------


def render_wiki_source(payload: Any, *, zh: bool = False) -> str:
    """Render an LLM-Wiki space's pages as a briefing block.

    ``payload`` is a space id/name (str) or ``{"space_id": ...}``. Unknown or
    empty spaces resolve to "" (skipped with a log — a deleted space must not
    take down the whole generation run).
    """
    if isinstance(payload, dict):
        key = str(payload.get("space_id") or payload.get("space") or "").strip()
    else:
        key = str(payload or "").strip()
    if not key:
        return ""
    try:
        from deeptutor.services.wiki import get_wiki_store

        store = get_wiki_store()
        space = store.find_space(key)
        if space is None:
            logger.warning("llm_wiki source skipped: space not found (%s)", key)
            return ""
        return store.render_briefing(str(space["id"]), max_chars=_SOURCE_TEXT_MAX_CHARS)
    except Exception as exc:
        logger.warning("llm_wiki source resolution failed (%s): %s", key, exc)
        return ""


__all__ = [
    "SourceResolutionError",
    "SourceSpec",
    "parse_source_specs",
    "render_wiki_source",
    "resolve_sources",
    "summarize_openapi",
]
