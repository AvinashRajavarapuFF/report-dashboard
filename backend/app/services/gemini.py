"""Gemini (Google Gen AI SDK) as a second report provider.

Same contract as the Claude path: the same system prompt (prompts/report_system.md), the same brief,
JSON-schema-constrained output, then the same semantic validation and one repair round in jobs.py.
The user's Gemini API key is stored encrypted (secrets_store.GEMINI) and never returned or logged.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import errors as gerrors
from google.genai import types

from app.models import NarrativeUpdate, ReportSpec
from app.services import secrets_store
from app.services.claude import SYSTEM_PROMPT, GenerationError

MODEL_SETTING = "gemini_model"
MAX_OUTPUT_TOKENS = 65536
TIMEOUT_MS = 10 * 60 * 1000
STATUS_TTL = 300.0

def _gemini_schema(node: Any) -> Any:
    """Pydantic JSON schema -> a form Gemini honours: `const` becomes a one-value `enum`
    (Gemini ignored const and wrote schema_version "1.0" instead of "1")."""
    if isinstance(node, dict):
        out = {k: _gemini_schema(v) for k, v in node.items() if k != "const"}
        if "const" in node:
            out["enum"] = [node["const"]]
            out.setdefault("type", "string" if isinstance(node["const"], str) else out.get("type"))
        return out
    if isinstance(node, list):
        return [_gemini_schema(v) for v in node]
    return node


REPORT_SCHEMA = _gemini_schema(ReportSpec.model_json_schema())
NARRATIVE_SCHEMA = _gemini_schema(NarrativeUpdate.model_json_schema())

DECLINED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR", "LANGUAGE"}

# Tests replace this to inject a fake client.
client_factory: Callable[[str], Any] = lambda key: genai.Client(
    api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))

_clients: dict[str, Any] = {}
_status_cache: dict[str, Any] = {}
_models_cache: dict[str, list[dict[str, Any]]] = {}
_schema_unsupported: set[str] = set()      # models that rejected response_json_schema
_unavailable: set[str] = set()             # listed by Google but 404 for this key ("no longer available")
_usable: set[str] = set()                  # probed OK in this process
SUGGEST_RE = re.compile(r"use models/([\w.\-]+)")


# ---------------------------------------------------------------- client + models

def get_client():
    key = secrets_store.get_secret(secrets_store.GEMINI)
    if not key:
        raise GenerationError("Gemini is not connected. Add a Gemini API key in Settings.")
    ck = str(hash(key))
    if ck not in _clients:
        _clients.clear()
        _clients[ck] = client_factory(key)
    return _clients[ck]


def evict() -> None:
    _clients.clear()
    _status_cache.clear()
    _models_cache.clear()
    _unavailable.clear()
    _usable.clear()
    _suggested.clear()
    secrets_store.delete_setting(UNAVAILABLE_SETTING)


_EXCLUDE = re.compile(r"embedding|image|imagen|tts|audio|live|veo|aqa|robotics|computer-use|native", re.I)


def _rank(name: str) -> tuple:
    """Newest version first, pro before flash before lite, stable before preview/exp."""
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    ver = float(m.group(1)) if m else 0.0
    tier = 0 if "pro" in name else 1 if "flash" in name and "lite" not in name else 2
    unstable = 1 if re.search(r"preview|exp|latest", name) else 0
    return (-ver, tier, unstable, name)


async def list_models(client) -> list[dict[str, Any]]:
    """Text models this key can call with generateContent, best first."""
    out: list[dict[str, Any]] = []
    pager = await client.aio.models.list(config={"page_size": 200})
    async for m in pager:
        name = (m.name or "").removeprefix("models/")
        actions = m.supported_actions or []
        if not name.startswith("gemini") or "generateContent" not in actions or _EXCLUDE.search(name):
            continue
        out.append({"id": name, "label": m.display_name or name,
                    "input_token_limit": m.input_token_limit, "output_token_limit": m.output_token_limit})
    out.sort(key=lambda d: _rank(d["id"]))
    return out


async def models(force: bool = False) -> list[dict[str, Any]]:
    if force or "list" not in _models_cache:
        _models_cache["list"] = await list_models(get_client())
    return _models_cache["list"]


def current_model() -> str | None:
    return secrets_store.get_setting(MODEL_SETTING)


def _api_message(e: gerrors.APIError) -> str:
    msg = (getattr(e, "message", None) or "").strip()
    return msg[:300] if msg else f"error {e.code}"


def _is_bad_key(e: gerrors.APIError) -> bool:
    return e.code in (401, 403) or (e.code == 400 and "API key" in (getattr(e, "message", "") or ""))


def _no_quota(e: gerrors.APIError) -> bool:
    """429 with a quota limit of 0: the model is not in this key's tier (e.g. free tier), not a transient limit."""
    return e.code == 429 and "limit: 0" in (getattr(e, "message", "") or "")


