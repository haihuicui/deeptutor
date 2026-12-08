"""Expert review: Partners / Partner Groups give advisory verdicts on test points.

A review run asks a Partner (or every member of a Partner Group) to judge each
test point against its source quotes and writes the verdict into the point's
``ai_review_json`` column via ``store.set_ai_review``. Verdicts are advisory
only — the human ``review_status`` gate (``POINT_GENERATABLE_STATUSES``) is
never touched here.

Invocation follows the cron executor's headless precedent: one stateless turn
per point (``persist=False``, no history), so the partner's own conversation
history stays clean and a malformed reply costs exactly one verdict.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from deeptutor.multi_user.models import CurrentUser
from deeptutor.multi_user.partner_access import can_use_partner
from deeptutor.multi_user.paths import user_context
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.partners import get_partner_manager
from deeptutor.services.partners.runtime import PartnerTurnOptions
from deeptutor.services.prompt import get_prompt_manager
from deeptutor.services.testcase.store import get_testcase_store

logger = logging.getLogger(__name__)

VERDICTS = ("approve", "reject", "uncertain")
MAX_POINTS_PER_RUN = 200
_MAX_BRIEFING_CHARS = 8000
_MAX_COMMENT_CHARS = 2000
_GROUP_CONCURRENCY = 2

# Built-in fallback when the yaml prompt pack is unavailable; the yaml packs
# (agents/testcase/prompts/{zh,en}/expert_review.yaml) are the real thing.
_FALLBACK_TEMPLATE = """You are a senior test-design expert reviewing an extracted test point against the source material. Judge testability, fidelity to the source quotes, and whether the point is worth its suggested priority. Your verdict is advisory to a human reviewer.

# Source material (excerpt)
{briefing}

# Test point
- Title: {title}
- Intent: {intent}
- Module: {module}
- Category: {test_category}
- Design methods: {design_methods}
- Suggested priority: {priority}
- Source quotes:
{source_quotes}

