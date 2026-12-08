"""Secret vault for web-automation test accounts (E2).

Test-account passwords and cached login states (Playwright ``storageState``
JSON — cookies + localStorage, i.e. bearer-equivalent) are encrypted at rest
with Fernet (AES-128-CBC + HMAC-SHA256). The key lives next to the per-user
database (``<user_root>/webauto/.vault.key``, mode 0600) and is generated on
first use.

Rules:
* the API never returns plaintext (only ``has_secret`` / ``has_state``);
* plaintext reaches exactly one consumer — the execution sandbox, through
  environment variables / a 0600 temp file that is deleted after the run;
* the LLM never sees secrets: prompts only mention ``E2E_USERNAME`` /
  ``E2E_PASSWORD`` variable names.
"""

from __future__ import annotations

import os
from pathlib import Path
import threading

from cryptography.fernet import Fernet, InvalidToken

_lock = threading.Lock()
_cache: dict[Path, Fernet] = {}


def _key_path(root: Path) -> Path:
    return Path(root) / ".vault.key"


def get_fernet(root: Path) -> Fernet:
    """Fernet for the given webauto root (``<user_root>/webauto``)."""
    path = _key_path(root)
    with _lock:
        cached = _cache.get(path)
        if cached is not None:
            return cached
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            key = path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            # O_EXCL + 0600: never world-readable, never clobber a racing writer.
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(key)
        fernet = Fernet(key)
        _cache[path] = fernet
        return fernet


def encrypt(root: Path, plaintext: str) -> str:
    if not plaintext:
        return ""
    return get_fernet(root).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(root: Path, token: str) -> str:
    """Decrypt; returns "" for empty / undecryptable tokens (rotated key)."""
    if not token:
        return ""
    try:
        return get_fernet(root).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def mask(text: str, *secrets: str) -> str:
    """Redact secret values from logs / reports before they are persisted."""
    out = text or ""
    for secret in secrets:
        if secret and len(secret) >= 3:
            out = out.replace(secret, "******")
    return out


__all__ = ["decrypt", "encrypt", "get_fernet", "mask"]
