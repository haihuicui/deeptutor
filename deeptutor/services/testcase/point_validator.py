"""Server-side validation for extracted test points.

The Extract phase's prompt contract asks the model for verbatim source
quotes — but the model is *not* trusted to comply. This module is the single
source of truth for whether a quote actually exists in the source material,
plus a set of cheap heuristic checks (duplication, element-level points)
that decide which points get surfaced to the reviewer first.

Everything here is deterministic (stdlib only): no LLM calls, no extra
dependencies, so it runs synchronously at the end of the Extract phase.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import logging
import re
from typing import Any

from deeptutor.agents.testcase.models import (
    QUOTE_STATUSES,
    VALID_TEST_CATEGORIES,
    SourceQuote,
    TestPointDraft,
    normalize_design_methods,
)

logger = logging.getLogger(__name__)

# Fuzzy-match acceptance threshold for a quote (token/char similarity after
# normalization). Below this the quote counts as unverifiable.
_FUZZY_THRESHOLD = 0.85
# Window radius (chars) around an exact miss when fuzzy-searching the
# briefing; keeps the fuzzy pass O(n·w) instead of O(n²).
_FUZZY_WINDOW = 400
# title+intent similarity at/above which two points share a dedup group.
_DEDUP_THRESHOLD = 0.9

# Patterns that mark an "element-level" point (a bare UI control check with
# no business assertion) — the review page deprioritizes these.
_ELEMENT_LEVEL_PATTERNS = (
    re.compile(r"(输入框|按钮|下拉框|复选框|单选框|文本框).{0,8}(存在|显示|可见|是否)"),
    re.compile(r"\b(text ?field|button|checkbox|dropdown|input)\b.{0,24}\b(exists?|visible|displayed)\b", re.I),
)

# Everything that is not a word character (letters/digits/CJK) — punctuation,
# quotes, full/half-width variants — is stripped before matching, so a quote
# still verifies when the model normalizes 「」/"" or ，/, against the source.
_NON_WORD_RE = re.compile(r"[^\w]+", re.UNICODE)


def _normalize(text: str) -> str:
    """Punctuation/whitespace-insensitive normalization for quote matching."""
    return _NON_WORD_RE.sub("", (text or "").lower())


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


# ---------------------------------------------------------------------------
# Quote verification
# ---------------------------------------------------------------------------


def verify_quote(quote: str, corpus: str) -> dict[str, Any]:
    """Check ``quote`` against the source corpus (the batch's briefing).

    Returns the ``match`` dict persisted on the SourceQuote:
    ``{"verified": bool, "method": "exact|fuzzy|none", "score": float,
    "offset": int|None}`` — ``offset`` is the char position in the corpus,
    which lets the UI highlight the quote in the snapshot preview.
    """
    needle = _normalize(quote)
    haystack = _normalize(corpus)
    if not needle or not haystack:
        return {"verified": False, "method": "none", "score": 0.0, "offset": None}

    index = haystack.find(needle)
    if index >= 0:
        return {"verified": True, "method": "exact", "score": 1.0, "offset": index}

    # Fuzzy pass: slide a window of roughly the quote's length across the
    # corpus and keep the best similarity. ``quick_ratio`` is an upper bound
    # computed in O(n) — only windows that can plausibly clear the threshold
    # pay for the full ``ratio``.
    best_score = 0.0
    best_offset: int | None = None
    size = len(needle)
    step = max(16, size // 2)
    for start in range(0, max(1, len(haystack) - size + 1), step):
        window = haystack[start : start + size + _FUZZY_WINDOW // 4]
        matcher = SequenceMatcher(None, needle, window, autojunk=False)
        if matcher.quick_ratio() < _FUZZY_THRESHOLD:
            continue
        score = matcher.ratio()
        if score > best_score:
            best_score = score
            best_offset = start
    verified = best_score >= _FUZZY_THRESHOLD
    return {
        "verified": verified,
        "method": "fuzzy" if verified else "none",
        "score": round(best_score, 3),
        "offset": best_offset if verified else None,
    }


def aggregate_quote_status(quotes: list[SourceQuote]) -> str:
    """Fold per-quote verification into the point-level ``quote_status``."""
    if not quotes:
        return "unverified"
    verified = sum(1 for q in quotes if q.match.get("verified"))
    if verified == len(quotes):
        return "verified"
    if verified > 0:
        return "partial"
    return "unverified"


# ---------------------------------------------------------------------------
# Point-level checks
# ---------------------------------------------------------------------------


def looks_element_level(title: str, intent: str) -> bool:
    text = f"{title} {intent}"
    return any(pattern.search(text) for pattern in _ELEMENT_LEVEL_PATTERNS)


def assign_dedup_groups(points: list[TestPointDraft]) -> None:
    """Cluster near-duplicate points (title+intent similarity) into groups;
    members of a group get the same ``dedup_group`` id and an attention flag
    on every member after the first."""
    groups: list[list[int]] = []
    signatures = [_normalize(f"{p.title} {p.intent}") for p in points]
    for i, sig in enumerate(signatures):
        if not sig:
            continue
        placed = False
        for group in groups:
            if _similarity(sig, signatures[group[0]]) >= _DEDUP_THRESHOLD:
                group.append(i)
                placed = True
                break
        if not placed:
            groups.append([i])
    group_id = 0
    for group in groups:
        if len(group) < 2:
            continue
        group_id += 1
        for order, index in enumerate(group):
            points[index].dedup_group = group_id
            if order > 0:
                points[index].needs_attention = True


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def validate_test_points(
    points: list[TestPointDraft],
    *,
    corpus: str,
) -> list[TestPointDraft]:
    """Run all deterministic checks in place; returns the same list.

    Order matters: enum hygiene → quote verification → element-level →
    dedup (dedup reads the attention flags the earlier steps may have set,
    and never clears them).
    """
    for point in points:
        if point.test_category not in VALID_TEST_CATEGORIES:
            point.test_category = "functional"
        point.design_methods = normalize_design_methods(point.design_methods)

        reasons: list[str] = []
        for quote in point.source_quotes:
            quote.match = verify_quote(quote.quote, corpus)
        point.quote_status = aggregate_quote_status(point.source_quotes)
        if point.quote_status not in QUOTE_STATUSES:
            point.quote_status = "unverified"

        # Confidence is the model's self-assessment corrected by evidence:
        # an unverifiable quote (or no quote at all) drags it down.
        if point.source_quotes and point.quote_status == "verified":
            point.confidence = min(1.0, point.confidence * 1.1)
        elif point.quote_status == "partial":
            point.confidence = point.confidence * 0.8
            reasons.append("quote_unverified")
        elif point.source_quotes:
            point.confidence = point.confidence * 0.6
            reasons.append("quote_unverified")
        else:
            # No quote at all: the point is model inference. Hard-cap the
            # confidence (prompts already forbid >0.4; enforce it) and flag
            # for review — nothing ships on a guess.
            point.confidence = min(point.confidence * 0.75, 0.4)
            reasons.append("inferred")

        if point.confidence < 0.4 and "low_confidence" not in reasons:
            reasons.append("low_confidence")
        if looks_element_level(point.title, point.intent):
            point.confidence = point.confidence * 0.7
            reasons.append("element_level")

        point.attention_reasons = reasons
        point.needs_attention = bool(reasons)

    assign_dedup_groups(points)
    # assign_dedup_groups flags attention on group members after the first —
    # surface the reason alongside.
    for point in points:
        if point.dedup_group is not None and point.needs_attention and "dedup" not in point.attention_reasons:
            point.attention_reasons.append("dedup")
    return points


__all__ = [
    "aggregate_quote_status",
    "assign_dedup_groups",
    "looks_element_level",
    "validate_test_points",
    "verify_quote",
]
