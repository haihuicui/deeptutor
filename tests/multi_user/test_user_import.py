"""Admin batch user import and Unicode username validation."""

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


def test_plain_username_accepts_chinese_characters() -> None:
    validated = auth_router.RegisterRequest(username="张三", password="password-1")
    assert validated.username == "张三"


def test_plain_username_accepts_mixed_unicode_and_ascii() -> None:
    validated = auth_router.RegisterRequest(username="学员_2026-test", password="password-1")
    assert validated.username == "学员_2026-test"


def test_plain_username_still_rejects_whitespace_and_symbols() -> None:
    with pytest.raises(Exception):
        auth_router.RegisterRequest(username="bad name!", password="password-1")


def test_email_addresses_still_pass() -> None:
    validated = auth_router.RegisterRequest(username="learner@example.com", password="password-1")
    assert validated.username == "learner@example.com"


def test_batch_import_creates_rows_and_reports_failures(admin_client) -> None:
    from deeptutor.services.auth import list_users

    response = admin_client.post(
        "/api/auth/users/import",
        json={
            "users": [
                {"username": "张三", "password": "password-1"},
                {"username": "lisi@example.com", "password": "password-2"},
                {"username": "张三", "password": "password-3"},  # duplicate within batch
                {"username": "short", "password": "x"},  # invalid password
            ]
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 2
    assert body["failed"] == 2
    by_index = {row["index"]: row for row in body["results"]}
    assert by_index[0]["ok"] is True
    assert by_index[1]["ok"] is True
    assert by_index[2]["ok"] is False and "already taken" in by_index[2]["error"]
    assert by_index[3]["ok"] is False

    usernames = {u["username"] for u in list_users()}
    assert "张三" in usernames
    assert "lisi@example.com" in usernames
    assert "short" not in usernames


def test_batch_import_rejects_existing_usernames_without_touching_them(admin_client) -> None:
    from deeptutor.services.auth import add_user, list_users

    add_user("existing-user", "original-password-1")

    response = admin_client.post(
        "/api/auth/users/import",
        json={"users": [{"username": "existing-user", "password": "replacement-1"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["created"] == 0
    assert body["failed"] == 1
    assert "already taken" in body["results"][0]["error"]
    # The pre-existing account is untouched — still exactly one record.
    assert sum(1 for u in list_users() if u["username"] == "existing-user") == 1


def test_batch_import_accepts_large_rosters(admin_client) -> None:
    """There is no row cap: a whole-school roster must import in one request."""
    response = admin_client.post(
        "/api/auth/users/import",
        json={"users": [{"username": f"user-{i}", "password": "password-1"} for i in range(600)]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["created"] == 600
    assert body["failed"] == 0
