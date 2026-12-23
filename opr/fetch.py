"""Download Oilgram Price Report PDFs from the Platts portal into the OPR folder (OneDrive or local).

    python opr/fetch.py 2026-12-22                  one issue
    python opr/fetch.py 2026-12-15 2026-12-22       every issue from the first date to the second
    python opr/fetch.py --latest                    the newest issue on the portal
    add --force to download again an issue that is already in the app

The portal files reports by release date, which is not always the issue date, so each PDF's own page-1 line
("Volume 104 / Issue 244 / December 22, 2026") decides which issue it is. Saves <OPR folder>/pdf/OPR_<issue date>.pdf.
The last lines are for the add-opr skill:  NEW: <dates to build>   ALREADY ADDED: <dates>   NOT FOUND: <weekdays>
Needs the company network (or VPN): the portal is internal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import folder  # noqa: E402

API = "https://qh-apps.corp.hertshtengroup.com/platts/api"
PUBLICATION = "Oilgram Price Report"
MAX_DAYS = 62
PORTAL_CACHE = folder.CACHE / "portal"


class PortalError(Exception):
    pass


def get(url: str, timeout: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "opr-dashboard-tools"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", None) or e
        raise PortalError(f"Could not reach the Platts portal ({reason}). Check that you are on the company network "
                          f"or VPN, then try again.") from None


def list_reports(start: date, end: date) -> list[dict]:
    q = urllib.parse.urlencode({"startDate": start.isoformat(), "endDate": end.isoformat()})
    try:
        data = json.loads(get(f"{API}/reports?{q}", 120))["data"]
    except (ValueError, KeyError, TypeError):
        raise PortalError("The Platts portal sent an unexpected answer to the report list.") from None
    return sorted((r for r in data if r.get("publication_name") == PUBLICATION and r.get("sub_path")),
                  key=lambda r: r.get("release_date") or "")


class Index:
    """Portal file -> issue, so a PDF is downloaded and read once (cache on local disk)."""

    def __init__(self):
        self.path = PORTAL_CACHE / "index.json"
        self.items = folder.load_json(self.path) if self.path.exists() else {}

    def identify(self, report: dict) -> dict | None:
        sub = report["sub_path"]
        hit = self.items.get(sub)
        if hit and (PORTAL_CACHE / hit["file"]).exists():
            return hit
        data = get(f"{API}/pdf?file={urllib.parse.quote(sub, safe='')}", 300)
        if not data.startswith(b"%PDF-"):
            print(f"  portal file of {report.get('release_date')}: not a PDF, skipped")
            return None
        name = hashlib.sha1(sub.encode()).hexdigest()[:16] + ".pdf"
        PORTAL_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = PORTAL_CACHE / (name + ".part")
        tmp.write_bytes(data)
        tmp.replace(PORTAL_CACHE / name)
        found = folder.read_issue(PORTAL_CACHE / name)
        if not found:
            print(f"  portal file of {report.get('release_date')}: no issue line on page 1, skipped")
            return None
        vol, iss, d = found
        self.items[sub] = {"file": name, "date": d, "volume": vol, "issue": iss, "release": report.get("release_date")}
        folder.write_json(self.path, self.items)
        return self.items[sub]


def weekdays(a: date, b: date) -> list[str]:
    out, d = [], a
    while d <= b:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def run(first: str | None, last: str | None, latest: bool, force: bool) -> int:
    folder.ensure()
    today = date.today()
    if latest:
        start, end = today - timedelta(days=10), today
        print(f"Looking for the newest {PUBLICATION} on the Platts portal...")
    else:
        start, end = date.fromisoformat(first), date.fromisoformat(last or first)
        if end < start:
            start, end = end, start
        if (end - start).days > MAX_DAYS:
            print(f"That range is {(end - start).days} days. Ask for at most {MAX_DAYS} days at a time.")
            return 2
        if start > today:
            print(f"{start} is in the future; there is no issue yet.")
            return 2
        print(f"Looking for {PUBLICATION} issues from {start} to {end} on the Platts portal...")
    in_app = {o["date"] for o in folder.load_manifest()["oprs"]}
    index = Index()
    found: dict[str, dict] = {}
    # pass 1: releases near the dates asked for; pass 2 (only if issues are still missing): a wider window
    windows = [(start - timedelta(days=1), min(end + timedelta(days=2), today)),
               (start - timedelta(days=4), min(end + timedelta(days=4), today))]
    seen: set[str] = set()
    try:
        if latest:  # newest release first; the first PDF that has an issue line is the newest issue
            for r in reversed(list_reports(start, end)):
                info = index.identify(r)
                if info:
                    found[info["date"]] = info
                    break
        else:
            for i, (a, b) in enumerate(windows):
                if i == 1 and all(d in found for d in weekdays(start, end)):
                    break
                for r in list_reports(a, b):
                    if r["sub_path"] in seen:
                        continue
                    seen.add(r["sub_path"])
                    info = index.identify(r)
                    if info and start.isoformat() <= info["date"] <= end.isoformat():
                        found[info["date"]] = info
    except PortalError as e:
        print(e)
        return 1
    dates = sorted(found)
    new, already = [], []
    for d in dates:
        info = found[d]
        head = f"{d}  Volume {info['volume']} / Issue {info['issue']}"
        if d in in_app and not force:
            already.append(d)
            print(f"{head}  already in the app (add --force to fetch it again)")
            continue
        dest = folder.pdf_path(d)
        shutil.copyfile(PORTAL_CACHE / info["file"], dest)
        new.append(d)
        print(f"{head}  saved to {dest}")
    missing = [] if latest else [d for d in weekdays(start, end) if d not in found]
    for d in missing:
        print(f"{d}  not on the portal (a holiday, not published yet, or missing from the portal)")
    if not dates:
        print("No issue found." if latest else "No issue found in that range.")
    print(f"OPR folder: {folder.OPR}")
    print("NEW: " + " ".join(new))
    print("ALREADY ADDED: " + " ".join(already))
    print("NOT FOUND: " + " ".join(missing))
    return 0 if dates else 1


if __name__ == "__main__":
    folder.utf8_stdout()
    ap = argparse.ArgumentParser(description="Download Oilgram Price Report PDFs from the Platts portal.")
    ap.add_argument("dates", nargs="*", help="one date, or a first and last date (YYYY-MM-DD)")
    ap.add_argument("--latest", action="store_true", help="the newest issue on the portal")
    ap.add_argument("--force", action="store_true", help="download again issues already in the app")
    a = ap.parse_args()
    if a.latest == bool(a.dates) or len(a.dates) > 2:
        ap.print_usage()
        print("Give one date, two dates (a range), or --latest.")
        sys.exit(2)
    ds = [folder.check_date(d) for d in a.dates]
    sys.exit(run(ds[0] if ds else None, ds[1] if len(ds) > 1 else None, a.latest, a.force))
