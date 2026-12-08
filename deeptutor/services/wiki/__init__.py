"""LLM-Wiki subsystem (文档知识 Wiki).

Users import requirement documents into a *wiki space*; an LLM digest
pipeline (``deeptutor.agents.wiki.pipeline``) turns them into structured
wiki pages (overview / module / rule / glossary / scenario) that the
test-design pipeline can mount as a generation source (``llm_wiki``).
"""

from deeptutor.services.wiki.store import WikiStore, get_wiki_store, reset_wiki_store

__all__ = ["WikiStore", "get_wiki_store", "reset_wiki_store"]
