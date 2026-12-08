"""LLM-Wiki digest pipeline.

Turns the raw documents of a wiki space into a set of structured wiki pages:

* **Step 1 (Outline)** — one LLM call reads the (capped) document corpus and
  proposes the page outline: an ``overview`` page plus ``module`` / ``rule`` /
  ``glossary`` / ``scenario`` pages, each with a stable ``page_key`` so
  rebuilds update in place instead of duplicating.
* **Step 2 (Write)** — one LLM call per page writes the markdown body,
  grounded strictly in the corpus; every page records which documents it
  drew from (``source_doc_ids``) for traceability.

Rebuilds are incremental at the page level: keys are stable, unchanged
content keeps its version, pages the new outline no longer mentions are
removed. Progress streams over the shared ``StreamBus`` like the test-design
pipeline does, so the WS router can forward stages and per-page events.
"""

from __future__ import annotations

import logging
from typing import Any

from deeptutor.core.trace import build_trace_metadata, merge_trace_metadata, new_call_id
from deeptutor.runtime.agentic import (
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
)
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.config import parse_language
from deeptutor.services.config.loader import get_capability_params
from deeptutor.services.llm import get_llm_config
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.prompt.language import append_language_directive
from deeptutor.services.wiki.store import PAGE_KINDS, get_wiki_store
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)

SOURCE = "wiki"
STAGE_OUTLINING = "outlining"
STAGE_WRITING = "writing"

CALL_KIND_WIKI_PAGE = "wiki_page_emitted"

# Corpus caps: the outline reads the whole (capped) corpus; each page write
# re-reads it too, so the caps double as per-page prompt budgets.
_DOC_MAX_CHARS = 12_000
_CORPUS_MAX_CHARS = 60_000
_MAX_PAGES = 20


