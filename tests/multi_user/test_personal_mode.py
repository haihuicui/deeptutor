"""Personal mode ("Temporary Settings") for ordinary users.

Personal mode is the standing rule for ordinary accounts — not a switch:
every model request an ordinary account makes resolves from the user's OWN
catalog file, never the shared admin one. The guarantees asserted here:

* the resolution seam (``get_model_catalog_service``) swaps catalogs for
  ordinary users and only for them;
* the grant layer shows the user ONLY their own models — admin grants never
  apply, so validation can never bless a profile the runtime would not
  resolve;
* the first open of Temporary Settings seeds the personal catalog from the
  shared one with every secret stripped — providers, URLs and model lists
  carry over, API keys never do;
* an unconfigured service fails with guidance pointing at the user's own
  settings, not at an administrator they no longer depend on;
* the HTTP endpoints act on the caller's own file only, and refuse actors
  for whom "own file" would mean the wrong thing (admins, partners).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.multi_user import model_access, personal_models
from deeptutor.services.config import model_catalog as model_catalog_module
from deeptutor.services.config import provider_runtime

ADMIN_PROFILE = "llm-profile-admin-shared"
PERSONAL_PROFILE = "llm-profile-personal-key"
EMBEDDING_PROFILE = "embedding-profile-personal"


def _personal_llm_profile() -> dict[str, Any]:
    return {
        "id": PERSONAL_PROFILE,
        "name": "My own key",
        "binding": "openai",
        "api_key": "sk-personal",
        "base_url": "https://api.example.com/v1",
        "models": [{"id": "m-own", "name": "My model", "model": "gpt-4o-mini"}],
    }


def _write_owner_catalog(as_user, uid: str, services: dict[str, Any]) -> Path:
    with as_user(uid):
        path = personal_models.owner_catalog_service().path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "services": services}), encoding="utf-8")
    return path


def _write_admin_catalog(as_user, catalog: dict[str, Any]) -> None:
    with as_user("root", role="admin"):
        path = model_access.admin_catalog_service().path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog), encoding="utf-8")


@pytest.fixture
def no_grants(monkeypatch):
    monkeypatch.setattr(model_access, "load_grant", lambda _uid=None: {"models": {"llm": []}})


@pytest.fixture
def admin_grant(monkeypatch):
    """One granted, available admin model — invisible in personal mode."""
    shared = {
        "id": ADMIN_PROFILE,
        "name": "Team key",
        "binding": "openai",
        "api_key": "sk-team",
        "models": [{"id": "m-team", "name": "Team model", "model": "gpt-4o"}],
    }
    monkeypatch.setattr(
        model_access, "admin_catalog", lambda: {"services": {"llm": {"profiles": [shared]}}}
    )
    monkeypatch.setattr(
        model_access,
        "load_grant",
        lambda _uid=None: {
            "models": {"llm": [{"profile_id": ADMIN_PROFILE, "model_ids": ["m-team"]}]}
        },
    )


def test_personal_mode_is_the_rule_for_ordinary_accounts(as_user, mu_isolated_root):
    with as_user("u_alice"):
        assert personal_models.personal_mode_enabled() is True
    with as_user("root", role="admin"):
        assert personal_models.personal_mode_enabled() is False


def test_resolution_seam_uses_the_users_own_catalog(as_user, mu_isolated_root):
    with as_user("u_alice"):
        personal_path = model_catalog_module.get_model_catalog_service().path
    with as_user("root", role="admin"):
        admin_path = model_catalog_module.get_model_catalog_service().path

    assert personal_path != admin_path
    assert "users/u_alice" in personal_path.as_posix()


def test_resolution_seam_fails_closed_for_ordinary_accounts(
    as_user, mu_isolated_root, monkeypatch
):
    """A broken personal catalog must raise, never fall back to the admin's.

    The shared admin catalog holds the administrator's real credentials; a
    silent fallback here (the old ``except Exception: pass``) lent them to
    any ordinary account whose owner resolution hiccuped.
    """

    def _boom():
        raise RuntimeError("disk error")

    monkeypatch.setattr(personal_models, "owner_catalog_ready", _boom)
    with as_user("u_alice"):
        with pytest.raises(RuntimeError, match="disk error"):
            model_catalog_module.get_model_catalog_service()

    # Administrators and scope-less contexts (CLI) keep the shared catalog.
    with as_user("root", role="admin"):
        assert model_catalog_module.get_model_catalog_service() is not None
    assert model_catalog_module.get_model_catalog_service() is not None


def test_llm_config_cache_is_isolated_per_account(as_user, mu_isolated_root, monkeypatch):
    """One account's resolved api_key must never be served to another account.

    Regression: ``_LLM_CONFIG_CACHE`` used to be a single process-wide entry,
    so whichever account resolved first (usually the administrator) stamped
    the credentials every other account's unscoped ``get_llm_config()`` call
    received.
    """
    from deeptutor.multi_user.context import get_current_user_or_none
    from deeptutor.services.llm import config as llm_config_module

    def _resolve(*_args, **_kwargs):
        user = get_current_user_or_none()
        key = "sk-admin" if (user is None or user.is_admin) else f"sk-{user.id}"
        return provider_runtime.ResolvedLLMConfig(
            model="gpt-4o-mini",
            provider_name="openai",
            provider_mode="direct",
            binding="openai",
            api_key=key,
            base_url="https://api.example.com/v1",
            effective_url="https://api.example.com/v1",
        )

    monkeypatch.setattr(llm_config_module, "resolve_llm_runtime_config", _resolve)
    llm_config_module.clear_llm_config_cache()

    # The shared scope (admin/startup) resolves first and caches — the
    # historical leak vector.
    assert llm_config_module.get_llm_config().api_key == "sk-admin"

    with as_user("u_alice"):
        assert llm_config_module.get_llm_config().api_key == "sk-u_alice"
        # A warm-cache hit inside her own scope returns her own config.
        assert llm_config_module.get_llm_config().api_key == "sk-u_alice"

    with as_user("u_bob"):
        assert llm_config_module.get_llm_config().api_key == "sk-u_bob"

    # Neither user's resolution polluted the shared scope.
    assert llm_config_module.get_llm_config().api_key == "sk-admin"


def test_config_test_runner_worker_inherits_caller_user(as_user, mu_isolated_root, monkeypatch):
    """The diagnostics thread must resolve/persist under the caller's scope.

    Regression: the bare ``threading.Thread`` dropped the contextvars, so a
    personal "test connection" run resolved (and persisted embedding results
    into) the shared admin catalog.
    """
    import threading

    from deeptutor.multi_user.context import get_current_user_or_none
    from deeptutor.services.config.test_runner import ConfigTestRunner

    done = threading.Event()
    seen: list[Any] = []

    def _fake_run_sync(self, run, catalog):
        seen.append(get_current_user_or_none())
        done.set()

    monkeypatch.setattr(ConfigTestRunner, "_run_sync", _fake_run_sync)
    runner = ConfigTestRunner()
    with as_user("u_alice"):
        runner.start("llm", catalog={"services": {}})

    assert done.wait(timeout=5)
    assert seen and seen[0] is not None and seen[0].id == "u_alice"


def test_user_typed_profile_is_usable_without_any_grant(as_user, monkeypatch, no_grants):
    monkeypatch.setattr(model_access, "admin_catalog", lambda: {"services": {}})
    _write_owner_catalog(as_user, "u_alice", {"llm": {"profiles": [_personal_llm_profile()]}})

    with as_user("u_alice"):
        rows = model_access.redacted_model_access()["llm"]
        assert [(r["model_id"], r["source"], r["available"]) for r in rows] == [
            ("m-own", "personal", True)
        ]
        assert model_access.has_capability_access("llm") is True
        assert model_access.apply_allowed_llm_selection(
            {"profile_id": PERSONAL_PROFILE, "model_id": "m-own"}
        ) == {"profile_id": PERSONAL_PROFILE, "model_id": "m-own"}


def test_admin_grants_never_apply(as_user, admin_grant):
    """完全独立(强制): the option list and selection validation see only the
    user's own catalog — a grant is not a fallback."""
    _write_owner_catalog(as_user, "u_alice", {"llm": {"profiles": [_personal_llm_profile()]}})

    with as_user("u_alice"):
        rows = model_access.redacted_model_access()["llm"]
        assert [(r["model_id"], r["source"]) for r in rows] == [("m-own", "personal")]
        with pytest.raises(PermissionError):
            model_access.apply_allowed_llm_selection(
                {"profile_id": ADMIN_PROFILE, "model_id": "m-team"}
            )