UNAVAILABLE_SETTING = "gemini_unavailable"


def _load_unavailable() -> None:
    """Models found dead for this key (retired / no quota), remembered across restarts."""
    if _unavailable:
        return
    raw = secrets_store.get_setting(UNAVAILABLE_SETTING)
    if raw:
        try:
            _unavailable.update(json.loads(raw))
        except ValueError:
            pass


def _mark_unavailable(model: str) -> None:
    _load_unavailable()
    _unavailable.add(model)
    secrets_store.set_setting(UNAVAILABLE_SETTING, json.dumps(sorted(_unavailable)))


async def _probe(client, model: str) -> bool:
    """A tiny generate call (a few tokens). False if the model is retired for this key (404) or has no quota
    in its tier (429, limit 0). Transient errors (rate limit, overload) count as usable but are re-checked."""
    _load_unavailable()
    if model in _usable:
        return True
    if model in _unavailable:
        return False
    try:
        await client.aio.models.generate_content(model=model, contents="ping", config={"max_output_tokens": 8})
    except gerrors.APIError as e:
        if e.code == 404 or _no_quota(e):
            _mark_unavailable(model)
            if e.code == 404 and (m := SUGGEST_RE.search(_api_message(e))):
                _suggested[model] = m.group(1)
            return False
        if e.code in (429, 500, 503):
            return True
        raise
    _usable.add(model)
    return True


_suggested: dict[str, str] = {}


async def _first_usable(client, listed: list[str], prefer: str | None) -> str | None:
    order: list[str] = []
    for m in [prefer, *listed]:
        if m and m not in order:
            order.append(m)
    i = 0
    while i < len(order):
        m = order[i]
        if await _probe(client, m):
            return m
        if (s := _suggested.get(m)) and s not in order[: i + 1]:
            if s in order:
                order.remove(s)
            order.insert(i + 1, s)          # Google named a replacement: try it next
        i += 1
    return None


async def ensure_model() -> str:
    """The stored model if it works, else switch (and save) to a working one."""
    client = get_client()
    model = current_model()
    if model and await _probe(client, model):
        return model
    listed = [m["id"] for m in await models()]
    usable = await _first_usable(client, listed, _suggested.get(model or ""))
    if not usable:
        raise GenerationError("None of the Gemini models listed for this key are available. Check the key in Google AI Studio.")
    secrets_store.set_setting(MODEL_SETTING, usable)
    _status_cache.clear()
    return usable


async def connect_with_key(api_key: str) -> dict[str, Any]:
    api_key = api_key.strip()
    if not api_key:
        raise GenerationError("Enter a Gemini API key.")
    evict()   # a new key: forget the previous key's clients and model probes
    client = client_factory(api_key)
    try:
        found = await list_models(client)
        if not found:
            raise GenerationError("The key works, but it has no Gemini text models available.")
        ids = [m["id"] for m in found]
        model = await _first_usable(client, ids, current_model() if current_model() in ids else None)
    except gerrors.APIError as e:
        if _is_bad_key(e):
            raise GenerationError("That Gemini API key was rejected.") from None
        raise GenerationError(f"Gemini API error while checking the key: {_api_message(e)}") from None
    except GenerationError:
        raise
    except Exception:
        raise GenerationError("Could not reach the Gemini API to check the key.") from None
    if not model:
        raise GenerationError("The key works, but none of its Gemini models are available to it.")
    secrets_store.set_secret(secrets_store.GEMINI, api_key)
    secrets_store.set_setting(MODEL_SETTING, model)
    _clients.clear()
    _status_cache.clear()
    _models_cache["list"] = found
    return await status(force=True)


def disconnect() -> None:
    secrets_store.delete_secret(secrets_store.GEMINI)
    secrets_store.delete_setting(MODEL_SETTING)
    evict()


async def set_model(model_id: str) -> dict[str, Any]:
    if model_id not in {m["id"] for m in await models()}:
        raise GenerationError(f"{model_id} is not available for this key.")
    try:
        ok = await _probe(get_client(), model_id)
    except gerrors.APIError as e:
        raise GenerationError(friendly_error(e)) from None
    if not ok:
        hint = f" Google suggests {_suggested[model_id]}." if model_id in _suggested else ""
        raise GenerationError(f"{model_id} is no longer available to this key, or has no quota on its plan.{hint}")
    secrets_store.set_setting(MODEL_SETTING, model_id)
    _status_cache.clear()
    return await status()


