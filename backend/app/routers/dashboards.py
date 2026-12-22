"""Dashboard CRUD, generation, narrative refresh, versions, SSE events."""
from __future__ import annotations

import asyncio
import sqlite3
import uuid
from typing import Annotated
from urllib.parse import quote

import anthropic
import orjson
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app import db
from app.db import NOW, get_db
from app.models import ExportBody, NarrativeBody, PatchDashboard, RegenerateBody, RestoreBody
from app.services import claude, excel, files, gemini, jobs, providers
from app.services.claude import GenerationError
from app.services.validate import PLACEHOLDER_RE, parse_spec

router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])
DB = Annotated[sqlite3.Connection, Depends(get_db)]


def _json(data, status: int = 200, headers: dict | None = None) -> Response:
    return Response(orjson.dumps(data), status_code=status, media_type="application/json", headers=headers)


def _frag(text: str | None):
    """Embed stored JSON text without parsing/re-serialising it."""
    return orjson.Fragment(text) if text else None


def _row_or_404(conn: sqlite3.Connection, dashboard_id: str, cols: str = "*") -> sqlite3.Row:
    row = conn.execute(f"SELECT {cols} FROM dashboards WHERE id=?", (dashboard_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Dashboard not found")
    return row


async def _require_connected() -> str:
    return await providers.require_connected()


# ---------------------------------------------------------------- list / create

@router.get("")
def list_dashboards(conn: DB, q: str | None = None, limit: int = 50, cursor: str | None = None):
    limit = max(1, min(limit, 100))
    where, args = [], []
    if q:
        where.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')")
        pat = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [pat, pat]
    if cursor:
        try:
            cur_updated, cur_id = cursor.split("|", 1)
        except ValueError:
            raise HTTPException(400, "bad cursor") from None
        where.append("(updated_at, id) < (?, ?)")
        args += [cur_updated, cur_id]
    sql = "SELECT id, title, status, summary, preview, updated_at FROM dashboards"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
    rows = conn.execute(sql, (*args, limit + 1)).fetchall()
    items = [
        {"id": r["id"], "title": r["title"], "status": r["status"], "summary": r["summary"],
         "preview": _frag(r["preview"]), "updated_at": r["updated_at"]}
        for r in rows[:limit]
    ]
    nxt = f"{rows[limit - 1]['updated_at']}|{rows[limit - 1]['id']}" if len(rows) > limit else None
    return _json({"items": items, "next_cursor": nxt})


@router.post("", status_code=202)
async def create_dashboard(
    conn: DB,
    title: Annotated[str, Form()],
    requirement: Annotated[str, Form()],
    files_: Annotated[list[UploadFile] | None, File(alias="files")] = None,
):
    title, requirement = title.strip(), requirement.strip()
    if not title or not requirement:
        raise HTTPException(422, "Title and requirement are required.")
    await _require_connected()
    dashboard_id = uuid.uuid4().hex
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO dashboards(id, title, requirement, status) VALUES (?,?,?,'generating')",
            (dashboard_id, title, requirement),
        )
        await files.save_uploads(conn, dashboard_id, files_ or [])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        files.remove_dir(dashboard_id)
        raise
    jobs.start_generation(dashboard_id)
    return _json({"id": dashboard_id, "status": "generating"}, 202)


# ---------------------------------------------------------------- detail / patch / delete

@router.get("/{dashboard_id}")
def get_dashboard(dashboard_id: str, request: Request, conn: DB):
    row = _row_or_404(
        conn, dashboard_id,
        "id, title, requirement, status, spec, version, narrative_basis, error, updated_at",
    )
    etag = f'"v{row["version"]}-{row["status"]}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    atts = [dict(a) for a in conn.execute(
        "SELECT id, filename, mime, size_bytes FROM attachments WHERE dashboard_id=? ORDER BY rowid", (dashboard_id,))]
    body = {
        "id": row["id"], "title": row["title"], "requirement": row["requirement"], "status": row["status"],
        "spec": _frag(row["spec"]), "version": row["version"], "narrative_basis": _frag(row["narrative_basis"]),
        "attachments": atts, "error": row["error"], "updated_at": row["updated_at"],
    }
    return _json(body, headers={"ETag": etag, "Cache-Control": "no-cache"})


