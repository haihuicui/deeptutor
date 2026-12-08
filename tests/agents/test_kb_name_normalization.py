"""``normalize_kb_name_arg`` — snap/correct model-emitted KB names.

The tool-parameter ``enum`` is only a schema hint: providers do not enforce
it, and a model that emits a truncated/invented name (observed: ``reqs``
for ``reqs_docs``) used to 404 deep inside retrieval.
"""

from __future__ import annotations

import pytest

from deeptutor.agents._shared.tool_runtime import normalize_kb_name_arg


class TestNormalizeKbNameArg:
    def test_exact_match_untouched(self) -> None:
        kwargs = {"kb_name": "reqs_docs", "query": "q"}
        normalize_kb_name_arg("rag", kwargs, ["reqs_docs", "编码助手"])
        assert kwargs["kb_name"] == "reqs_docs"

    def test_unique_prefix_snaps(self) -> None:
        """The observed regression: model emitted 'reqs' for 'reqs_docs'."""
        kwargs = {"kb_name": "reqs"}
        normalize_kb_name_arg("rag", kwargs, ["reqs_docs", "编码助手"])
        assert kwargs["kb_name"] == "reqs_docs"

    def test_case_insensitive_prefix(self) -> None:
        kwargs = {"kb_name": "REQS"}
        normalize_kb_name_arg("rag", kwargs, ["reqs_docs"])
        assert kwargs["kb_name"] == "reqs_docs"

    def test_empty_name_defaults_to_single_mounted_kb(self) -> None:
        kwargs: dict = {}
        normalize_kb_name_arg("rag", kwargs, ["reqs_docs"])
        assert kwargs["kb_name"] == "reqs_docs"

    def test_empty_name_stays_empty_with_multiple_kbs(self) -> None:
        kwargs: dict = {}
        normalize_kb_name_arg("rag", kwargs, ["a", "b"])
        assert "kb_name" not in kwargs

    def test_unknown_name_raises_with_valid_choices(self) -> None:
        with pytest.raises(ValueError, match="reqs_docs"):
            normalize_kb_name_arg("rag", {"kb_name": "zzz"}, ["reqs_docs", "编码助手"])

    def test_ambiguous_prefix_raises(self) -> None:
        with pytest.raises(ValueError):
            normalize_kb_name_arg("rag", {"kb_name": "req"}, ["reqs_docs", "reqs_api"])

    def test_non_kb_tools_ignored(self) -> None:
        kwargs = {"kb_name": "reqs"}
        normalize_kb_name_arg("web_search", kwargs, ["reqs_docs"])
        assert kwargs["kb_name"] == "reqs"

    def test_no_mounted_kbs_ignored(self) -> None:
        kwargs = {"kb_name": "reqs"}
        normalize_kb_name_arg("rag", kwargs, [])
        assert kwargs["kb_name"] == "reqs"

    def test_kb_files_and_frontier_covered(self) -> None:
        for tool in ("kb_files", "knowledge_frontier"):
            kwargs = {"kb_name": "reqs"}
            normalize_kb_name_arg(tool, kwargs, ["reqs_docs"])
            assert kwargs["kb_name"] == "reqs_docs"
