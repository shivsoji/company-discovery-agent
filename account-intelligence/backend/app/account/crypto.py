"""Field encryption and matching hashes for contact data (§4.1 MUST).

  email, phone  -> Fernet (AES-128-CBC + HMAC-SHA256) ciphertext at rest
  email         -> HMAC-SHA256 hash (keyed) for matching, suppression and DSAR lookups
Only masked forms ever leave the service in clear.
"""
from __future__ import annotations

import hashlib
import hmac

from cryptography.fernet import Fernet

from .settings import get_keys


def _fernet() -> Fernet:
    return Fernet(get_keys()[0].encode())


def encrypt(value: str | None) -> str | None:
    return _fernet().encrypt(value.encode()).decode() if value else None


def decrypt(token: str | None) -> str | None:
    return _fernet().decrypt(token.encode()).decode() if token else None


def normalise_email(email: str) -> str:
    return email.strip().lower()


def email_hash(email: str) -> str:
    key = get_keys()[1].encode()
    return hmac.new(key, normalise_email(email).encode(), hashlib.sha256).hexdigest()


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = [c for c in phone if c.isdigit()]
    return "*** *** " + "".join(digits[-4:]) if len(digits) >= 4 else "***"