@router.patch("/{dashboard_id}")
def patch_dashboard(dashboard_id: str, body: PatchDashboard, conn: DB):
    current = _row_or_404(conn, dashboard_id, "version, status")
    if current["status"] == "generating" and body.spec is not None:
        raise HTTPException(409, "The dashboard is being generated; wait for it to finish.")
    sets, args = [], []
    spec_json = None
    if body.spec is not None:
        spec, errors = parse_spec(body.spec)
        if errors:
            return _json({"errors": errors}, 422)
        spec_json = orjson.dumps(body.spec).decode()
        sets += ["spec=?", "summary=?"]
        args += [spec_json, spec.summary]
    if body.title is not None:
        if not body.title.strip():
            return _json({"errors": [{"path": "title", "message": "Title cannot be empty."}]}, 422)
        sets.append("title=?")
        args.append(body.title.strip())
    if body.narrative_basis is not None:
        sets.append("narrative_basis=?")
        args.append(orjson.dumps(body.narrative_basis).decode())
    if body.preview is not None:
        sets.append("preview=?")
        args.append(orjson.dumps([p.model_dump() for p in body.preview[:3]]).decode())
    if not sets:
        return _json({"version": current["version"]})

    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            f"UPDATE dashboards SET {', '.join(sets)}, version=version+1, updated_at={NOW} "
            "WHERE id=? AND version=? RETURNING version, updated_at",
            (*args, dashboard_id, body.version),
        )
        row = cur.fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            latest = _row_or_404(conn, dashboard_id, "version")
            return _json({"current_version": latest["version"]}, 409)
        if spec_json is not None:
            db.add_version(conn, dashboard_id, row["version"], spec_json, "edit")
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return _json({"version": row["version"], "updated_at": row["updated_at"]})


