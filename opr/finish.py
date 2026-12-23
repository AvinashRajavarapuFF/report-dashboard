"""Finish issues whose article files are written: check them, make the dashboard settings, list them in the manifest.

    python opr/finish.py <date> [<date> ...]

For each date: runs check.py (stops on ERROR), make_cur.py (stops if a price is missing), then adds or updates the
issue in <OPR folder>/_build/manifest.json with the volume and issue number printed on page 1. After this,
opr/open_app.py puts the issues into the app.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402
import make_cur  # noqa: E402
from oprlib import folder  # noqa: E402


def add_to_manifest(date: str) -> str:
    found = folder.read_issue(folder.pdf_path(date))
    if not found or found[2] != date:
        raise SystemExit(f"{date}: the PDF's issue line says {found}; it does not match")
    vol, iss, _ = found
    m = folder.load_manifest()
    entry = {"date": date, "dateLabel": folder.date_label(date), "volume": vol, "issue": iss,
             "pdf": f"pdf/OPR_{date}.pdf", "text": f"data/text_{date}.json", "data": f"data/prices_{date}.json",
             "cur": f"cur_{date}.json"}
    m["oprs"] = [o for o in m.get("oprs", []) if o["date"] != date] + [entry]
    folder.save_manifest(m)
    return f"Volume {vol} / Issue {iss}"


def main(dates: list[str]) -> int:
    ready, not_ready = [], []
    for d in sorted(set(dates)):
        print(f"--- {d}")
        if check.run(d) != 0:
            not_ready.append(d)
            print(f"{d}: fix the ERROR lines in the article files, then run finish.py again")
            continue
        if make_cur.run(d) != 0:
            not_ready.append(d)
            continue
        print(f"{d}: listed in the manifest ({add_to_manifest(d)})")
        ready.append(d)
    print("READY: " + " ".join(ready))
    print("NOT READY: " + " ".join(not_ready))
    return 1 if not_ready else 0


if __name__ == "__main__":
    folder.utf8_stdout()
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main([folder.check_date(d) for d in sys.argv[1:]]))
