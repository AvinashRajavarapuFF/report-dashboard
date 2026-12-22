"""OneDrive storage: snapshots are complete standalone files, restore/import on startup, change watcher."""
import json
import sqlite3
from pathlib import Path

import pytest

from app.services import files, onedrive


def _make_db(path: Path, rows: list[str], attachment_path: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS dashboards (id TEXT PRIMARY KEY)")
    c.execute("CREATE TABLE IF NOT EXISTS attachments (id TEXT PRIMARY KEY, path TEXT)")
    for r in rows:
        c.execute("INSERT INTO dashboards VALUES (?)", (r,))
    if attachment_path:
        c.execute("INSERT INTO attachments VALUES ('a1', ?)", (attachment_path,))
    c.close()


def _ids(path: Path) -> list[str]:
    c = sqlite3.connect(path)
    try:
        return [r[0] for r in c.execute("SELECT id FROM dashboards ORDER BY id")]
    finally:
        c.close()


@pytest.fixture
def dirs(tmp_path):
    d = {"local": tmp_path / "local", "cloud": tmp_path / "OneDrive" / "ReportDashboard", "legacy": tmp_path / "legacy"}
    d["db"] = d["local"] / "app.db"
    d["uploads"] = d["cloud"] / "uploads"
    d["local"].mkdir()
    return d


def test_snapshot_is_complete_standalone_file(dirs):
    _make_db(dirs["db"], ["a", "b"])
    live = sqlite3.connect(dirs["db"], isolation_level=None)   # keep a connection open: data still in the WAL
    live.execute("INSERT INTO dashboards VALUES ('c')")
    manifest = onedrive.snapshot(dirs["db"], dirs["cloud"], dirs["local"])
    live.close()
    snap = dirs["cloud"] / "app.db"
    assert _ids(snap) == ["a", "b", "c"]
    assert snap.read_bytes()[18:20] == b"\x01\x01"   # rollback journal, not WAL: no -wal file needed
    assert not list(dirs["cloud"].glob("*.partial")) and not (dirs["local"] / "snapshot.partial.db").exists()
    assert json.loads((dirs["cloud"] / "sync.json").read_text())["id"] == manifest["id"]
    assert json.loads((dirs["local"] / "sync-state.json").read_text())["seen_id"] == manifest["id"]


def test_prepare_keeps_local_when_snapshot_is_ours(dirs):
    _make_db(dirs["db"], ["a"])
    onedrive.snapshot(dirs["db"], dirs["cloud"], dirs["local"])
    _make_db(dirs["db"], ["b"])   # local change not yet snapshotted
    assert onedrive.prepare(dirs["db"], dirs["local"], dirs["cloud"], dirs["legacy"], dirs["uploads"]) == "local"
    assert _ids(dirs["db"]) == ["a", "b"]


def test_prepare_restores_newer_snapshot_and_backs_up_local(dirs, tmp_path):
    other = tmp_path / "other-machine"
    _make_db(other / "app.db", ["from-other"])
    onedrive.snapshot(other / "app.db", dirs["cloud"], other)
    _make_db(dirs["db"], ["mine"])
    assert onedrive.prepare(dirs["db"], dirs["local"], dirs["cloud"], dirs["legacy"], dirs["uploads"]) == "restored"
    assert _ids(dirs["db"]) == ["from-other"]
    backups = list((dirs["local"] / "backups").glob("app-*.db"))
    assert len(backups) == 1 and _ids(backups[0]) == ["mine"]
    # next start: nothing new on OneDrive, local wins
    assert onedrive.prepare(dirs["db"], dirs["local"], dirs["cloud"], dirs["legacy"], dirs["uploads"]) == "local"


def test_prepare_imports_legacy_data_without_moving_it(dirs):
    old_file = dirs["legacy"] / "uploads" / "d1" / "x-report.pdf"
    old_file.parent.mkdir(parents=True)
    old_file.write_bytes(b"%PDF-1.4")
    (dirs["legacy"] / "secret.key").write_bytes(b"k" * 44)
    _make_db(dirs["legacy"] / "app.db", ["old"], attachment_path=str(old_file))
    assert onedrive.prepare(dirs["db"], dirs["local"], dirs["cloud"], dirs["legacy"], dirs["uploads"]) == "imported"
    assert _ids(dirs["db"]) == ["old"]
    assert (dirs["uploads"] / "d1" / "x-report.pdf").read_bytes() == b"%PDF-1.4"
    assert (dirs["local"] / "secret.key").exists()
    assert old_file.exists() and (dirs["legacy"] / "app.db").exists()
    c = sqlite3.connect(dirs["db"])
    assert c.execute("SELECT path FROM attachments").fetchone()[0] == "d1/x-report.pdf"
    c.close()


def test_syncer_snapshots_after_a_change(dirs):
    _make_db(dirs["db"], ["a"])
    onedrive.prepare(dirs["db"], dirs["local"], dirs["cloud"], dirs["legacy"], dirs["uploads"])
    s = onedrive.Syncer(dirs["db"], dirs["local"], dirs["cloud"], interval=3600)
    s._tick()                                   # first run: nothing on OneDrive yet
    first = json.loads((dirs["cloud"] / "sync.json").read_text())["id"]
    s._tick()                                   # no change: no new snapshot
    assert json.loads((dirs["cloud"] / "sync.json").read_text())["id"] == first
    _make_db(dirs["db"], ["b"])
    s.stop()                                    # final snapshot on shutdown
    assert _ids(dirs["cloud"] / "app.db") == ["a", "b"]
    assert onedrive.status()["error"] is None and onedrive.status()["last_synced_at"]


def test_attachment_path_resolves_relative_and_old_absolute(monkeypatch, tmp_path):
    monkeypatch.setattr(files, "UPLOADS_DIR", tmp_path / "uploads")
    assert files.attachment_path("d1/f.pdf") == tmp_path / "uploads" / "d1" / "f.pdf"
    gone = tmp_path / "old-machine" / "uploads" / "d1" / "f.pdf"
    assert files.attachment_path(str(gone)) == tmp_path / "uploads" / "d1" / "f.pdf"
    assert files.stored_path(tmp_path / "uploads" / "d1" / "f.pdf") == "d1/f.pdf"