@router.delete("/{dashboard_id}", status_code=204)
def delete_dashboard(dashboard_id: str, conn: DB):
    cur = conn.execute("DELETE FROM dashboards WHERE id=?", (dashboard_id,))
    if cur.rowcount == 0:
        raise HTTPException(404, "Dashboard not found")
    files.remove_dir(dashboard_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- generation actions

@router.post("/{dashboard_id}/regenerate", status_code=202)
async def regenerate(dashboard_id: str, body: RegenerateBody, conn: DB):
    await _require_connected()
    cur = conn.execute(
        f"UPDATE dashboards SET status='generating', error=NULL, updated_at={NOW} "
        "WHERE id=? AND status != 'generating'",
        (dashboard_id,),
    )
    if cur.rowcount == 0:
        _row_or_404(conn, dashboard_id, "id")
        raise HTTPException(409, "Already generating.")
    extra = (body.extra_instruction or "").strip() or None
    jobs.start_generation(dashboard_id, extra)
    return _json({"id": dashboard_id, "status": "generating"}, 202)


@router.post("/{dashboard_id}/narrative")
async def refresh_narrative(dashboard_id: str, body: NarrativeBody, conn: DB):
    provider = await _require_connected()
    name = providers.NAMES[provider]
    row = _row_or_404(conn, dashboard_id, "spec, version, status")
    if row["spec"] is None:
        raise HTTPException(409, "This dashboard has no report yet.")
    if row["version"] != body.version:
        return _json({"current_version": row["version"]}, 409)
    spec = orjson.loads(row["spec"])
    try:
        if provider == "gemini":
            update = await gemini.refresh_narrative(spec, body.values)
        else:
            update = await claude.refresh_narrative(spec, body.values)
    except GenerationError as e:
        raise HTTPException(502, str(e)) from None
    except ValidationError:
        raise HTTPException(502, f"{name} returned an invalid narrative update.") from None
    except gemini.gerrors.APIError as e:
        raise HTTPException(429 if e.code == 429 else 502, gemini.friendly_error(e)) from None
    except anthropic.RateLimitError:
        raise HTTPException(429, "Claude rate limit reached. Try again in a minute.") from None
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise HTTPException(409, "Claude is not connected or the key was revoked.") from None
    except anthropic.APIStatusError as e:
        raise HTTPException(502, f"Claude API error ({e.status_code}).") from None
    except anthropic.APIConnectionError:
        raise HTTPException(502, "Could not reach Claude.") from None

    new_md = {w.id: w.markdown for w in update.widgets}
    metric_ids = {m["id"] for m in spec["metrics"]}
    param_ids = {p["id"] for p in spec["parameters"]}
    for sec in spec["sections"]:
        for w in sec["widgets"]:
            md = new_md.get(w["id"])
            if w["type"] != "text" or md is None:
                continue
            ok = all(
                (m.group(2) in metric_ids) if m.group(1) == "@" else (m.group(2) in param_ids)
                for m in PLACEHOLDER_RE.finditer(md)
            )
            if ok:  # drop a rewrite that references unknown ids; keep the old text
                w["markdown"] = md
    _, errors = parse_spec(spec)
    if errors:
        raise HTTPException(502, f"{name}'s narrative update did not validate.")
    spec_json = orjson.dumps(spec).decode()

    # The Claude call took a while: re-check the version so a concurrent edit is not overwritten.
    conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute(
        f"UPDATE dashboards SET spec=?, narrative_basis=?, version=version+1, updated_at={NOW} "
        "WHERE id=? AND version=? RETURNING version, updated_at",
        (spec_json, orjson.dumps(body.basis).decode(), dashboard_id, body.version),
    )
    out = cur.fetchone()
    if out is None:
        conn.execute("ROLLBACK")
        latest = _row_or_404(conn, dashboard_id, "version")
        return _json({"current_version": latest["version"]}, 409)
    db.add_version(conn, dashboard_id, out["version"], spec_json, "narrative")
    conn.execute("COMMIT")
    return _json({"version": out["version"], "spec": orjson.Fragment(spec_json), "narrative_basis": body.basis})


@router.post("/{dashboard_id}/duplicate", status_code=201)
def duplicate(dashboard_id: str, conn: DB):
    src = _row_or_404(conn, dashboard_id)
    if src["status"] == "generating":
        raise HTTPException(409, "Wait for generation to finish before duplicating.")
    new_id = uuid.uuid4().hex
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO dashboards(id, title, requirement, status, summary, preview, spec, narrative_basis, version, error, owner) "
            "VALUES (?,?,?,?,?,?,?,?,1,?,?)",
            (new_id, f"{src['title']} (copy)", src["requirement"], src["status"], src["summary"], src["preview"],
             src["spec"], src["narrative_basis"], src["error"], src["owner"]),
        )
        if src["spec"]:
            db.add_version(conn, new_id, 1, src["spec"], "generated")
        files.copy_attachments(conn, dashboard_id, new_id)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        files.remove_dir(new_id)
        raise
    return _json({"id": new_id}, 201)


# ---------------------------------------------------------------- versions

@router.get("/{dashboard_id}/versions")
def list_versions(dashboard_id: str, conn: DB):
    _row_or_404(conn, dashboard_id, "id")
    rows = conn.execute(
        "SELECT version, reason, created_at FROM dashboard_versions WHERE dashboard_id=? ORDER BY version DESC",
        (dashboard_id,),
    ).fetchall()
    return _json([dict(r) for r in rows])