def test_allowed_llm_options_active_default_comes_from_own_catalog(as_user, admin_grant):
    services = {
        "llm": {
            "profiles": [_personal_llm_profile()],
            "active_profile_id": PERSONAL_PROFILE,
            "active_model_id": "m-own",
        }
    }
    _write_owner_catalog(as_user, "u_alice", services)

    with as_user("u_alice"):
        payload = model_access.allowed_llm_options()
        assert payload["active"] == {"profile_id": PERSONAL_PROFILE, "model_id": "m-own"}
        assert [(o["model_id"], o["source"]) for o in payload["options"]] == [
            ("m-own", "personal")
        ]


def test_embedding_resolution_uses_own_catalog(as_user, mu_isolated_root):
    services = {
        "embedding": {
            "profiles": [
                {
                    "id": EMBEDDING_PROFILE,
                    "name": "My embeddings",
                    "binding": "openai",
                    "api_key": "sk-personal",
                    "base_url": "https://api.example.com/v1",
                    "models": [
                        {
                            "id": "e-own",
                            "name": "My embedding",
                            "model": "text-embedding-3-small",
                        }
                    ],
                }
            ],
            "active_profile_id": EMBEDDING_PROFILE,
            "active_model_id": "e-own",
        }
    }
    _write_owner_catalog(as_user, "u_alice", services)

    with as_user("u_alice"):
        resolved = provider_runtime.resolve_embedding_runtime_config()
        assert resolved.model == "text-embedding-3-small"
        assert resolved.api_key == "sk-personal"


