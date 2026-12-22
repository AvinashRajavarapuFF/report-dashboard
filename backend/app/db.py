"""SQLite access: one short-lived connection per request, WAL mode, numbered migrations.

Where data lives (see services/onedrive.py for the sync):
- DATA_DIR: the live database and secret.key, on local disk (never inside a synced folder: OneDrive would
  upload a half-written SQLite file). Default %LOCALAPPDATA%/ReportDashboard; REPORT_DATA_DIR overrides it.
- ONEDRIVE_DIR: durable store, a snapshot of the database plus the attachments. Default
  <OneDrive for Business or personal OneDrive>/ReportDashboard; REPORT_ONEDRIVE_DIR overrides it, "off" disables it.
  Off by default when REPORT_DATA_DIR is set (tests, custom setups) unless REPORT_ONEDRIVE_DIR is given too.
- UPLOADS_DIR: attachments, in ONEDRIVE_DIR when it is on, else in DATA_DIR.
"""
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

# Layout before OneDrive storage, imported once on first run. Not with REPORT_DATA_DIR (tests, custom setups).
LEGACY_DATA_DIR: Path | None = (
    None if os.environ.get("REPORT_DATA_DIR") else Path(__file__).resolve().parent.parent / "data"
)


def _local_dir() -> Path:
    custom = os.environ.get("REPORT_DATA_DIR")
    if custom:
        return Path(custom)
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "ReportDashboard"


def _onedrive_dir() -> Path | None:
    value = os.environ.get("REPORT_ONEDRIVE_DIR", "").strip()
    if value.lower() in ("off", "0", "false", "none"):
        return None
    if value:
        return Path(value)
    if os.environ.get("REPORT_DATA_DIR"):
        return None
    for var in ("OneDriveCommercial", "OneDrive"):
        root = os.environ.get(var)
        if root and Path(root).is_dir():
            return Path(root) / "ReportDashboard"
    return None


DATA_DIR = _local_dir()
DB_PATH = DATA_DIR / "app.db"
ONEDRIVE_DIR = _onedrive_dir()
UPLOADS_DIR = (ONEDRIVE_DIR or DATA_DIR) / "uploads"

PRAGMAS = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
PRAGMA temp_store=MEMORY;
PRAGMA cache_size=-20000;
"""

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE dashboards (
      id              TEXT PRIMARY KEY,
      title           TEXT NOT NULL,
      requirement     TEXT NOT NULL,
      status          TEXT NOT NULL CHECK (status IN ('generating','ready','failed')),
      summary         TEXT,
      preview         TEXT,
      spec            TEXT,
      narrative_basis TEXT,
      version         INTEGER NOT NULL DEFAULT 0,
      error           TEXT,
      owner           TEXT,
      created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
      updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    );
    CREATE INDEX ix_dashboards_updated ON dashboards(updated_at DESC, id DESC);

    CREATE TABLE attachments (
      id           TEXT PRIMARY KEY,
      dashboard_id TEXT NOT NULL REFERENCES dashboards(id) ON DELETE CASCADE,
      filename     TEXT NOT NULL,
      mime         TEXT NOT NULL,
      size_bytes   INTEGER NOT NULL,
      sha256       TEXT NOT NULL,
      path         TEXT NOT NULL
    );
    CREATE INDEX ix_attachments_dash ON attachments(dashboard_id);

    CREATE TABLE dashboard_versions (
      dashboard_id TEXT NOT NULL REFERENCES dashboards(id) ON DELETE CASCADE,
      version      INTEGER NOT NULL,
      spec         TEXT NOT NULL,
      reason       TEXT NOT NULL,
      created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
      PRIMARY KEY (dashboard_id, version)
    );

    CREATE TABLE generation_log (
      id           INTEGER PRIMARY KEY,
      dashboard_id TEXT NOT NULL REFERENCES dashboards(id) ON DELETE CASCADE,
      attempt      INTEGER NOT NULL,
      stop_reason  TEXT,
      model        TEXT,
      usage        TEXT,
      errors       TEXT,
      raw_output   TEXT,
      created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    );

    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    # 2: Platts Oilgram Price Report dashboards, one per issue (services/opr.py)
    """
    CREATE TABLE oprs (
      date        TEXT PRIMARY KEY,          -- issue date, YYYY-MM-DD
      date_label  TEXT NOT NULL,             -- "December 21, 2026"
      volume      INTEGER NOT NULL,
      issue       INTEGER NOT NULL,
      bundle      TEXT NOT NULL,             -- {"text": ..., "data": ..., "cur": ...} as the OPR template reads it
      pdf_path    TEXT,                      -- relative to UPLOADS_DIR
      updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
    );
    """,
]

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
KEEP_VERSIONS = 50


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(PRAGMAS)
    return conn


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def migrate() -> None:
    conn = connect()
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[current:], start=current + 1):
            conn.execute("BEGIN")
            for stmt in [s for s in sql.split(";") if s.strip()]:
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {i}")
            conn.execute("COMMIT")
    finally:
        conn.close()


def recover_interrupted() -> None:
    """A server restart kills in-flight generation jobs: mark them failed."""
    conn = connect()
    try:
        conn.execute(
            f"UPDATE dashboards SET status='failed', error='Server restarted during generation', "
            f"updated_at={NOW} WHERE status='generating'"
        )
    finally:
        conn.close()


def add_version(conn: sqlite3.Connection, dashboard_id: str, version: int, spec_json: str, reason: str) -> None:
    """Insert a history row and prune to the last KEEP_VERSIONS. Call inside a transaction."""
    conn.execute(
        "INSERT OR REPLACE INTO dashboard_versions(dashboard_id, version, spec, reason) VALUES (?,?,?,?)",
        (dashboard_id, version, spec_json, reason),
    )
    conn.execute(
        "DELETE FROM dashboard_versions WHERE dashboard_id=? AND version <= ("
        " SELECT version FROM dashboard_versions WHERE dashboard_id=? ORDER BY version DESC LIMIT 1 OFFSET ?)",
        (dashboard_id, dashboard_id, KEEP_VERSIONS),
    )
