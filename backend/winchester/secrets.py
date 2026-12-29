"""Secrets live in the macOS Keychain. They never touch SQLite, logs or API responses."""
from __future__ import annotations

import os
import re

import keyring

SERVICE = "winchester"
_memory: dict[str, str] | None = None  # set by tests


def use_memory_store() -> dict[str, str]:
    global _memory
    _memory = {}
    return _memory


def get(name: str) -> str | None:
    if _memory is not None:
        return _memory.get(name)
    try:
        return keyring.get_password(SERVICE, name) or os.environ.get(_env_name(name))
    except keyring.errors.KeyringError:
        return os.environ.get(_env_name(name))


def put(name: str, value: str) -> None:
    if _memory is not None:
        _memory[name] = value
        return
    keyring.set_password(SERVICE, name, value)


def delete(name: str) -> None:
    if _memory is not None:
        _memory.pop(name, None)
        return
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        pass


def has(name: str) -> bool:
    return bool(get(name))


def _env_name(name: str) -> str:
    return {"provider:anthropic": "ANTHROPIC_API_KEY"}.get(name, "WINCHESTER_SECRET_" + re.sub(r"\W", "_", name).upper())


_PATTERNS = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16}"
    r"|(?i:bearer)\s+[A-Za-z0-9._\-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
_KEYS = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|authorization)")


def redact(value):
    """Scrub credential-looking strings before anything is persisted or logged."""
    if isinstance(value, str):
        return _PATTERNS.sub("[redacted]", value)
    if isinstance(value, dict):
        return {k: "[redacted]" if _KEYS.search(str(k)) and isinstance(v, str) and v else redact(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value
