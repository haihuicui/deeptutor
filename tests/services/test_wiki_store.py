"""Unit tests for the LLM-Wiki store and the llm_wiki generation source."""

from __future__ import annotations

import pytest

from deeptutor.agents.testcase.sources import render_wiki_source
from deeptutor.services.wiki.store import WikiStore


@pytest.fixture()
def store(tmp_path):
    return WikiStore(tmp_path / "wiki.db")


class TestWikiSpaces:
    def test_create_and_find(self, store):
        space = store.create_space("电商需求", "订单域", "zh")
        assert space["status"] == "empty"
        assert store.find_space(space["id"])["id"] == space["id"]
        assert store.find_space("电商需求")["id"] == space["id"]
        assert store.find_space("不存在") is None

    def test_create_requires_name(self, store):
        with pytest.raises(ValueError):
            store.create_space("  ")

    def test_delete_cascades(self, store):
        space = store.create_space("s")
        store.add_document(space["id"], filename="a.txt", content_text="text")
        store.upsert_page(space["id"], page_key="overview", title="t", content_md="x")
        assert store.delete_space(space["id"]) is True
        assert store.get_space(space["id"]) is None


class TestWikiDocuments:
    def test_add_and_dedup(self, store):
        space = store.create_space("s")
        doc_id = store.add_document(space["id"], filename="a.txt", content_text="text")
        assert doc_id is not None
        assert store.add_document(space["id"], filename="a.txt", content_text="text") is None
        docs = store.list_documents(space["id"])
        assert len(docs) == 1
        assert docs[0]["char_count"] == 4

    def test_delete(self, store):
        space = store.create_space("s")
        doc_id = store.add_document(space["id"], filename="a.txt", content_text="text")
        assert store.delete_document(doc_id) is True
        assert store.list_documents(space["id"]) == []


class TestWikiPages:
    def test_upsert_versioning(self, store):
        space = store.create_space("s")
        page_id = store.upsert_page(
            space["id"], page_key="overview", title="概览", content_md="# a", sort=0
        )
        # same content → no version bump
        store.upsert_page(space["id"], page_key="overview", title="概览", content_md="# a", sort=0)
        assert store.get_page(page_id)["version"] == 1
        # changed content → bump
        store.upsert_page(space["id"], page_key="overview", title="概览", content_md="# b", sort=0)
        assert store.get_page(page_id)["version"] == 2

    def test_invalid_kind_falls_back(self, store):
        space = store.create_space("s")
        page_id = store.upsert_page(space["id"], page_key="p", title="t", page_kind="weird")
        assert store.get_page(page_id)["page_kind"] == "module"

    def test_delete_pages_not_in(self, store):
        space = store.create_space("s")
        store.upsert_page(space["id"], page_key="keep", title="t")
        store.upsert_page(space["id"], page_key="drop", title="t")
        assert store.delete_pages_not_in(space["id"], ["keep"]) == 1
        assert [p["page_key"] for p in store.list_pages(space["id"])] == ["keep"]


class TestBriefing:
    def test_render_briefing(self, store):
        space = store.create_space("电商需求", "订单域")
        store.upsert_page(
            space["id"], page_key="overview", title="概览",
            page_kind="overview", content_md="# 概览\n订单规则…", sort=0,
        )
        briefing = store.render_briefing(space["id"])
        assert "电商需求" in briefing
        assert "[overview] 概览" in briefing
        assert "订单规则" in briefing

    def test_render_empty_space(self, store):
        space = store.create_space("s")
        assert store.render_briefing(space["id"]) == ""


class TestWikiSourceResolution:
    def test_render_by_id_and_name(self, store, monkeypatch):
        space = store.create_space("电商需求")
        store.upsert_page(space["id"], page_key="overview", title="概览", content_md="内容")

        # the resolver imports get_wiki_store lazily from the package
        from deeptutor.services import wiki as wiki_pkg

        monkeypatch.setattr(wiki_pkg, "get_wiki_store", lambda: store)

        by_id = render_wiki_source({"space_id": space["id"]})
        by_name = render_wiki_source("电商需求")
        assert "电商需求" in by_id
        assert by_id == by_name

    def test_missing_space_degrades(self, store, monkeypatch):
        from deeptutor.services import wiki as wiki_pkg

        monkeypatch.setattr(wiki_pkg, "get_wiki_store", lambda: store)
        assert render_wiki_source("不存在") == ""
        assert render_wiki_source({}) == ""
