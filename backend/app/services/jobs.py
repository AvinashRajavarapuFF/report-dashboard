"""Background generation jobs and the in-process SSE event bus."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import anthropic
import orjson
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app import db
from app.models import ReportSpec
from app.services import claude, gemini, providers
from app.services.claude import GenerationError
from app.services.files import AttachmentError, build_attachment_blocks
from app.services.validate import pydantic_errors, validate_spec

log = logging.getLogger("jobs")

GEN_SEMAPHORE = asyncio.Semaphore(2)
_tasks: set[asyncio.Task] = set()


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = {}
        self._last_progress: dict[str, float] = {}

    def subscribe(self, key: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subs.setdefault(key, set()).add(q)
        return q

    def unsubscribe(self, key: str, q: asyncio.Queue) -> None:
        subs = self._subs.get(key)
        if subs:
            subs.discard(q)
            if not subs:
                self._subs.pop(key, None)

    async def publish(self, key: str, event: str, data: dict[str, Any]) -> None:
        if event == "progress":  # throttle to <= 4 events/s
            now = time.monotonic()
            if now - self._last_progress.get(key, 0) < 0.25:
                return
            self._last_progress[key] = now
        for q in list(self._subs.get(key, ())):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait((event, data))


bus = EventBus()


def start_generation(dashboard_id: str, extra: str | None = None) -> None:
    task = asyncio.create_task(run_generation(dashboard_id, extra))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---------------------------------------------------------------- db helpers (sync, tiny)

def _load_inputs(dashboard_id: str) -> tuple[dict, list[dict]]:
    conn = db.connect()
    try:
        row = conn.execute("SELECT id, title, requirement FROM dashboards WHERE id=?", (dashboard_id,)).fetchone()
        if not row:
            raise GenerationError("Dashboard was deleted.")
        atts = [dict(r) for r in conn.execute(
            "SELECT id, filename, mime, path FROM attachments WHERE dashboard_id=? ORDER BY rowid", (dashboard_id,))]
        return dict(row), atts
    finally:
        conn.close()


def _log_attempt(dashboard_id: str, attempt: int, msg, errors: list | None, raw: str) -> None:
    usage = msg.usage.model_dump(mode="json") if getattr(msg, "usage", None) else None
    _log_row(dashboard_id, attempt, msg.stop_reason, getattr(msg, "model", None), usage, errors, raw)


def _log_row(dashboard_id: str, attempt: int, stop_reason: str | None, model: str | None,
             usage: dict | None, errors: list | None, raw: str) -> None:
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO generation_log(dashboard_id, attempt, stop_reason, model, usage, errors, raw_output) "
            "VALUES (?,?,?,?,?,?,?)",
            (dashboard_id, attempt, stop_reason, model,
             json.dumps(usage) if usage else None, json.dumps(errors) if errors else None, raw),
        )
    except Exception:
        log.exception("could not write generation_log")
    finally:
        conn.close()


def _save_generated(dashboard_id: str, spec_json: str, summary: str) -> int | None:
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            f"UPDATE dashboards SET spec=?, summary=?, status='ready', error=NULL, narrative_basis=NULL, "
            f"preview=NULL, version=version+1, updated_at={db.NOW} WHERE id=? RETURNING version",
            (spec_json, summary, dashboard_id),
        )
        row = cur.fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return None
        db.add_version(conn, dashboard_id, row[0], spec_json, "generated")
        conn.execute("COMMIT")
        return row[0]
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _mark_failed(dashboard_id: str, error: str) -> None:
    conn = db.connect()
    try:
        conn.execute(
            f"UPDATE dashboards SET status='failed', error=?, updated_at={db.NOW} WHERE id=?",
            (error, dashboard_id),
        )
    finally:
        conn.close()


# ---------------------------------------------------------------- the job

def parse_and_validate(text: str) -> tuple[dict | None, list[dict]]:
    try:
        spec = ReportSpec.model_validate_json(text)
    except ValidationError as e:
        return None, pydantic_errors(e)
    errors = validate_spec(spec)
    return (spec.model_dump(mode="json") if not errors else None), errors


async def run_generation(dashboard_id: str, extra: str | None = None) -> None:
    async def fail(message: str) -> None:
        await run_in_threadpool(_mark_failed, dashboard_id, message)
        await bus.publish(dashboard_id, "failed", {"error": message})

    async with GEN_SEMAPHORE:
        if providers.active() == "gemini":
            await _run_gemini(dashboard_id, extra, fail)
            return
        try:
            await bus.publish(dashboard_id, "status", {"phase": "reading attachments"})
            row, atts = await run_in_threadpool(_load_inputs, dashboard_id)
            try:
                blocks = await run_in_threadpool(build_attachment_blocks, atts)
            except AttachmentError as e:
                raise GenerationError(str(e)) from None
            brief = claude.brief_text(row["title"], row["requirement"], [a["filename"] for a in atts], extra)
            messages: list[dict] = [{"role": "user", "content": [*blocks, {"type": "text", "text": brief}]}]

            client = claude.get_client()
            await bus.publish(dashboard_id, "status", {"phase": "checking size"})
            tokens = await claude.count_input_tokens(client, messages)
            if tokens > claude.MAX_INPUT_TOKENS:
                raise GenerationError(
                    f"The attachments are about {tokens:,} tokens, above the {claude.MAX_INPUT_TOKENS:,} budget. "
                    "Upload a sample of the rows, aggregate the data first, or split it across dashboards."
                )

            async def progress(chars: int) -> None:
                await bus.publish(dashboard_id, "progress", {"chars": chars})

            for attempt in (1, 2):
                await bus.publish(dashboard_id, "status",
                                  {"phase": "analysing" if attempt == 1 else "repairing", "attempt": attempt})
                msg = await claude.stream_structured(client, messages, claude.REPORT_FORMAT, "high", progress)
                raw = claude.final_text(msg)
                if msg.stop_reason in ("refusal", "max_tokens"):
                    await run_in_threadpool(_log_attempt, dashboard_id, attempt, msg, None, raw)
                claude.check_stop(msg)
                await bus.publish(dashboard_id, "status", {"phase": "validating", "attempt": attempt})
                spec, errors = parse_and_validate(raw)
                await run_in_threadpool(_log_attempt, dashboard_id, attempt, msg, errors or None, raw)
                if spec is not None:
                    version = await run_in_threadpool(
                        _save_generated, dashboard_id, orjson.dumps(spec).decode(), spec["summary"])
                    if version is None:
                        return  # deleted while generating
                    await bus.publish(dashboard_id, "ready", {"version": version})
                    return
                # repair round: pass the assistant content back unchanged, then list the errors
                messages += [
                    {"role": "assistant", "content": [b.model_dump(mode="json", exclude_none=True) for b in msg.content]},
                    {"role": "user", "content": claude.repair_text(errors)},
                ]
            raise GenerationError("Claude's report did not pass validation after one repair round. "
                                  "Details are in the generation log; try Regenerate.")
        except GenerationError as e:
            await fail(str(e))
        except anthropic.RateLimitError:
            await fail("Claude rate limit reached. Try again in a minute.")
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            await fail("Claude is not connected or the key was revoked. Check Settings.")
        except anthropic.BadRequestError as e:
            await fail(f"Claude rejected the request (400): {_safe_message(e)}")
        except anthropic.APIStatusError as e:
            await fail(f"Claude API error ({e.status_code}).")
        except anthropic.APIConnectionError:
            await fail("Could not reach Claude.")
        except Exception:
            log.exception("generation crashed for %s", dashboard_id)
            await fail("Unexpected server error during generation.")


async def _run_gemini(dashboard_id: str, extra: str | None, fail) -> None:
    """Same steps as the Claude path: inputs -> size check -> stream JSON -> validate -> one repair round."""
    try:
        await bus.publish(dashboard_id, "status", {"phase": "reading attachments"})
        row, atts = await run_in_threadpool(_load_inputs, dashboard_id)
        try:
            blocks = await run_in_threadpool(build_attachment_blocks, atts)
        except AttachmentError as e:
            raise GenerationError(str(e)) from None
        brief = claude.brief_text(row["title"], row["requirement"], [a["filename"] for a in atts], extra)
        contents = [gemini.user([*gemini.parts_from_blocks(blocks), gemini.types.Part.from_text(text=brief)])]

        await bus.publish(dashboard_id, "status", {"phase": "checking size"})
        tokens, limit = await gemini.count_tokens(contents)
        budget = int(limit * 0.9) if limit else claude.MAX_INPUT_TOKENS
        if tokens > budget:
            raise GenerationError(
                f"The attachments are about {tokens:,} tokens, above the {budget:,} budget for this model. "
                "Upload a sample of the rows, aggregate the data first, or split it across dashboards."
            )

        async def progress(chars: int) -> None:
            await bus.publish(dashboard_id, "progress", {"chars": chars})

        for attempt in (1, 2):
            await bus.publish(dashboard_id, "status",
                              {"phase": "analysing" if attempt == 1 else "repairing", "attempt": attempt})
            async def note(msg: str) -> None:
                await bus.publish(dashboard_id, "status", {"phase": msg, "attempt": attempt})

            res = await gemini.stream_json(contents, gemini.REPORT_SCHEMA, progress, note)
            label = f"gemini:{res.model}"
            if res.block_reason or res.finish_reason in gemini.DECLINED or res.finish_reason == "MAX_TOKENS":
                await run_in_threadpool(_log_row, dashboard_id, attempt, res.finish_reason, label, res.usage, None, res.text)
            gemini.check(res)
            await bus.publish(dashboard_id, "status", {"phase": "validating", "attempt": attempt})
            spec, errors = parse_and_validate(res.text)
            await run_in_threadpool(_log_row, dashboard_id, attempt, res.finish_reason, label, res.usage,
                                    errors or None, res.text)
            if spec is not None:
                version = await run_in_threadpool(
                    _save_generated, dashboard_id, orjson.dumps(spec).decode(), spec["summary"])
                if version is not None:
                    await bus.publish(dashboard_id, "ready", {"version": version})
                return
            contents += [gemini.model_turn(res.text), gemini.user(claude.repair_text(errors))]
        raise GenerationError("Gemini's report did not pass validation after one repair round. "
                              "Details are in the generation log; try Regenerate.")
    except GenerationError as e:
        await fail(str(e))
    except gemini.gerrors.APIError as e:
        await fail(gemini.friendly_error(e))
    except Exception as e:
        if type(e).__module__.startswith(("httpx", "httpx2", "aiohttp")):
            await fail(gemini.friendly_error(e))
            return
        log.exception("gemini generation crashed for %s", dashboard_id)
        await fail("Unexpected server error during generation.")


def _safe_message(e: anthropic.APIStatusError) -> str:
    try:
        return str(e.body["error"]["message"])[:300]  # type: ignore[index]
    except Exception:
        return "invalid request"
