"""The OPR folder (OneDrive or local, see backend/app/opr_paths.py), the manifest, and the PDF's issue line."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from app.opr_paths import cache_folder, opr_folder

from . import REPO

PORTAL_PAGE = "https://qh-apps.corp.hertshtengroup.com/live-dashboard/energy/platts"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
ISSUE_LINE = re.compile(r"Volume\s+(\d+)\s*/\s*Issue\s+(\d+)\s*/\s*([A-Z][a-z]+ \d{1,2}, \d{4})")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

OPR = opr_folder()
BUILD = OPR / "_build"
DATA = BUILD / "data"
PDF_DIR = OPR / "pdf"
CACHE = cache_folder()
LAYOUT = REPO / "opr" / "layout"


def pdf_path(date: str) -> Path:
    return PDF_DIR / f"OPR_{date}.pdf"


def ensure() -> None:
    """Create the OPR folder and an empty manifest the first time."""
    for d in (PDF_DIR, DATA, CACHE):
        d.mkdir(parents=True, exist_ok=True)
    if not (BUILD / "manifest.json").exists():
        save_manifest({"portal": PORTAL_PAGE, "oprs": []})


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, obj, indent: int | None = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8", newline="\n")


def load_manifest() -> dict:
    p = BUILD / "manifest.json"
    return load_json(p) if p.exists() else {"portal": PORTAL_PAGE, "oprs": []}


def save_manifest(m: dict) -> None:
    """Same layout as before: two lines per issue, sorted by date."""
    oprs = sorted(m.get("oprs", []), key=lambda o: o["date"])
    lines = ["{", f'  "portal": {json.dumps(m.get("portal") or PORTAL_PAGE)},', '  "oprs": [']
    for i, o in enumerate(oprs):
        head = json.dumps({k: o[k] for k in ("date", "dateLabel", "volume", "issue", "pdf")}, ensure_ascii=False)
        tail = json.dumps({k: o[k] for k in ("text", "data", "cur")}, ensure_ascii=False)
        lines.append(f"    {head[:-1]},\n     {tail[1:]}" + ("," if i < len(oprs) - 1 else ""))
    lines += ["  ]", "}"]
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "manifest.json").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def read_issue(pdf: Path) -> tuple[int, int, str] | None:
    """(volume, issue, YYYY-MM-DD) from the issue line on page 1, e.g. 'Volume 104 / Issue 244 / December 22, 2026'."""
    from pypdf import PdfReader

    m = ISSUE_LINE.search(PdfReader(str(pdf)).pages[0].extract_text() or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), datetime.strptime(m.group(3), "%B %d, %Y").date().isoformat()


def date_label(date: str) -> str:
    """2026-12-22 -> 'December 22, 2026'."""
    d = datetime.strptime(date, "%Y-%m-%d")
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def issue_label(date: str) -> str:
    """2026-12-22 -> 'Dec 22' (price table names carry the issue date)."""
    return "%s %d" % (MONTHS[int(date[5:7]) - 1], int(date[8:10]))


def check_date(s: str) -> str:
    try:
        if DATE.match(s):
            datetime.strptime(s, "%Y-%m-%d")
            return s
    except ValueError:
        pass
    raise SystemExit(f"'{s}' is not a date. Use YYYY-MM-DD, for example 2026-12-22.")


def utf8_stdout() -> None:
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
