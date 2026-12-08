"""Owner-bound LLM profiles an ordinary user signed in for themselves.

An owner-bound profile — an OpenAI Codex OAuth login, today — authenticates
one *person's* subscription rather than a billable team key, so it is never
lent to another account through grants (see
:func:`~deeptutor.multi_user.model_access.is_owner_bound`). Before this
module that left ordinary users with no path to Codex at all: they could
not be granted the administrator's profile (correctly withheld) and could
not sign in for themselves either, because the OAuth endpoints were
admin-only (#781).

The rule that makes per-user sign-in safe is *where the profile lives*: an
ordinary user's Codex profile is written to that user's OWN catalog
(``data/users/<uid>/settings/model_catalog.json``), never into the shared
admin catalog. Nothing an ordinary user does can therefore appear in the
administrator's model list, in another user's options, or in the grant
editor. The profile is merged into the catalog the runtime resolves against
per request instead — which is safe because a managed Codex profile carries
no secret at all (``api_key`` is empty; the token is read from the owner's
credential store at call time by
:class:`~deeptutor.services.llm.provider_core.openai_codex_provider.OpenAICodexProvider`).

Ownership resolution is shared with the credential store via
:func:`~deeptutor.multi_user.paths.get_owner_path_service`, so a profile and
the token that authorizes it can never be resolved to different accounts —
and a partner turn keeps inheriting the login of the human who owns it.

Personal mode ("Temporary Settings" in the web UI) builds on the same
ownership rule — and it is not optional: every ordinary account resolves
models from its OWN catalog file, never the shared admin one
(:func:`personal_mode_enabled` is simply "not an administrator"). To keep
the first run useful, the personal catalog is seeded from the shared
catalog with every secret stripped (see
:func:`seed_personal_catalog_from_admin`): the user inherits the platform's
providers, endpoints, and model lists, and only has to type their own API
keys. While the switch is on,
:func:`~deeptutor.services.config.model_catalog.get_model_catalog_service`
resolves that file instead of the shared admin catalog, so every model
request the account makes — foreground turn or background indexing job —
runs on the user's own keys.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from deeptutor.services.config.model_catalog import (
    ModelCatalogService,
    _is_secret_field,
)

from .paths import get_admin_path_service, get_owner_path_service

_CODEX_MANAGED_BY = "openai_codex_oauth"


def _codex_profile_is_current(profile: dict[str, Any]) -> bool:
    try:
        from deeptutor.services.codex_auth import get_codex_oauth_service

        return get_codex_oauth_service().profile_matches_current_account(profile)
    except Exception:
        return False


def owner_catalog_service() -> ModelCatalogService:
    """Model catalog of the account that owns the current scope.

    For an administrator — and for any scope with no request context, i.e.
    CLI runs and background jobs — this is the shared deployment catalog, so
    administrator behaviour is exactly what it was. For an ordinary user it
    is their own file; for a partner, its owner's.
    """
    return ModelCatalogService.get_instance(
        get_owner_path_service().get_settings_file("model_catalog")
    )


def personal_mode_enabled() -> bool:
    """Whether the current account resolves models from its own catalog.

    Personal mode is the standing rule for ordinary accounts, not a switch:
    an administrator edits the shared catalog directly, and a scope with no
    request context (CLI runs) has nobody's personal settings to apply.
    """
    from .context import get_current_user_or_none

    user = get_current_user_or_none()
    return user is not None and not user.is_admin


def _strip_profile_secrets(entry: dict[str, Any]) -> dict[str, Any]:
    """Copy a profile/connection with every credential field blanked.

    Mirrors the redaction rules in ``model_catalog``: ``extra_headers`` and
    any field whose name hints at a secret are credentials, so a seeded copy
    must never carry the administrator's values into a user's file.
    """
    seeded = deepcopy(entry)
    for key in list(seeded):
        if key == "extra_headers" or _is_secret_field(key):
            value = seeded[key]
            if isinstance(value, dict):
                seeded[key] = {}
            elif isinstance(value, list):
                seeded[key] = []
            else:
                seeded[key] = ""
    return seeded


def seed_personal_catalog_from_admin(*, force: bool = False) -> bool:
    """Seed the owner's catalog from the shared one, minus all secrets.

    The default a regular user starts from: the platform's providers, base
    URLs, model lists, and active selections, with every API key blank — so
    the only thing between them and a working setup is their own key.
    Owner-bound profiles (someone's personal OAuth login) are never seeded:
    they authenticate one specific person and mean nothing to anyone else.

    Returns True when a file was written. Without ``force`` an existing
    personal catalog is left untouched.
    """
    from .context import get_current_user
    from .model_access import is_owner_bound

    user = get_current_user()
    if user.is_admin:
        raise PermissionError("Administrators manage the shared model catalog directly.")
    service = owner_catalog_service()
    if service.path.exists() and not force:
        return False
    admin = ModelCatalogService(
        path=get_admin_path_service().get_settings_file("model_catalog")
    ).load()
    seeded: dict[str, Any] = {"version": admin.get("version", 1)}
    seeded["connections"] = [
        _strip_profile_secrets(connection)
        for connection in admin.get("connections", []) or []
        if isinstance(connection, dict)
    ]
    services: dict[str, Any] = {}
    for name, service_cfg in (admin.get("services", {}) or {}).items():
        if not isinstance(service_cfg, dict):
            continue
        copied = deepcopy(service_cfg)
        copied["profiles"] = [
            _strip_profile_secrets(profile)
            for profile in service_cfg.get("profiles", []) or []
            if isinstance(profile, dict) and not is_owner_bound(profile)
        ]
        services[name] = copied
    seeded["services"] = services
    service.save(seeded)
    return True


def owner_catalog_ready() -> ModelCatalogService:
    """The owner's catalog service, seeded from the shared catalog on first contact.

    ``ModelCatalogService.load()`` writes a bare default catalog when the file
    is absent — and an existing file is never seeded — so every path that may
    be an account's FIRST touch of its personal catalog (resolution seam,
    options lists, the settings page) must go through here instead of calling
    ``owner_catalog_service()`` and ``load()`` directly. Seeding failure is
    swallowed: the default catalog still applies.
    """
    service = owner_catalog_service()
    if not service.path.exists():
        try:
            seed_personal_catalog_from_admin()
        except Exception:
            pass
    return service


def personal_mode_unconfigured_error(service_label: str) -> str | None:
    """Error text when the user's own catalog lacks a needed model.

    Returns ``None`` for administrators (their errors point at the shared
    settings they manage). Ordinary accounts always resolve their own
    catalog, so the actionable fix is in their Temporary Settings.
    """
    if not personal_mode_enabled():
        return None
    return (
        f"No active {service_label} model is configured in your Temporary "
        "Settings. Add one in Settings > Temporary Settings — your account "
        "uses its own model configuration."
    )


def _personal_catalog_profiles() -> list[dict[str, Any]]:
    """LLM profiles from the owner's own catalog that are theirs to use.

    Empty for an administrator: their profiles already live in the shared
    catalog they manage, and overlaying them would duplicate every model in
    their own option list. For an ordinary account this is every LLM profile
    in their own catalog — the whole universe the runtime resolves for them,
    so the grant layer must treat them as assigned.
    """
    from .context import get_current_user_or_none

    user = get_current_user_or_none()
    if user is None or user.is_admin:
        return []
    service = owner_catalog_service()
    # Checked rather than loaded blind: ``load()`` writes a default catalog
    # when the file is absent, and a user who never opened their Temporary
    # Settings should not get a settings file created on every options request.
    if not service.path.exists():
        return []
    profiles = service.load().get("services", {}).get("llm", {}).get("profiles", []) or []
    return [
        profile
        for profile in profiles
        if isinstance(profile, dict)
        and (profile.get("managed_by") != _CODEX_MANAGED_BY or _codex_profile_is_current(profile))
    ]


def personal_llm_rows() -> list[dict[str, Any]]:
    """Personal models in the row shape ``redacted_model_access`` returns.

    ``source="personal"`` is what tells the frontend these came from the
    user's own sign-in rather than an administrator's grant, so it can offer
    them a connect/disconnect card instead of a read-only assignment.
    """
    rows: list[dict[str, Any]] = []
    for profile in _personal_catalog_profiles():
        profile_id = str(profile.get("id") or "")
        for model in profile.get("models", []) or []:
            if not isinstance(model, dict):
                continue
            model_id = str(model.get("id") or "")
            if not model_id:
                continue
            rows.append(
                {
                    "profile_id": profile_id,
                    "model_id": model_id,
                    "name": model.get("name") or model_id,
                    "model": model.get("model") or "",
                    "provider": profile.get("binding") or "",
                    "reasoning_effort": model.get("reasoning_effort"),
                    "supported_reasoning_efforts": model.get("codex_supported_reasoning_levels"),
                    "source": "personal",
                    "available": True,
                }
            )
    return rows


def merge_personal_llm_profiles(catalog: dict[str, Any]) -> dict[str, Any]:
    """``catalog`` plus the current owner's personal LLM profiles.

    Used on the resolution path so a personal selection resolves to a real
    profile: the runtime otherwise looks the selection up in the shared
    catalog, where a per-user profile deliberately does not exist. Returns
    the input untouched when there is nothing to add, and never mutates it.

    A personal profile *replaces* a shared one of the same id rather than
    being skipped. Managed profile ids are per-provider constants, so an
    administrator who also signed in to Codex holds a profile under the same
    id — and that one lists the administrator's models, which the user's plan
    may not include. The owner's own profile is the authority inside their
    own scope; the token is resolved per owner regardless.
    """
    personal = _personal_catalog_profiles()
    if not personal:
        return catalog
    personal_ids = {str(profile.get("id") or "") for profile in personal}
    merged = dict(catalog)
    services = dict(merged.get("services") or {})
    llm = dict(services.get("llm") or {})
    shared = [
        profile
        for profile in llm.get("profiles") or []
        if not (isinstance(profile, dict) and str(profile.get("id") or "") in personal_ids)
    ]
    llm["profiles"] = shared + personal
    services["llm"] = llm
    merged["services"] = services
    return merged


__all__ = [
    "merge_personal_llm_profiles",
    "owner_catalog_ready",
    "owner_catalog_service",
    "personal_llm_rows",
    "personal_mode_enabled",
    "personal_mode_unconfigured_error",
    "seed_personal_catalog_from_admin",
]