async def status(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _status_cache and now - _status_cache["_at"] < STATUS_TTL:
        return {k: v for k, v in _status_cache.items() if k != "_at"}
    key = secrets_store.get_secret(secrets_store.GEMINI)
    result: dict[str, Any] = {"connected": False, "key_hint": None, "model": None, "models": []}
    if key:
        result["key_hint"] = secrets_store.key_hint(key)
        try:
            found = await models(force=force)
            _load_unavailable()
            result.update(connected=True,
                          models=[{"id": m["id"], "label": m["label"]} for m in found if m["id"] not in _unavailable],
                          model=current_model() or (found[0]["id"] if found else None))
        except gerrors.APIError as e:
            result["error"] = "The stored Gemini key was rejected." if _is_bad_key(e) else \
                f"Gemini API error: {_api_message(e)}"
        except Exception:
            result["error"] = "Could not reach the Gemini API."
    result["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    _status_cache.clear()
    _status_cache.update(result, _at=now)
    return result


# ---------------------------------------------------------------- content

def parts_from_blocks(blocks: list[dict]) -> list[types.Part]:
    """files.build_attachment_blocks output (Claude block shapes) -> Gemini parts."""
    parts: list[types.Part] = []
    for b in blocks:
        src = b.get("source", {})
        title = b.get("title")
        if src.get("type") == "base64":
            if title:
                parts.append(types.Part.from_text(text=f"ATTACHMENT: {title}"))
            parts.append(types.Part.from_bytes(data=base64.b64decode(src["data"]), mime_type=src["media_type"]))
        elif src.get("type") == "text":
            parts.append(types.Part.from_text(text=f"ATTACHMENT: {title}\n{src['data']}"))
    return parts


def user(parts: list[types.Part] | str) -> types.Content:
    if isinstance(parts, str):
        parts = [types.Part.from_text(text=parts)]
    return types.Content(role="user", parts=parts)


def model_turn(text: str) -> types.Content:
    return types.Content(role="model", parts=[types.Part.from_text(text=text)])


async def count_tokens(contents: list[types.Content]) -> tuple[int, int | None]:
    """(prompt tokens, the model's input limit). Switches away from a retired model first."""
    model = await ensure_model()
    res = await get_client().aio.models.count_tokens(model=model, contents=contents)
    limit = next((m.get("input_token_limit") for m in await models() if m["id"] == model), None)
    return res.total_tokens or 0, limit


# ---------------------------------------------------------------- generation

@dataclass
class Result:
    text: str
    finish_reason: str | None
    block_reason: str | None
    model: str
    usage: dict[str, Any] | None = field(default=None)


def _config(schema: dict | None) -> types.GenerateContentConfig:
    kw: dict[str, Any] = dict(system_instruction=SYSTEM_PROMPT, response_mime_type="application/json",
                              max_output_tokens=MAX_OUTPUT_TOKENS)
    if schema is not None:
        kw["response_json_schema"] = schema
    return types.GenerateContentConfig(**kw)


RETRY_DELAYS = (4.0, 12.0)          # seconds between attempts on the same model when Gemini is busy
_sleep = asyncio.sleep               # tests replace this


def _transient(e: gerrors.APIError) -> bool:
    """Busy/overloaded or a short-term rate limit: worth retrying (a free-tier limit of 0 is not)."""
    return e.code in (500, 502, 503, 504) or (e.code == 429 and not _no_quota(e))


def _fallback_order(first: str) -> list[str]:
    listed = [m["id"] for m in _models_cache.get("list", [])]
    return [first] + [m for m in listed if m != first and m not in _unavailable]


async def stream_json(contents: list[types.Content], schema: dict,
                      on_progress: Callable[[int], Awaitable[None]] | None = None,
                      on_status: Callable[[str], Awaitable[None]] | None = None,
                      max_models: int = 3) -> Result:
    """One streamed call with a JSON schema, made resilient for free-tier keys:
    - Gemini busy (503/500) or a short rate limit (429): retry the same model with backoff,
      then fall back to the next usable model (up to `max_models` models in total).
    - Model retired (404) or no quota in this tier (429, limit 0): skip straight to the next model.
    - Schema rejected (400): retry once in plain JSON mode; validation and the repair round still apply.
    The user's chosen model is not changed; the model actually used is in Result.model (and the log)."""
    model = current_model()
    if not model:
        raise GenerationError("Pick a Gemini model in Settings.")
    await models()                                   # fills the list the fallback order is drawn from
    _load_unavailable()
    last: gerrors.APIError | None = None
    busy: gerrors.APIError | None = None             # the transient error, reported over a dead-model one
    tried = 0
    prev = model
    for m in _fallback_order(model):
        if tried >= max_models:
            break
        if m in _unavailable:
            continue
        if m != model and on_status:
            await on_status(f"{prev} is busy; trying {m}")
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                return await _stream_schema_or_plain(m, contents, schema, on_progress)
            except gerrors.APIError as e:
                last = e
                if e.code == 404 or _no_quota(e):
                    _mark_unavailable(m)
                    break                                   # dead for this key: next model, not counted
                if not _transient(e):
                    raise
                busy = e
                if attempt == len(RETRY_DELAYS):
                    tried += 1
                    prev = m
                    break
                if on_status:
                    await on_status(f"Gemini is busy; retrying {m} ({attempt + 2}/{len(RETRY_DELAYS) + 1})")
                await _sleep(RETRY_DELAYS[attempt])
    err = busy or last
    if err is None:
        raise GenerationError("No usable Gemini model for this key. Check Settings.")
    raise err


async def _stream_schema_or_plain(model: str, contents, schema, on_progress) -> Result:
    use_schema = model not in _schema_unsupported
    try:
        return await _stream(model, contents, schema if use_schema else None, on_progress)
    except gerrors.ClientError as e:
        if use_schema and e.code == 400 and not _is_bad_key(e) and "schema" in (_api_message(e).lower()):
            _schema_unsupported.add(model)
            return await _stream(model, contents, None, on_progress)
        raise


async def _stream(model: str, contents, schema, on_progress) -> Result:
    client = get_client()
    chunks: list[str] = []
    chars = 0
    finish = block = None
    usage = None
    stream = await client.aio.models.generate_content_stream(model=model, contents=contents, config=_config(schema))
    async for chunk in stream:
        if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
            block = chunk.prompt_feedback.block_reason.name
        for cand in chunk.candidates or []:
            if cand.finish_reason:
                finish = getattr(cand.finish_reason, "name", str(cand.finish_reason))
            for p in (cand.content.parts if cand.content and cand.content.parts else []):
                if p.text and not p.thought:
                    chunks.append(p.text)
                    chars += len(p.text)
        if chunk.usage_metadata:
            usage = chunk.usage_metadata.model_dump(mode="json", exclude_none=True)
        if on_progress and chars:
            await on_progress(chars)
    return Result("".join(chunks), finish, block, model, usage)


def check(res: Result) -> None:
    if res.block_reason or (res.finish_reason in DECLINED):
        raise GenerationError(f"Gemini declined this request ({res.block_reason or res.finish_reason}).")
    if res.finish_reason == "MAX_TOKENS":
        raise GenerationError("The report was too large to generate. Narrow the requirement or aggregate the data first.")
    if not res.text.strip():
        raise GenerationError(f"Gemini returned no text (finish reason {res.finish_reason}).")


def friendly_error(e: Exception) -> str:
    """User-facing message for an SDK error (never includes the key)."""
    if isinstance(e, gerrors.APIError):
        if _is_bad_key(e):
            return "Gemini rejected the API key. Check Settings."
        if _no_quota(e):
            return ("This Gemini model has no quota on your key's plan (free-tier limit 0). Pick another model in "
                    "Settings, or enable billing for the key's Google project.")
        if e.code == 429:
            return "Gemini quota or rate limit reached. Check your Google AI Studio plan, or try again later."
        if e.code in (500, 502, 503, 504):
            return (f"Gemini is overloaded right now ({e.code}), even after retries and trying other models. "
                    "Free-tier keys are served last when demand is high: try again in a few minutes, or enable "
                    "billing for the key's Google project.")
        if e.code == 400:
            return f"Gemini rejected the request (400): {_api_message(e)}"
        if e.code == 404:
            return f"Gemini model not found (404): {_api_message(e)} Pick another model in Settings."
        return f"Gemini API error ({e.code})."
    return "Could not reach the Gemini API."


async def refresh_narrative(spec: dict, values: dict[str, str]) -> NarrativeUpdate:
    from app.services.claude import narrative_prompt
    await ensure_model()
    res = await stream_json([user(narrative_prompt(spec, values))], NARRATIVE_SCHEMA)
    check(res)
    return NarrativeUpdate.model_validate_json(res.text)
