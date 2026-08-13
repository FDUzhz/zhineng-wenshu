"""Field-level protection for internal analysis source identifiers."""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

from core.settings import get_settings


_PREFIX = "enc:v1:"


def _key_material() -> bytes:
    settings = get_settings()
    secret = settings.analysis_metadata_encryption_key or settings.jwt_secret_key
    return hashlib.sha256(secret.encode("utf-8")).digest()


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_key_material()))


def encrypt_physical_name(value: str | None) -> str | None:
    if not value:
        return None
    if value.startswith(_PREFIX):
        return value
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return f"{_PREFIX}{token}"


def decrypt_physical_name(value: str | None) -> str | None:
    if not value:
        return None
    if not value.startswith(_PREFIX):
        return value
    try:
        return _fernet().decrypt(value[len(_PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError):
        return None


def source_storage_key(run_id: str, physical_name: str) -> str:
    """Return a stable non-reversible key for uniqueness/lookups within a run."""
    normalized = physical_name.strip().casefold().encode("utf-8")
    digest = hmac.new(_key_material(), run_id.encode("utf-8") + b"\0" + normalized, hashlib.sha256)
    return f"src:v1:{digest.hexdigest()}"