@router.post("/{dashboard_id}/versions/{v}/restore")
def restore_version(dashboard_id: str, v: int, body: RestoreBody, conn: DB):
    old = conn.execute(
        "SELECT spec FROM dashboard_versions WHERE dashboard_id=? AND version=?", (dashboard_id, v)
    ).fetchone()
    if old is None:
        raise HTTPException(404, "Version not found")
    summary = orjson.loads(old["spec"]).get("summary")
    conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute(
        f"UPDATE dashboards SET spec=?, summary=?, status='ready', error=NULL, version=version+1, updated_at={NOW} "
        "WHERE id=? AND version=? AND status != 'generating' RETURNING version",
        (old["spec"], summary, dashboard_id, body.version),
    )
    row = cur.fetchone()
    if row is None:
        conn.execute("ROLLBACK")
        latest = _row_or_404(conn, dashboard_id, "version")
        return _json({"current_version": latest["version"]}, 409)
    db.add_version(conn, dashboard_id, row["version"], old["spec"], "restore")
    conn.execute("COMMIT")
    return _json({"version": row["version"]})


# ---------------------------------------------------------------- Excel export

@router.post("/{dashboard_id}/export")
def export_excel(dashboard_id: str, body: ExportBody, conn: DB):
    """Build an .xlsx from the values the browser computed for the saved version; download it or save it
    to OneDrive/ReportDashboard/exports. Sync def: openpyxl runs in the threadpool."""
    row = _row_or_404(conn, dashboard_id, "title, requirement, spec, version, updated_at")
    if row["spec"] is None:
        raise HTTPException(409, "This dashboard has no report yet.")
    if row["version"] != body.version:
        raise HTTPException(409, "The dashboard changed since these values were computed. Wait for it to save, then export again.")
    if body.target == "onedrive" and db.ONEDRIVE_DIR is None:
        raise HTTPException(409, "OneDrive is not connected (see Settings → Storage). Use Download instead.")
    atts = [dict(a) for a in conn.execute(
        "SELECT filename, size_bytes FROM attachments WHERE dashboard_id=? ORDER BY rowid", (dashboard_id,))]
    now = excel.now_utc()
    meta = {
        "title": row["title"], "requirement": row["requirement"], "version": row["version"],
        "updated_at": row["updated_at"], "exported_at": now.strftime("%Y-%m-%d %H:%M:%S"), "attachments": atts,
    }
    data = excel.build_workbook(body, meta)
    name = excel.file_name(row["title"], now.astimezone())
    if body.target == "onedrive":
        try:
            path = excel.save_to_folder(db.ONEDRIVE_DIR / "exports", name, data)
        except OSError as e:
            raise HTTPException(500, f"Could not save to OneDrive: {e.strerror or e}") from None
        return _json({"saved_to": str(path), "filename": path.name, "size_bytes": len(data)})
    return Response(data, media_type=excel.MIME, headers={
        "Content-Disposition": f"attachment; filename=\"export.xlsx\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store",
    })


# ---------------------------------------------------------------- SSE

def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {orjson.dumps(data).decode()}\n\n".encode()


@router.get("/{dashboard_id}/events")
async def events(dashboard_id: str, request: Request):
    q = jobs.bus.subscribe(dashboard_id)  # subscribe before reading status: no lost events

    def read_row():
        conn = db.connect()
        try:
            return conn.execute("SELECT status, version, error FROM dashboards WHERE id=?", (dashboard_id,)).fetchone()
        finally:
            conn.close()

    row = read_row()
    if row is None:
        jobs.bus.unsubscribe(dashboard_id, q)
        raise HTTPException(404, "Dashboard not found")

    async def gen():
        try:
            yield b"retry: 3000\n\n"
            yield _sse("status", {"status": row["status"]})
            if row["status"] == "ready":
                yield _sse("ready", {"version": row["version"]})
                return
            if row["status"] == "failed":
                yield _sse("failed", {"error": row["error"]})
                return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event, data = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield b": heartbeat\n\n"
                    continue
                yield _sse(event, data)
                if event in ("ready", "failed"):
                    return
        finally:
            jobs.bus.unsubscribe(dashboard_id, q)

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
