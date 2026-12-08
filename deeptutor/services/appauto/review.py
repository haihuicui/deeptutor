"""Review hooks (case review is not part of App 自动化; kept as no-ops so the ported code reads the same)."""
from __future__ import annotations


def ensure(project: dict) -> None:
    return None


def reviewed_keys(project_id: str) -> set:
    return set()


def sync(project: dict, version: dict, blob: bytes) -> None:
    return None


def finding_review(ctx, finding: dict, body: dict, status: str) -> dict:
    return {}


def finding_adopt(ctx, finding: dict) -> None:
    return None
