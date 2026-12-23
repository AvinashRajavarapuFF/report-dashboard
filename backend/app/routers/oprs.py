"""Platts OPR dashboards: list, reload, the dashboard page, the PDF, and the Excel export."""
from __future__ import annotations

import sqlite3
from typing import Annotated, Literal
from urllib.parse import quote

import orjson
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from app import db
from app.db import get_db
from app.services import excel, opr, opr_excel

router = APIRouter(prefix="/api/oprs", tags=["oprs"])
DB = Annotated[sqlite3.Connection, Depends(get_db)]


def _get(conn: sqlite3.Connection, date: str) -> dict:
    try:
        return opr.get(conn, date)
    except opr.OprError:
        raise HTTPException(404, "No OPR dashboard for that date") from None


@router.get("")
def list_oprs(conn: DB):
    return Response(orjson.dumps(opr.list_oprs(conn)), media_type="application/json")


@router.post("/reload")
def reload():
    """Import issues added to the OPR folder since the last import, without a restart (opr/open_app.py calls this)."""
    try:
        imported = opr.sync_from_source(opr.SOURCE_DIR)
    except Exception as e:  # a bad file: report it, keep what was imported before
        raise HTTPException(500, f"Could not import the OPR folder ({opr.SOURCE_DIR}): {type(e).__name__}: {e}") from None
    return {"imported": imported, "folder": str(opr.SOURCE_DIR)}


@router.get("/{date}/view", response_class=HTMLResponse)
def view(date: str, conn: DB):
    return HTMLResponse(opr.render(_get(conn, date)), headers={"Cache-Control": "no-cache"})


@router.get("/{date}/pdf")
def pdf(date: str, conn: DB):
    o = _get(conn, date)
    if not o["pdf_path"]:
        raise HTTPException(404, "No PDF stored for this OPR")
    path = db.UPLOADS_DIR / o["pdf_path"]
    if not path.exists():
        raise HTTPException(404, "The PDF file is missing")
    return FileResponse(path, media_type="application/pdf", filename=path.name, content_disposition_type="inline")


class ExportBody(BaseModel):
    target: Literal["download", "onedrive"]


@router.post("/{date}/export")
def export(date: str, body: ExportBody, conn: DB):
    """Excel workbook laid out like the dashboard: download it, or save it to OneDrive/ReportDashboard/exports."""
    o = _get(conn, date)
    if body.target == "onedrive" and db.ONEDRIVE_DIR is None:
        raise HTTPException(409, "OneDrive is not connected (see Settings → Storage). Use Download instead.")
    data = opr_excel.build(o)
    if body.target == "onedrive":
        name = opr_excel.file_name(o, excel.now_utc().astimezone())
        try:
            path = excel.save_to_folder(db.ONEDRIVE_DIR / "exports", name, data)
        except OSError as e:
            raise HTTPException(500, f"Could not save to OneDrive: {e.strerror or e}") from None
        return {"saved_to": str(path), "filename": path.name, "size_bytes": len(data)}
    name = opr_excel.file_name(o)
    return Response(data, media_type=excel.MIME, headers={
        "Content-Disposition": f"attachment; filename=\"opr.xlsx\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store",
    })
