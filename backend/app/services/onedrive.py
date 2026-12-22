"""OneDrive storage: the live SQLite database stays on local disk; OneDrive holds a consistent copy.

The OneDrive client syncs files, not databases: syncing the live app.db (plus its -wal/-shm files) can upload a
half-written database or create conflict copies. So:

- Startup (prepare): if the OneDrive snapshot was written by another machine or install since this one last saw it,
  back up the local database to DATA_DIR/backups and restore the snapshot. On the first run with no local database,
  import the previous layout (backend/data): database, secret.key and attachments are copied, never moved.
- While running (Syncer): a thread checks PRAGMA data_version every few seconds; after a change it writes a
  snapshot with SQLite's backup API to a temp file and renames it into place, so OneDrive only ever sees a
  complete file. Then sync.json (snapshot id, machine, time) is replaced the same way.
- Shutdown: one last snapshot if anything changed.

Attachments are written straight to ONEDRIVE_DIR/uploads (files written once sync safely).
secret.key stays local: an API key restored on another machine does not decrypt there, so it is entered again.

One machine at a time: this is a synced backup, not a shared multi-user database.
"""
from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

SNAPSHOT = "app.db"
MANIFEST = "sync.json"
STATE = "sync-state.json"      # local: id of the snapshot this install last wrote or restored
KEEP_BACKUPS = 10

_status: dict = {"enabled": False, "folder": None, "startup": None, "last_synced_at": None, "error": None}
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _copy_db(src: Path, dst: Path) -> None:
    """Consistent copy of a live SQLite database (reads through its WAL) as one self-contained file."""
    dst.unlink(missing_ok=True)
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
        d.execute("PRAGMA journal_mode=DELETE")
    finally:
        d.close()
        s.close()


def _replace_db(src: Path, db_path: Path) -> None:
    """Install src as the live database. No connection may be open (startup only)."""
    tmp = db_path.with_name(db_path.name + ".partial")
    shutil.copyfile(src, tmp)
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    os.replace(tmp, db_path)


def snapshot(db_path: Path, folder: Path, data_dir: Path) -> dict:
    """Write a consistent copy of db_path to folder/app.db, then folder/sync.json. Returns the manifest."""
    folder.mkdir(parents=True, exist_ok=True)
    local_tmp = data_dir / "snapshot.partial.db"
    _copy_db(db_path, local_tmp)
    try:
        remote_tmp = folder / (SNAPSHOT + ".partial")
        shutil.copyfile(local_tmp, remote_tmp)
        os.replace(remote_tmp, folder / SNAPSHOT)
        manifest = {
            "id": uuid.uuid4().hex,
            "machine": platform.node(),
            "written_at": _now(),
            "size_bytes": local_tmp.stat().st_size,
        }
    finally:
        local_tmp.unlink(missing_ok=True)
    _write_json(folder / MANIFEST, manifest)
    _write_json(data_dir / STATE, {"seen_id": manifest["id"]})
    return manifest


def _backup_local(db_path: Path, data_dir: Path) -> Path:
    backups = data_dir / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    dst = backups / f"app-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    _copy_db(db_path, dst)
    for old in sorted(backups.glob("app-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return dst


def _import_legacy(legacy_dir: Path, db_path: Path, data_dir: Path, uploads_dir: Path) -> None:
    _copy_db(legacy_dir / SNAPSHOT, db_path)
    key = legacy_dir / "secret.key"
    if key.exists() and not (data_dir / "secret.key").exists():
        shutil.copyfile(key, data_dir / "secret.key")
    old_uploads = legacy_dir / "uploads"
    if old_uploads.is_dir() and old_uploads.resolve() != uploads_dir.resolve():
        shutil.copytree(old_uploads, uploads_dir, dirs_exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='attachments'").fetchone()
        rows = conn.execute("SELECT id, path FROM attachments").fetchall() if has_table else []
        for att_id, stored in rows:
            p = Path(stored)
            if p.is_absolute():
                conn.execute("UPDATE attachments SET path=? WHERE id=?", (f"{p.parent.name}/{p.name}", att_id))
        conn.commit()
    finally:
        conn.close()


def prepare(db_path: Path, data_dir: Path, folder: Path | None, legacy_dir: Path | None, uploads_dir: Path) -> str:
    """Startup, before migrations and before any connection is open. Returns what happened:
    'restored' (from OneDrive), 'imported' (from backend/data), 'local' (kept the local database) or 'new'."""
    data_dir.mkdir(parents=True, exist_ok=True)
    action = "local" if db_path.exists() else "new"
    if folder is not None:
        manifest = _read_json(folder / MANIFEST)
        seen = (_read_json(data_dir / STATE) or {}).get("seen_id")
        if manifest and (folder / SNAPSHOT).exists() and manifest.get("id") != seen:
            if db_path.exists():
                kept = _backup_local(db_path, data_dir)
                log.warning("OneDrive has newer data (written by %s at %s); local database kept at %s",
                            manifest.get("machine"), manifest.get("written_at"), kept)
            _replace_db(folder / SNAPSHOT, db_path)
            _write_json(data_dir / STATE, {"seen_id": manifest["id"]})
            action = "restored"
    if (action == "new" and legacy_dir is not None and (legacy_dir / SNAPSHOT).exists()
            and legacy_dir.resolve() != data_dir.resolve()):
        _import_legacy(legacy_dir, db_path, data_dir, uploads_dir)
        log.info("Imported dashboards from %s (left in place; delete it once you have checked the app)", legacy_dir)
        action = "imported"
    with _lock:
        _status.update(enabled=folder is not None, folder=str(folder) if folder else None, startup=action)
        if folder is not None and action == "restored":
            _status["last_synced_at"] = (_read_json(folder / MANIFEST) or {}).get("written_at")
    return action


class Syncer:
    """Background thread: snapshot to OneDrive after the database changes."""

    def __init__(self, db_path: Path, data_dir: Path, folder: Path, interval: float = 5.0):
        self.db_path, self.data_dir, self.folder, self.interval = db_path, data_dir, folder, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Opened before migrations and seeding, so changes they make are seen as changes.
        self._watch = sqlite3.connect(db_path, check_same_thread=False)
        self._version = self._data_version()
        manifest = _read_json(folder / MANIFEST)
        seen = (_read_json(data_dir / STATE) or {}).get("seen_id")
        self._dirty = not (manifest and (folder / SNAPSHOT).exists() and manifest.get("id") == seen)

    def _data_version(self) -> int:
        return self._watch.execute("PRAGMA data_version").fetchone()[0]

    def _tick(self) -> None:
        v = self._data_version()
        if v == self._version and not self._dirty:
            return
        self._version = v
        try:
            manifest = snapshot(self.db_path, self.folder, self.data_dir)
            self._dirty = False
            with _lock:
                _status.update(last_synced_at=manifest["written_at"], error=None)
        except Exception as e:  # OneDrive folder locked, disk full, offline drive...: retry next tick
            self._dirty = True
            log.warning("OneDrive snapshot failed: %s", e)
            with _lock:
                _status["error"] = f"Could not write to OneDrive: {type(e).__name__}: {e}"

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self._tick()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="onedrive-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=30)
        try:
            self._tick()
        finally:
            self._watch.close()


def status() -> dict:
    with _lock:
        return dict(_status)
