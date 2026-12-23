"""Read one OPR issue's price tables and crude differentials from its PDF.

    python opr/prices.py <date>            e.g. 2026-12-22

Reads   <OPR folder>/pdf/OPR_<date>.pdf
Writes  <OPR folder>/_build/data/prices_<date>.json and _build/diff_<date>.json
Prints  notes to review: rows printed NA, rows renamed when a contract month rolls, changes printed without a sign.
Exits 1 if a Platts code from layout/prices_layout.json is not in the PDF (MISSING): Platts may have changed a table.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import folder  # noqa: E402
from oprlib.diffs import mk  # noqa: E402
from oprlib.prices_parser import ParseError, Src, build  # noqa: E402


def run(date: str) -> int:
    folder.ensure()
    try:
        out, issues = build(date)
    except (FileNotFoundError, ParseError) as e:
        print(f"{date}: {e}")
        return 1
    rows = sum(len(t["rows"]) for t in out["tables"])
    print(f"{date}: {len(out['tables'])} tables, {rows} rows")
    for i in issues:
        print("  ", i)
    missing = [i for i in issues if i.startswith("MISSING")]
    diff, diff_missing = mk(date, Src(date))
    print(f"   crude differentials: {len(diff['items'])} items" + (f", not found: {diff_missing}" if diff_missing else ""))
    folder.write_json(folder.DATA / f"prices_{date}.json", out)
    folder.write_json(folder.BUILD / f"diff_{date}.json", diff)
    print(f"   wrote {folder.DATA / f'prices_{date}.json'} and {folder.BUILD / f'diff_{date}.json'}")
    if missing:
        print(f"   {len(missing)} price codes are missing: Platts may have changed a table (see opr/layout/compile_layout.py)")
    return 1 if missing else 0


if __name__ == "__main__":
    folder.utf8_stdout()
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(run(folder.check_date(sys.argv[1])))