def test_unconfigured_service_raises_temporary_settings_guidance(as_user, mu_isolated_root):
    with as_user("u_alice"):
        with pytest.raises(ValueError, match="Temporary Settings"):
            provider_runtime.resolve_embedding_runtime_config()
        with pytest.raises(ValueError, match="Temporary Settings"):
            provider_runtime.resolve_llm_runtime_config()


def test_guidance_is_silent_for_administrators(as_user, monkeypatch):
    with as_user("root", role="admin"):
        with pytest.raises(ValueError, match="Settings > Catalog"):
            provider_runtime.resolve_embedding_runtime_config(
                catalog={"services": {"embedding": {"profiles": []}}}
            )
    assert personal_models.personal_mode_unconfigured_error("chat") is None


# ── Seeding ─────────────────────────────────────────────────────────────────

ADMIN_SEED = {
    "version": 1,
    "connections": [
        {
            "id": "conn-1",
            "provider": "openai",
            "name": "OpenAI",
            "api_key": "sk-admin-secret",
            "base_url": "https://api.openai.com/v1",
        }
    ],
    "services": {
        "llm": {
            "active_profile_id": ADMIN_PROFILE,
            "active_model_id": "m-team",
            "profiles": [
                {
                    "id": ADMIN_PROFILE,
                    "name": "Team key",
                    "binding": "openai",
                    "api_key": "sk-admin-secret",
                    "base_url": "https://api.openai.com/v1",
                    "extra_headers": {"X-Admin": "yes"},
                    "models": [{"id": "m-team", "name": "Team model", "model": "gpt-4o"}],
                },
                {
                    "id": "llm-profile-someones-codex",
                    "name": "A personal Codex login",
                    "binding": "openai_codex",
                    "owner_bound": True,
                    "api_key": "",
                    "models": [{"id": "m-codex", "name": "codex", "model": "gpt-5"}],
                },
            ],
        },
        "embedding": {
            "profiles": [
                {
                    "id": "embedding-profile-admin",
                    "name": "Admin embeddings",
                    "binding": "openai",
                    "api_key": "sk-admin-embed",
                    "base_url": "https://api.openai.com/v1",
                    "models": [
                        {"id": "e-team", "name": "emb", "model": "text-embedding-3-small"}
                    ],
                }
            ]
        },
    },
}


