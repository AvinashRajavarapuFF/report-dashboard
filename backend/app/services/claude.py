"""Claude client, connection status, report generation and narrative refresh."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anthropic
from anthropic import AsyncAnthropic

from app.models import NarrativeUpdate, ReportSpec
from app.services import secrets_store

MODEL = "claude-opus-5-5"
MAX_TOKENS = 64000
MAX_INPUT_TOKENS = 700_000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = (Path(__file__).resolve().parent.parent / "prompts" / "report_system.md").read_text(encoding="utf-8")
SYSTEM = [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]

# Structured outputs: the SDK turns the Pydantic models into API-compatible JSON schemas.
# Passed via output_config.format (with effort) and parsed by us after checking stop_reason,
# so a truncated or refused response never raises mid-stream.
REPORT_FORMAT = {"type": "json_schema", "schema": anthropic.transform_schema(ReportSpec)}
NARRATIVE_FORMAT = {"type": "json_schema", "schema": anthropic.transform_schema(NarrativeUpdate)}

_clients: dict[str, AsyncAnthropic] = {}
_status_cache: dict[str, Any] = {}
STATUS_TTL = 300.0

# Tests replace this to inject a mock transport.
client_factory: Callable[[str | None], AsyncAnthropic] = (
    lambda key: AsyncAnthropic(api_key=key) if key else AsyncAnthropic()
)


class GenerationError(Exception):
    """A user-facing failure message (no secrets, no raw payloads)."""


def get_client() -> AsyncAnthropic:
    """Stored key if the user connected one, else server credentials
    (ANTHROPIC_API_KEY or an `ant auth login` profile on this machine)."""
    key = secrets_store.get_api_key()
    cache_key = f"key:{hash(key)}" if key else "__server__"
    if cache_key not in _clients:
        _clients[cache_key] = client_factory(key)
    return _clients[cache_key]


def evict_clients() -> None:
    _clients.clear()
    _status_cache.clear()


async def check_connection(client: AsyncAnthropic) -> bool:
    try:
        await client.models.retrieve(MODEL)
        return True
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError):
        return False


async def status(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _status_cache and now - _status_cache["_at"] < STATUS_TTL:
        return {k: v for k, v in _status_cache.items() if k != "_at"}
    if force:
        # pick up credentials created since the client was built (e.g. `ant auth login` just now)
        _clients.pop("__server__", None)
    key = secrets_store.get_api_key()
    result: dict[str, Any] = {"connected": False, "source": None, "key_hint": None}
    try:
        client = get_client()
        ok = await check_connection(client)
        if ok:
            result = {
                "connected": True,
                "source": "api_key" if key else "server",
                "key_hint": secrets_store.key_hint(key) if key else None,
            }
        elif key:
            result["key_hint"] = secrets_store.key_hint(key)
            result["error"] = "The stored API key was rejected."
    except anthropic.APIConnectionError:
        result["error"] = "Could not reach the Claude API."
    except Exception:  # no credentials at all, or misconfigured env: "not connected"
        pass
    if not result["connected"]:
        _clients.pop("__server__", None)  # rebuild next time instead of reusing a credential-less client
    result["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    _status_cache.clear()
    _status_cache.update(result, _at=now)
    return result


async def connect_with_key(api_key: str) -> dict[str, Any]:
    api_key = api_key.strip()
    if not api_key:
        raise GenerationError("Enter an API key.")
    client = client_factory(api_key)
    try:
        ok = await check_connection(client)
    except anthropic.APIConnectionError:
        raise GenerationError("Could not reach the Claude API to check the key.") from None
    except anthropic.APIStatusError as e:
        raise GenerationError(f"Claude API error while checking the key ({e.status_code}).") from None
    finally:
        await client.close()
    if not ok:
        raise GenerationError("That API key was rejected by the Claude API.")
    secrets_store.set_api_key(api_key)
    evict_clients()
    return {"connected": True, "source": "api_key", "key_hint": secrets_store.key_hint(api_key)}


def disconnect() -> None:
    secrets_store.delete_api_key()
    evict_clients()


async def count_input_tokens(client: AsyncAnthropic, messages: list[dict]) -> int:
    res = await client.messages.count_tokens(model=MODEL, system=SYSTEM, messages=messages)
    return res.input_tokens


async def stream_structured(
    client: AsyncAnthropic,
    messages: list[dict],
    fmt: dict,
    effort: str,
    on_progress: Callable[[int], Awaitable[None]] | None = None,
):
    """One streamed call with structured output + server-side refusal fallback."""
    async with client.beta.messages.stream(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM,
        messages=messages,
        output_config={"effort": effort, "format": fmt},
        betas=[FALLBACK_BETA],
        fallbacks="default",
    ) as stream:
        chars = 0
        async for text in stream.text_stream:  # JSON deltas; thinking happens first, silently
            chars += len(text)
            if on_progress:
                await on_progress(chars)
        return await stream.get_final_message()


def final_text(msg) -> str:
    return "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")


def check_stop(msg) -> None:
    if msg.stop_reason == "refusal":
        raise GenerationError("Claude declined this request.")
    if msg.stop_reason == "max_tokens":
        raise GenerationError(
            "The report was too large to generate. Narrow the requirement or aggregate the data first."
        )


def brief_text(title: str, requirement: str, names: list[str], extra: str | None) -> str:
    return (
        f"TITLE: {title}\n\n"
        f"REQUIREMENT:\n{requirement}\n\n"
        f"ATTACHMENTS: {', '.join(names) if names else '(none)'}\n"
        + (f"\nEXTRA INSTRUCTION:\n{extra}\n" if extra else "")
        + "\nBuild the ReportSpec."
    )


def repair_text(errors: list[dict[str, str]]) -> str:
    lines = "\n".join(f"- {e['path']}: {e['message']}" for e in errors[:100])
    return (
        "The ReportSpec failed validation. Fix exactly these problems and return the full corrected "
        f"ReportSpec. Do not change anything else.\n{lines}"
    )


def narrative_prompt(spec: dict, values: dict[str, str]) -> str:
    metric_lines = "\n".join(f"{m['id']}: {values.get(m['id'], '(not computed)')}" for m in spec["metrics"])
    params = " ".join(f"{p['id']}={p['value']}" for p in spec["parameters"])
    texts = "\n".join(
        f"{w['id']}: {w['markdown']}"
        for s in spec["sections"]
        for w in s["widgets"]
        if w["type"] == "text" and w.get("markdown") is not None
    )
    return (
        "The user edited values in this dashboard. Current computed values:\n"
        f"{metric_lines}\nParameters: {params}\n\n"
        f"Current text widgets (id: markdown):\n{texts}\n\n"
        "Rewrite only the text widgets so the prose matches the current numbers. Keep placeholders for "
        "every figure, keep the same widgets and ids, same length or shorter."
    )


async def refresh_narrative(spec: dict, values: dict[str, str]) -> NarrativeUpdate:
    client = get_client()
    messages = [{"role": "user", "content": narrative_prompt(spec, values)}]
    msg = await stream_structured(client, messages, NARRATIVE_FORMAT, effort="low")
    check_stop(msg)
    return NarrativeUpdate.model_validate_json(final_text(msg))
