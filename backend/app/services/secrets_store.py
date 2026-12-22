"""Encrypted storage for user-supplied API keys (Anthropic, Gemini) and plain app settings.

Fernet key lives in DATA_DIR/secret.key (local disk, never in the DB or OneDrive); ciphertext lives in settings,
so a database restored from OneDrive on another computer needs its keys entered again there.
The plaintext keys are never logged, returned, or put in an error message.
"""
from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken

from app.db import DATA_DIR, connect

ANTHROPIC = "anthropic_api_key"
GEMINI = "gemini_api_key"
_KEY_FILE = DATA_DIR / "secret.key"


def _fernet() -> Fernet:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not _KEY_FILE.exists():
        _KEY_FILE.write_bytes(Fernet.generate_key())
        try:
            os.chmod(_KEY_FILE, 0o600)
        except OSError:
            pass
    return Fernet(_KEY_FILE.read_bytes().strip())


# ---------------------------------------------------------------- plain settings

def get_setting(name: str) -> str | None:
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()
    finally:
        conn.close()
    return row["value"] if row else None


def set_setting(name: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (name, value),
        )
    finally:
        conn.close()


def delete_setting(name: str) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM settings WHERE key=?", (name,))
    finally:
        conn.close()


# ---------------------------------------------------------------- encrypted secrets

def get_secret(name: str) -> str | None:
    token = get_setting(name)
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def set_secret(name: str, value: str) -> None:
    set_setting(name, _fernet().encrypt(value.encode()).decode())


def delete_secret(name: str) -> None:
    delete_setting(name)


def key_hint(key: str) -> str:
    return f"{key[:7]}…{key[-4:]}" if len(key) > 12 else "…"


# ---------------------------------------------------------------- Anthropic key (original API)

def get_api_key() -> str | None:
    return get_secret(ANTHROPIC)


def set_api_key(key: str) -> None:
    set_secret(ANTHROPIC, key)


def delete_api_key() -> None:
    delete_secret(ANTHROPIC)