def test_first_open_seeds_from_admin_catalog_without_secrets(as_user, mu_isolated_root):
    _write_admin_catalog(as_user, ADMIN_SEED)

    with as_user("u_alice"):
        payload = asyncio.run(settings_router.get_personal_catalog())
        catalog = payload["catalog"]
        # Providers, URLs, models and the active selection carried over…
        profile = next(
            p for p in catalog["services"]["llm"]["profiles"] if p["id"] == ADMIN_PROFILE
        )
        assert profile["base_url"] == "https://api.openai.com/v1"
        assert [m["model"] for m in profile["models"]] == ["gpt-4o"]
        assert catalog["services"]["llm"]["active_profile_id"] == ADMIN_PROFILE
        # …but no credential did: the mask round-trips to an EMPTY stored value.
        stored = json.loads(personal_models.owner_catalog_service().path.read_text("utf-8"))
        stored_profile = next(
            p for p in stored["services"]["llm"]["profiles"] if p["id"] == ADMIN_PROFILE
        )
        assert stored_profile["api_key"] == ""
        assert stored_profile.get("extra_headers") in ({}, None)
        assert stored["connections"][0]["api_key"] == ""
        # Someone else's personal OAuth login is never seeded.
        assert all(
            p["id"] != "llm-profile-someones-codex"
            for p in stored["services"]["llm"]["profiles"]
        )
        # Embedding carried over too — every service follows the same rule.
        assert stored["services"]["embedding"]["profiles"][0]["api_key"] == ""


def test_first_resolution_contact_seeds_through_the_seam(as_user, mu_isolated_root):
    """Not just the settings page: ANY first touch of the personal catalog —
    an options request, a KB page load — must seed it, because ``load()``
    would otherwise write a bare default file that blocks seeding forever."""
    _write_admin_catalog(as_user, ADMIN_SEED)

    with as_user("u_alice"):
        payload = model_access.allowed_llm_options()
        assert [(o["profile_id"], o["model_id"]) for o in payload["options"]] == [
            (ADMIN_PROFILE, "m-team")
        ]
        stored = json.loads(personal_models.owner_catalog_service().path.read_text("utf-8"))
        assert stored["services"]["llm"]["profiles"][0]["api_key"] == ""


def test_seed_does_not_overwrite_an_existing_personal_catalog(as_user, mu_isolated_root):
    _write_admin_catalog(as_user, ADMIN_SEED)
    _write_owner_catalog(as_user, "u_alice", {"llm": {"profiles": [_personal_llm_profile()]}})

    with as_user("u_alice"):
        assert personal_models.seed_personal_catalog_from_admin() is False
        payload = asyncio.run(settings_router.get_personal_catalog())
        ids = [p["id"] for p in payload["catalog"]["services"]["llm"]["profiles"]]
        assert ids == [PERSONAL_PROFILE]