class WikiDigestPipeline:
    """One-shot orchestrator per build: instantiate, call :meth:`build` once."""

    def __init__(self, *, language: str = "zh") -> None:
        self.language = parse_language(language)
        self._budgets = get_capability_params("wiki")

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
        self.usage = UsageTracker(model=self.model)
        self._temperature = 0.3
        try:
            self._prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="wiki",
                    agent_name="pipeline",
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load wiki pipeline prompts: %s", exc)
            self._prompts = {}

    # ------------------------------------------------------------------
    async def build(self, *, space_id: str, stream: StreamBus) -> dict[str, Any]:
        """Digest the space's documents into wiki pages. Returns a summary."""
        store = get_wiki_store()
        space = store.get_space(space_id)
        if space is None:
            raise ValueError(f"wiki space not found: {space_id}")
        documents = store.list_documents(space_id, include_text=True)
        if not documents:
            raise ValueError("wiki space has no documents")

        store.set_space_status(space_id, "building")
        client = build_openai_client(self.client_config)
        try:
            corpus, doc_index = self._render_corpus(documents)

            # ----- Step 1: outline -----
            async with stream.stage(STAGE_OUTLINING, source=SOURCE):
                outline_pages = await self._outline(
                    space=space, corpus=corpus, client=client, stream=stream
                )
            if not outline_pages:
                raise RuntimeError(self._t("notices.outline_unusable"))

            # ----- Step 2: write pages -----
            written: list[dict[str, Any]] = []
            async with stream.stage(STAGE_WRITING, source=SOURCE):
                for sort, page in enumerate(outline_pages):
                    content = await self._write_page(
                        space=space,
                        page=page,
                        corpus=corpus,
                        client=client,
                        stream=stream,
                    )
                    page_id = store.upsert_page(
                        space_id,
                        page_key=page["page_key"],
                        title=page["title"],
                        page_kind=page["page_kind"],
                        content_md=content,
                        source_doc_ids=page.get("source_doc_ids") or [],
                        sort=sort,
                    )
                    record = {
                        "id": page_id,
                        "page_key": page["page_key"],
                        "title": page["title"],
                        "page_kind": page["page_kind"],
                        "content_md": content,
                    }
                    written.append(record)
                    await self._emit_page(stream, record, index=sort, total=len(outline_pages))

            removed = store.delete_pages_not_in(
                space_id, [p["page_key"] for p in outline_pages]
            )
            store.set_space_status(space_id, "ready")
            return {
                "space_id": space_id,
                "pages_written": len(written),
                "pages_removed": removed,
                "documents": len(documents),
                "corpus_chars": len(corpus),
                "doc_index": doc_index,
            }
        except Exception as exc:
            store.set_space_status(space_id, "failed", error=str(exc))
            logger.exception("wiki build failed for space %s: %s", space_id, exc)
            raise

    # ------------------------------------------------------------------
    # Step 1: outline
    # ------------------------------------------------------------------
    async def _outline(
        self,
        *,
        space: dict[str, Any],
        corpus: str,
        client: Any,
        stream: StreamBus,
    ) -> list[dict[str, Any]]:
        system_prompt = append_language_directive(
            self._t("outline.system", max_pages=_MAX_PAGES), self.language
        )
        user_prompt = self._t(
            "outline.user_template",
            space_name=space["name"],
            description=space["description"] or ("(无)" if self.language == "zh" else "(none)"),
            corpus=corpus,
        )
        raw = await self._call_llm(
            client,
            system_prompt,
            user_prompt,
            max_tokens=self._budgets["outline"]["max_tokens"],
            stream=stream,
            stage=STAGE_OUTLINING,
            trace_root="wiki-outline",
        )
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        raw_pages = data.get("pages") if isinstance(data, dict) else None
        if not isinstance(raw_pages, list):
            return []
        pages: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for item in raw_pages:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            key = str(item.get("page_key") or f"page_{len(pages) + 1}").strip()
            key = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in key)[:48]
            if not key or key in seen_keys:
                key = f"page_{len(pages) + 1}"
            seen_keys.add(key)
            kind = str(item.get("page_kind") or "module").strip().lower()
            doc_ids = item.get("source_doc_ids")
            pages.append(
                {
                    "page_key": key,
                    "title": title,
                    "page_kind": kind if kind in PAGE_KINDS else "module",
                    "focus": str(item.get("focus") or "").strip(),
                    "source_doc_ids": [
                        int(d) for d in doc_ids if isinstance(d, (int, float))
                    ]
                    if isinstance(doc_ids, list)
                    else [],
                }
            )
            if len(pages) >= _MAX_PAGES:
                break
        # The overview page comes first; if the model skipped it, synthesize
        # the slot so the page writer still produces one.
        if pages and pages[0]["page_kind"] != "overview":
            pages.insert(
                0,
                {
                    "page_key": "overview",
                    "title": space["name"],
                    "page_kind": "overview",
                    "focus": "",
                    "source_doc_ids": [],
                },
            )
        return pages

    # ------------------------------------------------------------------
    # Step 2: write one page
    # ------------------------------------------------------------------
    async def _write_page(
        self,
        *,
        space: dict[str, Any],
        page: dict[str, Any],
        corpus: str,
        client: Any,
        stream: StreamBus,
    ) -> str:
        system_prompt = append_language_directive(self._t("page.system"), self.language)
        user_prompt = self._t(
            "page.user_template",
            space_name=space["name"],
            page_title=page["title"],
            page_kind=page["page_kind"],
            page_focus=page.get("focus") or ("(无)" if self.language == "zh" else "(none)"),
            corpus=corpus,
        )
        content = await self._call_llm(
            client,
            system_prompt,
            user_prompt,
            max_tokens=self._budgets["page"]["max_tokens"],
            stream=stream,
            stage=STAGE_WRITING,
            trace_root=f"wiki-page-{page['page_key']}",
        )
        content = (content or "").strip()
        if not content:
            content = (
                f"# {page['title']}\n\n(本页生成失败,请重新构建。)"
                if self.language == "zh"
                else f"# {page['title']}\n\n(Page generation failed; rebuild the wiki.)"
            )
        return content

    # ------------------------------------------------------------------
    # LLM plumbing
    # ------------------------------------------------------------------
    async def _call_llm(
        self,
        client: Any,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        stream: StreamBus,
        stage: str,
        trace_root: str,
    ) -> str:
        kwargs = build_completion_kwargs(
            temperature=self._temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            reasoning_effort=self.reasoning_effort,
        )
        response = await client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            **kwargs,
        )
        try:
            self.usage.add_from_response(response)
        except Exception:
            pass
        choice = (response.choices or [None])[0]
        message = getattr(choice, "message", None)
        text = getattr(message, "content", "") if message else ""
        call_id = new_call_id(trace_root)
        meta = build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label=trace_root,
            call_kind="llm_reasoning",
            trace_id=call_id,
            trace_role="thought",
            trace_group="stage",
        )
        await stream.progress(
            trace_root,
            source=SOURCE,
            stage=stage,
            metadata=merge_trace_metadata(meta, {"trace_kind": "info"}),
        )
        return text or ""

    # ------------------------------------------------------------------
    async def _emit_page(
        self, stream: StreamBus, page: dict[str, Any], *, index: int, total: int
    ) -> None:
        meta = build_trace_metadata(
            call_id=new_call_id(f"wiki-page-{index + 1}"),
            phase=STAGE_WRITING,
            label=page["title"],
            call_kind=CALL_KIND_WIKI_PAGE,
            trace_id=page["page_key"],
            trace_role="response",
            trace_group="stage",
            page_index=index,
            total_pages=total,
            wiki_page=page,
        )
        await stream.content(
            "",
            source=SOURCE,
            stage=STAGE_WRITING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    # ------------------------------------------------------------------
    @staticmethod
    def _render_corpus(documents: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        """Concatenate documents into the capped corpus the prompts read.

        Each document is tagged with its store id (``[doc N]``) so the model
        can cite ``source_doc_ids`` accurately.
        """
        blocks: list[str] = []
        index: list[dict[str, Any]] = []
        used = 0
        for doc in documents:
            text = str(doc.get("content_text") or "")[:_DOC_MAX_CHARS]
            block = f"[doc {doc['id']}] {doc['filename']}\n{text}"
            if used + len(block) > _CORPUS_MAX_CHARS:
                remaining = _CORPUS_MAX_CHARS - used
                if remaining > 500:
                    blocks.append(block[:remaining] + "\n…(truncated)")
                    index.append({"id": doc["id"], "filename": doc["filename"]})
                break
            blocks.append(block)
            index.append({"id": doc["id"], "filename": doc["filename"]})
            used += len(block)
        return "\n\n---\n\n".join(blocks), index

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
                # Missing keys keep their ``{placeholder}`` visible instead
                # of discarding all other substitutions (KeyError path).
                return value.format_map(_Passthrough(kwargs))
            except (IndexError, ValueError):
                return value
        return value


class _Passthrough(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


__all__ = ["CALL_KIND_WIKI_PAGE", "STAGE_OUTLINING", "STAGE_WRITING", "WikiDigestPipeline"]
