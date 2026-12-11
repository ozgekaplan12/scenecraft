"""API key storage in the OS keyring. Keys never touch files or logs."""
from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "scenecraft"


class SecretError(RuntimeError):
    """Keyring is unavailable or refused the operation (message never contains the key)."""


def set_secret(ref: str, value: str) -> None:
    try:
        keyring.set_password(SERVICE, ref, value)
    except KeyringError as exc:
        raise SecretError(f"Keychain unavailable: {type(exc).__name__}") from None


def get_secret(ref: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, ref)
    except KeyringError as exc:
        raise SecretError(f"Keychain unavailable: {type(exc).__name__}") from None


def has_secret(ref: str) -> bool:
    return bool(get_secret(ref))


def delete_secret(ref: str) -> None:
    try:
        keyring.delete_password(SERVICE, ref)
    except PasswordDeleteError:
        pass
    except KeyringError as exc:
        raise SecretError(f"Keychain unavailable: {type(exc).__name__}") from None


def mask(value: str | None) -> str:
    """Masked display form: never reveals more than the last 4 characters."""
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return "•" * 8 + value[-4:]