def test_reseed_replaces_the_personal_catalog(as_user, mu_isolated_root):
    _write_admin_catalog(as_user, ADMIN_SEED)
    _write_owner_catalog(as_user, "u_alice", {"llm": {"profiles": [_personal_llm_profile()]}})

    with as_user("u_alice"):
        payload = asyncio.run(settings_router.reseed_personal_catalog())
        ids = [p["id"] for p in payload["catalog"]["services"]["llm"]["profiles"]]
        assert ids == [ADMIN_PROFILE]


# ── Endpoint access rules ────────────────────────────────────────────────────


def test_personal_endpoints_refuse_admin(as_user, mu_isolated_root):
    with as_user("root", role="admin"):
        with pytest.raises(HTTPException) as exc:
            settings_router._require_personal_settings_actor()
        assert exc.value.status_code == 403


def test_personal_endpoints_refuse_partners(as_user, mu_isolated_root):
    with as_user("partner_abc123"):
        with pytest.raises(HTTPException) as exc:
            settings_router._require_personal_settings_actor()
        assert exc.value.status_code == 403


@pytest.mark.real_llm_resolver
def test_personal_catalog_save_drops_the_callers_cached_llm_config(
    as_user, mu_isolated_root
):
    """A personal save must invalidate the caller's resolved-config cache.

    Regression: personal catalog writes never dropped the per-user
    ``_LLM_CONFIG_CACHE`` bucket, so an account kept running on the key it
    resolved before the save — surfacing as a provider 401 long after the
    settings probe (which tests the form value, not the cache) had passed.
    """
    from deeptutor.services.llm import config as llm_config_module

    _write_owner_catalog(
        as_user,
        "u_alice",
        {
            "llm": {
                "active_profile_id": PERSONAL_PROFILE,
                "active_model_id": "m-own",
                "profiles": [_personal_llm_profile()],
            }
        },
    )

    try:
        with as_user("u_alice"):
            assert llm_config_module.get_llm_config().get_api_key() == "sk-personal"
            assert "user:u_alice" in llm_config_module._LLM_CONFIG_CACHE

            listed = asyncio.run(settings_router.get_personal_catalog())
            catalog = listed["catalog"]
            catalog["services"]["llm"]["profiles"][0]["api_key"] = "sk-renewed"
            asyncio.run(
                settings_router.update_personal_catalog(
                    settings_router.CatalogPayload(catalog=catalog)
                )
            )

            assert "user:u_alice" not in llm_config_module._LLM_CONFIG_CACHE
            assert llm_config_module.get_llm_config().get_api_key() == "sk-renewed"
    finally:
        llm_config_module.clear_llm_config_cache()


def test_personal_catalog_put_round_trips_masked_secret(as_user, mu_isolated_root):
    """A load/edit/save cycle through the endpoints must never turn the mask
    into the stored credential, and must write the user's OWN file only."""
    _write_owner_catalog(as_user, "u_alice", {"llm": {"profiles": [_personal_llm_profile()]}})

    with as_user("u_alice"):
        listed = asyncio.run(settings_router.get_personal_catalog())
        profile = listed["catalog"]["services"]["llm"]["profiles"][0]
        assert profile["api_key"] == "***"

        saved = asyncio.run(
            settings_router.update_personal_catalog(
                settings_router.CatalogPayload(catalog=listed["catalog"])
            )
        )
        stored = json.loads(personal_models.owner_catalog_service().path.read_text("utf-8"))
        stored_profile = stored["services"]["llm"]["profiles"][0]
        assert stored_profile["api_key"] == "sk-personal"
        assert saved["catalog"]["services"]["llm"]["profiles"][0]["api_key"] == "***"


def test_settings_payload_exposes_provider_metadata_without_the_catalog(
    as_user, mu_isolated_root
):
    """The provider dropdowns ordinary users configure from carry no secrets —
    they must reach non-admins too, or their editors render empty."""
    with as_user("u_alice"):
        payload = asyncio.run(settings_router.get_settings())
        assert "catalog" not in payload
        assert payload["providers"]["llm"]
        assert "connection_targets" in payload
        assert "task_kinds" in payload
