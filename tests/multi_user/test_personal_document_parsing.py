"""Per-user document-parsing settings (Knowledge & documents page).

Ordinary accounts may pick their own parsing engine. The contract:

* reads are secret-free and open to ordinary accounts — a user without a
  personal override sees the shared (administrator's) configuration;
* the first write seeds a personal ``document_parsing.json`` from the shared
  configuration with every engine token stripped, then applies the update;
* runtime resolution (``load_document_parsing_settings``) uses the personal
  file when it exists and the shared one otherwise, so an account that never
  customized anything keeps following the administrator;
* endpoints that *consume* a stored token (connection tests relay it to a
  caller-supplied URL) only fall back to tokens the caller actually owns.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.runtime_settings import (
    RuntimeSettingsService,
    get_runtime_settings_service,
    load_document_parsing_settings,
)


def _global_settings() -> RuntimeSettingsService:
    return get_runtime_settings_service()


def _personal_file(as_user, uid: str) -> Path:
    from deeptutor.multi_user.paths import get_owner_path_service

    with as_user(uid):
        return get_owner_path_service().get_settings_file("document_parsing")


def test_get_is_open_and_secret_free_for_ordinary_users(as_user, mu_isolated_root) -> None:
    service = _global_settings()
    full = service.load_document_parsing(include_process_overrides=False)
    engines = {name: dict(slice_) for name, slice_ in full["engines"].items()}
    engines["mineru"]["api_token"] = "admin-secret-token"
    service.save_document_parsing({"engine": "markitdown", "engines": engines})

    with as_user("u_alice"):
        payload = asyncio.run(settings_router.get_document_parsing_settings())

    assert payload["engine"] == "markitdown"
    assert "api_token" not in payload["engines"]["mineru"]
    assert payload["mineru"]["api_token_set"] is True


def test_first_write_seeds_a_personal_file_without_admin_secrets(
    as_user, mu_isolated_root
) -> None:
    service = _global_settings()
    full = service.load_document_parsing(include_process_overrides=False)
    engines = {name: dict(slice_) for name, slice_ in full["engines"].items()}
    engines["mineru"]["api_token"] = "admin-secret-token"
    service.save_document_parsing({"engine": "text_only", "engines": engines})

    with as_user("u_alice"):
        update = settings_router.DocumentParsingUpdate(engine="pymupdf4llm", engines=None)
        payload = asyncio.run(settings_router.update_document_parsing_settings(update))

    assert payload["engine"] == "pymupdf4llm"

    personal = _personal_file(as_user, "u_alice")
    assert personal.exists()
    stored = json.loads(personal.read_text(encoding="utf-8"))
    assert stored["engine"] == "pymupdf4llm"
    assert stored["engines"]["mineru"].get("api_token", "") == ""

    # The shared configuration is untouched — other accounts still follow it.
    assert _global_settings().load_document_parsing()["engine"] == "text_only"


def test_runtime_resolution_prefers_the_personal_file(as_user, mu_isolated_root) -> None:
    _global_settings().save_document_parsing({"engine": "text_only"})

    with as_user("u_alice"):
        assert load_document_parsing_settings()["engine"] == "text_only"

        update = settings_router.DocumentParsingUpdate(engine="liteparse", engines=None)
        asyncio.run(settings_router.update_document_parsing_settings(update))
        assert load_document_parsing_settings()["engine"] == "liteparse"

    # An administrator — and any scope-less background job — resolves shared.
    with as_user("root", role="admin"):
        assert load_document_parsing_settings()["engine"] == "text_only"
    assert load_document_parsing_settings()["engine"] == "text_only"


def test_stored_secret_fallback_never_uses_admin_tokens(as_user, mu_isolated_root) -> None:
    with as_user("u_alice"):
        assert settings_router._actor_may_use_stored_engine_secrets() is False

        update = settings_router.DocumentParsingUpdate(engine="markitdown", engines=None)
        asyncio.run(settings_router.update_document_parsing_settings(update))
        assert settings_router._actor_may_use_stored_engine_secrets() is True

    with as_user("root", role="admin"):
        assert settings_router._actor_may_use_stored_engine_secrets() is True
