"""Put new OPR issues into the app's local database and open the app in the browser.

    python opr/open_app.py [--date 2026-12-22] [--port 8000] [--no-browser]
    python opr/open_app.py --stop            stop an app that this script started

If the app is running, it asks it to import the OPR folder now. If not, it starts the app in the background (it keeps
running after this script ends; log in %LOCALAPPDATA%/ReportDashboard/app.log), and the app imports the folder as it
starts. Then it opens http://127.0.0.1:<port>/opr/<date> (or the home page).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import REPO, folder  # noqa: E402

from app import db  # noqa: E402  (on the path via oprlib)

PID_FILE = db.DATA_DIR / "app.pid"
LOG_FILE = db.DATA_DIR / "app.log"


def call(url: str, method: str = "GET", timeout: float = 5) -> dict | list | None:
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        if e.code in (404, 405) and url.endswith("/reload"):
            raise SystemExit("The running app is an older version. Stop it (close its window, or run this script with "
                             "--stop if it started it), then run this script again.") from None
        detail = e.read().decode("utf-8", "replace")
        raise SystemExit(f"The app answered {e.code} to {url}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        return None


def python_for_app() -> str:
    venv = REPO / "backend" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(venv) if venv.exists() else sys.executable


def start(port: int) -> None:
    if not (REPO / "frontend" / "dist" / "index.html").exists():
        raise SystemExit("The app's screens are not built yet. Run once:  cd frontend;  npm install;  npm run build")
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "ab")
    kw: dict = {"cwd": str(REPO / "backend"), "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, new process group, no window
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen([python_for_app(), "-m", "uvicorn", "app.main:app", "--port", str(port)], **kw)
    PID_FILE.write_text(str(p.pid), encoding="utf-8")
    for _ in range(120):
        if call(f"http://127.0.0.1:{port}/api/health"):
            return
        if p.poll() is not None:
            raise SystemExit(f"The app stopped while starting; see {LOG_FILE}")
        time.sleep(0.5)
    raise SystemExit(f"The app did not answer within 60 seconds; see {LOG_FILE}")


def stop() -> int:
    if not PID_FILE.exists():
        print("No app started by this script is recorded.")
        return 0
    pid = int(PID_FILE.read_text(encoding="utf-8").strip() or 0)
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        else:
            os.killpg(pid, signal.SIGTERM)
        print(f"Stopped the app (process {pid}).")
    except (OSError, ProcessLookupError):
        print("The app was not running.")
    PID_FILE.unlink(missing_ok=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Import new OPR issues into the app and open it.")
    ap.add_argument("--date", action="append", default=[], help="issue to open (and to check it is in the app)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("REPORT_PORT") or 8000))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--stop", action="store_true", help="stop an app started by this script")
    a = ap.parse_args()
    if a.stop:
        return stop()
    base = f"http://127.0.0.1:{a.port}"
    if call(f"{base}/api/health"):
        r = call(f"{base}/api/oprs/reload", "POST", timeout=120) or {}
        print(f"The app is running at {base}. Imported: {', '.join(r.get('imported') or []) or 'nothing new'}")
    else:
        print(f"Starting the app at {base} ...")
        start(a.port)
        r = call(f"{base}/api/oprs/reload", "POST", timeout=120) or {}
        print(f"The app is running at {base} (log: {LOG_FILE}).")
    print(f"OPR folder: {r.get('folder') or folder.OPR}")
    listed = {o["date"] for o in (call(f"{base}/api/oprs") or [])}
    missing = [d for d in a.date if d not in listed]
    if missing:
        print(f"Not in the app: {', '.join(missing)}. Run opr/finish.py for them first.")
        return 1
    url = f"{base}/opr/{max(a.date)}" if a.date else base
    print(f"Open: {url}")
    if not a.no_browser:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    folder.utf8_stdout()
    sys.exit(main())
