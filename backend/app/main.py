"""FastAPI app: API routers, middleware, sample seed, and the built frontend (one origin in production)."""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import orjson
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse

from app import db
from app.routers import claude as claude_router
from app.routers import dashboards as dashboards_router
from app.routers import oprs as oprs_router
from app.routers import providers as providers_router
from app.services import onedrive, opr

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

SAMPLE_SPEC = Path(__file__).resolve().parent / "sample_spec.json"
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def seed_sample() -> None:
    """First run only: one hand-written dashboard so the app is usable before Claude is connected."""
    conn = db.connect()
    try:
        if conn.execute("SELECT value FROM settings WHERE key='seeded'").fetchone():
            return
        spec_text = orjson.dumps(orjson.loads(SAMPLE_SPEC.read_bytes())).decode()
        spec = orjson.loads(spec_text)
        dash_id = uuid.uuid4().hex
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO dashboards(id, title, requirement, status, summary, spec, version) VALUES (?,?,?,?,?,?,1)",
            (dash_id, spec["title"], "Sample dashboard (seeded). Edit any value to see the report recompute.",
             "ready", spec["summary"], spec_text),
        )
        db.add_version(conn, dash_id, 1, spec_text, "generated")
        conn.execute("INSERT INTO settings(key, value) VALUES ('seeded', '1')")
        conn.execute("COMMIT")
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    onedrive.prepare(db.DB_PATH, db.DATA_DIR, db.ONEDRIVE_DIR, db.LEGACY_DATA_DIR, db.UPLOADS_DIR)
    syncer = None
    if db.ONEDRIVE_DIR is not None:
        syncer = onedrive.Syncer(db.DB_PATH, db.DATA_DIR, db.ONEDRIVE_DIR,
                                 float(os.environ.get("REPORT_SYNC_INTERVAL") or 5))
    db.migrate()
    db.recover_interrupted()
    seed_sample()
    try:
        imported = opr.sync_from_source(opr.SOURCE_DIR)
        if imported:
            logging.getLogger("app").info("Imported OPR dashboards: %s", ", ".join(imported))
    except Exception:  # a bad OPR file must not stop the app; the previous import stays
        logging.getLogger("app").exception("OPR import failed")
    if syncer:
        syncer.start()
    try:
        yield
    finally:
        if syncer:
            await asyncio.to_thread(syncer.stop)


app = FastAPI(title="Claude Report Dashboard", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag"],
)
app.include_router(dashboards_router.router)
app.include_router(claude_router.router)
app.include_router(providers_router.router)
app.include_router(oprs_router.router)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/storage")
def storage():
    """Where dashboards are stored and when they were last copied to OneDrive."""
    return {**onedrive.status(), "local_db": str(db.DB_PATH), "uploads": str(db.UPLOADS_DIR),
            "opr_folder": str(opr.SOURCE_DIR)}


if FRONTEND_DIST.exists():
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        target = (FRONTEND_DIST / path).resolve()
        if path and target.is_file() and FRONTEND_DIST.resolve() in target.parents:
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else None
            return FileResponse(target, headers=headers)
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
