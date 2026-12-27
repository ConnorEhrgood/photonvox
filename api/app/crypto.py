"""Secrets at rest (ARCHITECTURE §15): Fernet, keyed by SECRETS_KEY. A secret is encrypted before it reaches the database and decrypted only where
it is used (the worker, talking to an engine). Values are never logged or returned by the API."""
from __future__ import annotations

import hashlib
import hmac
from typing import List

from cryptography.fernet import Fernet, MultiFernet

from app.config import settings


def _keys() -> List[str]:
    keys = [k.strip() for k in settings.secrets_key.split(",") if k.strip()]
    if not keys:
        raise RuntimeError("SECRETS_KEY is not set")
    return keys


def _box() -> MultiFernet:
    return MultiFernet([Fernet(k.encode()) for k in _keys()])


def seal(value: str) -> str:
    return _box().encrypt(value.encode()).decode()


def unseal(token: str) -> str:
    return _box().decrypt(token.encode()).decode()


def seal_bytes(value: bytes) -> bytes:
    """A file at rest (a customer's signed letter), sealed as a secret is."""
    return _box().encrypt(value)


def unseal_bytes(token: bytes) -> bytes:
    return _box().decrypt(token)


def mac(value: str, purpose: str) -> str:
    """A keyed hash (HMAC-SHA256, 64 hex characters) of a value, under a key derived from SECRETS_KEY (its newest) and the purpose. For recording that a
    password was set without keeping something an attacker with only the database could guess against offline (an unkeyed hash of a person's password
    could be). The same value and purpose always give the same answer while the key is the same."""
    key = hashlib.sha256(f"photonvox:mac:{purpose}:{_keys()[0]}".encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()
