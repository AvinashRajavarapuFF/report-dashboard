"""Attachments: streamed upload to disk with limits, then conversion to Claude content blocks."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import re
import shutil
import sqlite3
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.db import UPLOADS_DIR

MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
MAX_FILES = 10
MAX_ENCODED = 30 * 1024 * 1024   # one request's attachment payload, after base64
CHUNK = 1024 * 1024

TYPES: dict[str, str] = {
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
TEXT_EXT = {".csv", ".tsv", ".txt", ".md", ".json"}


class AttachmentError(Exception):
    pass


def safe_name(name: str) -> str:
    base = Path(name or "file").name
    cleaned = re.sub(r"[^\w.\- ]", "_", base).strip(" .") or "file"
    return cleaned[:120]


def dashboard_dir(dashboard_id: str) -> Path:
    return UPLOADS_DIR / dashboard_id


def stored_path(path: Path) -> str:
    """What goes in attachments.path: '<dashboard_id>/<file>', relative to UPLOADS_DIR, so the database
    still points at the files when it is restored on another machine or the uploads folder moves."""
    return f"{path.parent.name}/{path.name}"


def attachment_path(stored: str) -> Path:
    """attachments.path -> file on disk. Older rows hold an absolute path from the previous layout."""
    p = Path(stored)
    if not p.is_absolute():
        return UPLOADS_DIR / p
    if p.exists():
        return p
    return UPLOADS_DIR / p.parent.name / p.name


async def save_uploads(conn: sqlite3.Connection, dashboard_id: str, files: list[UploadFile]) -> list[dict]:
    """Stream each upload to disk in 1 MB chunks, enforcing per-file and total limits."""
    if len(files) > MAX_FILES:
        raise HTTPException(413, f"At most {MAX_FILES} files per dashboard.")
    folder = dashboard_dir(dashboard_id)
    folder.mkdir(parents=True, exist_ok=True)
    total = 0
    saved: list[dict] = []
    for f in files:
        name = safe_name(f.filename or "file")
        ext = Path(name).suffix.lower()
        if ext not in TYPES:
            raise HTTPException(415, f"{name}: unsupported file type. Use CSV, XLSX, PDF, TXT, MD, JSON, PNG or JPG.")
        att_id = uuid.uuid4().hex
        path = folder / f"{att_id}-{name}"
        h = hashlib.sha256()
        size = 0
        with path.open("wb") as out:
            while chunk := await f.read(CHUNK):
                size += len(chunk)
                total += len(chunk)
                if size > MAX_FILE:
                    raise HTTPException(413, f"{name} is larger than 25 MB.")
                if total > MAX_TOTAL:
                    raise HTTPException(413, "Attachments exceed 50 MB in total.")
                h.update(chunk)
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, f"{name} is empty.")
        rec = {
            "id": att_id, "dashboard_id": dashboard_id, "filename": name, "mime": TYPES[ext],
            "size_bytes": size, "sha256": h.hexdigest(), "path": stored_path(path),
        }
        conn.execute(
            "INSERT INTO attachments(id, dashboard_id, filename, mime, size_bytes, sha256, path) "
            "VALUES (:id, :dashboard_id, :filename, :mime, :size_bytes, :sha256, :path)",
            rec,
        )
        saved.append(rec)
    return saved


def copy_attachments(conn: sqlite3.Connection, src_id: str, dst_id: str) -> None:
    rows = conn.execute("SELECT * FROM attachments WHERE dashboard_id=?", (src_id,)).fetchall()
    folder = dashboard_dir(dst_id)
    folder.mkdir(parents=True, exist_ok=True)
    for r in rows:
        new_id = uuid.uuid4().hex
        dst = folder / f"{new_id}-{r['filename']}"
        shutil.copyfile(attachment_path(r["path"]), dst)
        conn.execute(
            "INSERT INTO attachments(id, dashboard_id, filename, mime, size_bytes, sha256, path) VALUES (?,?,?,?,?,?,?)",
            (new_id, dst_id, r["filename"], r["mime"], r["size_bytes"], r["sha256"], stored_path(dst)),
        )


def remove_dir(dashboard_id: str) -> None:
    shutil.rmtree(dashboard_dir(dashboard_id), ignore_errors=True)


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _xlsx_sheets(path: Path) -> list[tuple[str, str]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    out: list[tuple[str, str]] = []
    try:
        for ws in wb.worksheets:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            n = 0
            for row in ws.iter_rows(values_only=True):
                if row is None or all(v is None for v in row):
                    continue
                w.writerow(["" if v is None else (v.isoformat() if hasattr(v, "isoformat") else v) for v in row])
                n += 1
            if n:
                out.append((ws.title, buf.getvalue()))
    finally:
        wb.close()
    return out


def build_attachment_blocks(attachments: list[dict]) -> list[dict]:
    """Files -> Claude content blocks (documents/images go before the brief). Runs in a threadpool."""
    blocks: list[dict] = []
    encoded = 0
    for a in attachments:
        path, name = attachment_path(a["path"]), a["filename"]
        ext = path.suffix.lower()
        if ext == ".pdf":
            data = base64.b64encode(path.read_bytes()).decode()
            encoded += len(data)
            blocks.append({
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                "title": name,
            })
        elif ext in IMAGE_EXT:
            data = base64.b64encode(path.read_bytes()).decode()
            encoded += len(data)
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": a["mime"], "data": data}})
        elif ext == ".xlsx":
            try:
                sheets = _xlsx_sheets(path)
            except Exception as e:  # corrupt workbook: tell Claude, it adds a warning
                sheets = [("unreadable", f"[This workbook could not be read: {type(e).__name__}]")]
            for sheet, text in sheets:
                encoded += len(text)
                blocks.append({
                    "type": "document",
                    "source": {"type": "text", "media_type": "text/plain", "data": text},
                    "title": f"{name} - {sheet}",
                })
        elif ext in TEXT_EXT:
            text = _decode(path.read_bytes())
            encoded += len(text)
            blocks.append({
                "type": "document",
                "source": {"type": "text", "media_type": "text/plain", "data": text or "(empty file)"},
                "title": name,
            })
        if encoded > MAX_ENCODED:
            raise AttachmentError(
                "The attachments are too large for one request (over ~30 MB once encoded). "
                "Options: upload a sample of the rows, aggregate the data first (e.g. by month and region), "
                "or split it across several dashboards."
            )
    return blocks