Reply with ONLY one JSON object, no prose, no markdown fences:
{{"verdict": "approve" | "reject" | "uncertain", "comment": "<=300 chars, one concrete reason"}}
- approve: the point is faithful to the quotes and worth testing as written.
- reject: the point contradicts the source, is untestable, or duplicates obvious coverage.
- uncertain: the evidence is insufficient to judge."""


@dataclass(frozen=True)
class ExpertReviewerRef:
    kind: Literal["partner", "group"]
    id: str


def parse_verdict(reply: str) -> dict[str, Any] | None:
    """Extract the verdict object from a partner reply.

    Tolerates markdown fences and surrounding prose; requires a ``verdict``
    in VERDICTS. Returns ``{"verdict", "comment"}`` or None.
    """
    text = (reply or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        # Strip one pair of fences; the brace matcher below handles the rest.
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    end = -1
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index
                break
    if end < 0:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    verdict = str(payload.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        return None
    comment = str(payload.get("comment") or "").strip()[:_MAX_COMMENT_CHARS]
    return {"verdict": verdict, "comment": comment}


def aggregate_verdicts(
    member_verdicts: list[tuple[str, str, dict[str, Any] | None]],
) -> dict[str, Any] | None:
    """Deterministically merge a group's per-member verdicts.

    ``member_verdicts`` is ``(partner_id, display_name, verdict|None)``.
    Rule: any reject → reject; otherwise all-approve → approve; anything else
    → uncertain. Returns None when no member produced a parseable verdict.
    """
    valid = [(pid, name, v) for pid, name, v in member_verdicts if v]
    if not valid:
        return None
    if any(v["verdict"] == "reject" for _, _, v in valid):
        verdict = "reject"
    elif all(v["verdict"] == "approve" for _, _, v in valid):
        verdict = "approve"
    else:
        verdict = "uncertain"
    comment = "\n".join(
        f"**{name}** ({v['verdict']}): {v['comment']}" for _, name, v in valid
    )[:_MAX_COMMENT_CHARS]
    return {
        "verdict": verdict,
        "comment": comment,
        "members": [
            {"partner_id": pid, "name": name, "verdict": v["verdict"]}
            for pid, name, v in valid
        ],
    }


def _load_review_template(language: str) -> str:
    try:
        prompts = (
            get_prompt_manager().load_prompts(
                module_name="testcase",
                agent_name="expert_review",
                language=language,
            )
            or {}
        )
        template = str(prompts.get("review_template") or "").strip()
        if template:
            return template
    except Exception as exc:  # noqa: BLE001 — prompts must never break a run
        logger.warning("expert_review prompts unavailable, using fallback: %s", exc)
    return _FALLBACK_TEMPLATE


def _render_quotes(point: dict[str, Any]) -> str:
    quotes = point.get("source_quotes") or []
    if not quotes:
        return "- (none)"
    lines = []
    for quote in quotes[:8]:
        if isinstance(quote, dict):
            text = str(quote.get("text") or quote.get("quote") or "").strip()
            locator = str(quote.get("locator") or quote.get("source") or "").strip()
        else:
            text, locator = str(quote).strip(), ""
        if text:
            lines.append(f"- {text[:500]}" + (f" [{locator}]" if locator else ""))
    return "\n".join(lines) or "- (none)"


def _build_prompt(template: str, briefing: str, point: dict[str, Any]) -> str:
    methods = point.get("design_methods") or []
    return template.format(
        briefing=briefing or "(no source briefing available)",
        title=str(point.get("title") or ""),
        intent=str(point.get("intent") or ""),
        module=str(point.get("module") or ""),
        test_category=str(point.get("test_category") or ""),
        design_methods=", ".join(str(m) for m in methods) or "-",
        priority=str(point.get("priority_suggested") or ""),
        source_quotes=_render_quotes(point),
    )


async def _ask_partner(
    partner_id: str, prompt: str, *, run_id: str
) -> str:
    """One stateless headless turn; returns the reply text ("" on failure)."""
    manager = get_partner_manager()
    instance = manager.get_partner(partner_id)
    if not instance or not instance.running:
        # Lazy start does NOT flip the persisted auto_start intent (the start
        # path deliberately skips save_config), so a stopped partner's
        # stop-state survives an expert review.
        instance = await manager.start_partner(partner_id)
    msg = InboundMessage(
        channel="web",
        sender_id="expert_review",
        chat_id=run_id,
        content=prompt,
        # Keep this key SHORT: the runtime derives a session workspace
        # directory from f"partner:{partner_id}:{session_key}" for partners
        # bound to a shared workspace, and the full task id pushes the path
        # past Windows' 260-char MAX_PATH (WinError 3 on every turn).
        session_key_override=f"exr:{run_id[-8:]}:{partner_id[-6:]}",
    )
    try:
        return await instance.runner.process_message(
            msg,
            options=PartnerTurnOptions(
                conversation_history=[],
                persist=False,
                allow_commands=False,
                capture_events=False,
            ),
        )
    except Exception:  # noqa: BLE001 — one bad turn must not sink the run
        logger.exception("expert review turn failed on partner %s", partner_id)
        return ""


def _partner_name(partner_id: str) -> str:
    config = get_partner_manager().load_config(partner_id)
    return str(getattr(config, "name", "") or partner_id)


async def _resolve_members(reviewer: ExpertReviewerRef, user: CurrentUser) -> list[str]:
    """Usable member partner ids for the reviewer, permission-filtered."""
    if reviewer.kind == "partner":
        return [reviewer.id] if can_use_partner(reviewer.id, user) else []
    from deeptutor.services.partner_groups.manager import get_partner_group_manager

    group = get_partner_group_manager().get_group(reviewer.id)
    if group is None:
        return []
    return [pid for pid in group.member_ids if can_use_partner(pid, user)]


async def run_expert_review(
    *,
    batch_id: str,
    point_ids: list[int] | None,
    reviewer: ExpertReviewerRef,
    run_id: str,
    user: CurrentUser,
    bus: Any = None,
    language: str = "zh",
) -> dict[str, Any]:
    """Review points with a partner/group and persist advisory verdicts.

    Returns the summary payload for the task's terminal frame. Partial
    results are persisted per point, so a cancelled run keeps every verdict
    it already wrote.
    """
    # The registry may launch queued tasks under a different user's context;
    # pin the whole run to the user who requested it (store + partner scope).
    with user_context(user):
        store = get_testcase_store()
        if point_ids:
            points = store.get_points(point_ids)
        else:
            points, _ = store.list_points(batch_id=batch_id, limit=MAX_POINTS_PER_RUN)
        # Reviewing human-rejected points is noise; the human already decided.
        points = [p for p in points if p.get("review_status") != "rejected"]

        briefing = ""
        batch = store.get_analysis_batch(batch_id)
        snapshot_id = (batch or {}).get("source_snapshot_id")
        if snapshot_id:
            snapshot = store.get_snapshot(snapshot_id)
            if snapshot:
                briefing = str(snapshot.get("briefing_text") or "")[:_MAX_BRIEFING_CHARS]

        member_ids = await _resolve_members(reviewer, user)
        if not member_ids:
            raise PermissionError("no usable partner for this reviewer")
        reviewer_name = (
            _partner_name(member_ids[0])
            if reviewer.kind == "partner"
            else _group_name(reviewer.id)
        )
        template = _load_review_template(language)

        summary: dict[str, Any] = {
            "run_id": run_id,
            "batch_id": batch_id,
            "reviewer": {
                "kind": reviewer.kind,
                "id": reviewer.id,
                "name": reviewer_name,
            },
            "total": len(points),
            "approve": 0,
            "reject": 0,
            "uncertain": 0,
            "failed": 0,
            "failed_point_ids": [],
        }

        semaphore = asyncio.Semaphore(_GROUP_CONCURRENCY)
        for index, point in enumerate(points):
            prompt = _build_prompt(template, briefing, point)
            if reviewer.kind == "partner":
                reply = await _ask_partner(member_ids[0], prompt, run_id=run_id)
                parsed = parse_verdict(reply)
                record = dict(parsed) if parsed else None
            else:
                record = await _review_with_group(
                    member_ids, prompt, run_id=run_id, semaphore=semaphore
                )

            if record is not None:
                record.update(
                    {
                        "reviewer_kind": reviewer.kind,
                        "reviewer_id": reviewer.id,
                        "reviewer_name": reviewer_name,
                        "reviewed_at": time.time(),
                        "run_id": run_id,
                    }
                )
                store.set_ai_review(int(point["id"]), record)
                summary[record["verdict"]] += 1
            else:
                summary["failed"] += 1
                summary["failed_point_ids"].append(int(point["id"]))

            if bus is not None:
                await bus.progress(
                    "expert review",
                    current=index + 1,
                    total=len(points),
                    metadata={
                        "expert_review": {
                            "done": index + 1,
                            "total": len(points),
                            "point_id": int(point["id"]),
                            "verdict": record["verdict"] if record else "failed",
                            "reviewer": summary["reviewer"],
                        }
                    },
                )
        return summary


def _group_name(group_id: str) -> str:
    from deeptutor.services.partner_groups.manager import get_partner_group_manager

    group = get_partner_group_manager().get_group(group_id)
    return str(getattr(group, "name", "") or group_id)


async def _review_with_group(
    member_ids: list[str],
    prompt: str,
    *,
    run_id: str,
    semaphore: asyncio.Semaphore,
) -> dict[str, Any] | None:
    """Ask every group member headlessly and aggregate their verdicts.

    Deliberately NOT ``PartnerGroupManager.send_message``: that would persist
    the exchange into the group's public transcript. Members answer
    independently; aggregation is deterministic (see ``aggregate_verdicts``).
    """

    async def ask_one(partner_id: str) -> tuple[str, str, dict[str, Any] | None]:
        async with semaphore:
            reply = await _ask_partner(partner_id, prompt, run_id=run_id)
        return (partner_id, _partner_name(partner_id), parse_verdict(reply))

    results = await asyncio.gather(*(ask_one(pid) for pid in member_ids))
    return aggregate_verdicts(list(results))
