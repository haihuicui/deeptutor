"""Admin bulk user deletion and the relaxed password floor (min 4 chars)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import deeptutor.api.routers.auth as auth_router


@pytest.fixture
def admin_client(mu_isolated_root, monkeypatch):
    from deeptutor.api.routers.auth import require_admin
    from deeptutor.multi_user.identity import save_user
    from deeptutor.services.auth import TokenPayload

    admin = save_user("admin", "$2b$12$placeholder", role="admin")
    token = TokenPayload(username="admin", role="admin", user_id=admin["id"])
    monkeypatch.setattr(auth_router, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_router, "decode_token", lambda _token: token)

    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api/auth")
    app.dependency_overrides[require_admin] = lambda: token
    return TestClient(app)


def test_password_validator_accepts_four_characters() -> None:
    validated = auth_router.RegisterRequest(username="zhangsan", password="1234")
    assert validated.password == "1234"


def test_password_validator_still_rejects_shorter_than_four() -> None:
    with pytest.raises(Exception):
        auth_router.RegisterRequest(username="zhangsan", password="123")


def test_bulk_delete_removes_rows_and_reports_failures(admin_client) -> None:
    from deeptutor.services.auth import add_user, list_users

    add_user("user-a", "password-1")
    add_user("user-b", "password-2")

    response = admin_client.post(
        "/api/auth/users/bulk-delete",
        json={"usernames": ["user-a", "user-b", "ghost-user", "admin"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == 2
    assert body["failed"] == 2
    by_username = {row["username"]: row for row in body["results"]}
    assert by_username["user-a"]["ok"] is True
    assert by_username["user-b"]["ok"] is True
    assert by_username["ghost-user"]["ok"] is False
    assert by_username["admin"]["ok"] is False
    assert "own account" in by_username["admin"]["error"]

    usernames = {u["username"] for u in list_users()}
    assert "user-a" not in usernames
    assert "user-b" not in usernames
    assert "admin" in usernames


def test_bulk_delete_accepts_large_batches(admin_client) -> None:
    """No hard cap: unknown names simply land in the per-row failures."""
    response = admin_client.post(
        "/api/auth/users/bulk-delete",
        json={"usernames": [f"user-{i}" for i in range(600)]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == 0
    assert body["failed"] == 600


def test_created_user_gets_the_open_default_grant(admin_client) -> None:
    """A new standard account starts fully authorized: every assignable
    resource enumerated, tool surfaces unrestricted (None)."""
    from deeptutor.multi_user.identity import get_user_by_id
    from deeptutor.multi_user.grants import load_grant

    response = admin_client.post(
        "/api/auth/users",
        json={"username": "newbie", "password": "1234", "preset": "standard"},
    )
    assert response.status_code == 201, response.text
    user_id = response.json()["user_id"]
    assert get_user_by_id(user_id) is not None

    grant = load_grant(user_id)
    assert grant["enabled_tools"] is None
    assert grant["mcp_tools"] == ["*"]
    assert grant["cli_apps"] == ["*"]
    assert grant["exec_enabled"] is None
    assert grant["learning_policy"] is None
    # Lists are materialized (possibly empty), never missing.
    assert isinstance(grant["models"]["llm"], list)
    assert isinstance(grant["knowledge_bases"], list)
    assert isinstance(grant["skills"], list)


def test_imported_users_get_the_open_default_grant(admin_client) -> None:
    from deeptutor.services.auth import get_user_info
    from deeptutor.multi_user.grants import load_grant

    response = admin_client.post(
        "/api/auth/users/import",
        json={"users": [{"username": "roster-1", "password": "1234"}]},
    )
    assert response.status_code == 200
    assert response.json()["created"] == 1

    info = get_user_info("roster-1")
    grant = load_grant(str(info["id"]))
    assert grant["enabled_tools"] is None
    assert grant["mcp_tools"] == ["*"]
