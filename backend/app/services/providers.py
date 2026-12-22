"""Which AI provider generates reports: Claude (Anthropic) or Gemini (Google)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import HTTPException

from app.services import claude, gemini, secrets_store

Provider = Literal["claude", "gemini"]
SETTING = "provider"
NAMES = {"claude": "Claude", "gemini": "Gemini"}


def active() -> Provider:
    v = secrets_store.get_setting(SETTING)
    return "gemini" if v == "gemini" else "claude"


def set_active(p: Provider) -> None:
    secrets_store.set_setting(SETTING, p)


async def status(force: bool = False) -> dict[str, Any]:
    c = await claude.status(force=force)
    g = await gemini.status(force=force)
    act = active()
    cur = c if act == "claude" else g
    return {
        "active": act,
        "active_name": NAMES[act],
        "connected": bool(cur.get("connected")),
        "model": claude.MODEL if act == "claude" else g.get("model"),
        "claude": c,
        "gemini": g,
    }


async def require_connected() -> Provider:
    act = active()
    st = await (claude.status() if act == "claude" else gemini.status())
    if not st.get("connected"):
        raise HTTPException(409, f"{NAMES[act]} is not connected. Connect it in Settings first.")
    return act
