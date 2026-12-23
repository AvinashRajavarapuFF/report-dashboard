"""Write cur_<date>.json: one issue's dashboard settings (Snapshot tiles, day-change chart, spreads, forward curves).

    python opr/make_cur.py <date> [--dry-run]

Reads   opr/layout/cur_layout.json (what to show; no prices) and, in <OPR folder>/_build:
        data/prices_<date>.json, diff_<date>.json, curtext_<date>.json (headline lines and watch-list)
Writes  _build/cur_<date>.json, only if every price it points to is printed in this issue.

Contract months follow the issue. A futures price is "the 1st (2nd, ...) month listed" in its table, so when NYMEX WTI
January expires, the WTI tile, curve and spreads move to February by themselves, and labels follow. Crack spreads
("sameMonth") put every futures leg on one month: the latest front month among them.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import folder  # noqa: E402

MONTHS = folder.MONTHS
MON = "(?:%s)" % "|".join(MONTHS)
MONTH_TOKEN = re.compile(r"\b(%s)\b" % "|".join(MONTHS))
FUT_ROW = re.compile(r"^(%s) (\d\d)$" % "|".join(MONTHS))


def arr(v):
    return v["value"] if isinstance(v, dict) and isinstance(v.get("value"), list) else (v or [])


class Prices:
    def __init__(self, data: dict):
        self.tables = [dict(t, rows=arr(t.get("rows"))) for t in arr(data.get("tables"))]
        self.names = {t["name"]: [r["name"] for r in t["rows"]] for t in self.tables}
        self.rows = {(t["name"], r["name"]): r for t in self.tables for r in t["rows"]}

    def find_table(self, pred) -> str | None:
        return next((t["name"] for t in self.tables if pred(t["name"])), None)


def fill(tpl: str | None, values: dict[str, str]) -> str | None:
    if tpl is None:
        return None
    for k, v in values.items():
        tpl = tpl.replace("{" + k + "}", v)
    return tpl


def month_of(row: str) -> str:
    m = MONTH_TOKEN.search(row or "")
    return m.group(1) if m else ""


def day_of(row: str) -> str:
    """'OPEC basket 21Dec' -> 'Dec 21'."""
    m = re.search(r"(\d+)([A-Z][a-z]{2})", row or "")
    return f"{m.group(2)} {int(m.group(1))}" if m else ""


def fut_index(row: str) -> int | None:
    m = FUT_ROW.match(row or "")
    return int("20" + m.group(2)) * 12 + MONTHS.index(m.group(1)) if m else None


def fut_row(i: int) -> str:
    return f"{MONTHS[i % 12]} {str(i // 12)[2:]}"


def make(date: str, layout: dict, prices: dict, diff: dict, text: dict) -> tuple[dict, list[str], list[str]]:
    """-> (cur, log lines, problems). Pure: no files, so tests can call it."""
    P = Prices(prices)
    lbl = folder.issue_label(date)
    log: list[str] = []
    problems: list[str] = []

    def resolve(ref: dict) -> dict:
        t = ref["t"].replace("{date}", lbl)
        if "rx" not in ref:
            return {"t": t, "r": ref["r"]}
        rx = re.compile("^" + ref["rx"].replace("{MON}", MON) + "$")
        hits = [r for r in P.names.get(t, []) if rx.match(r)]
        n = ref.get("n", 1)
        if len(hits) < n:
            return {"t": t, "r": f"(row {n} matching {ref['rx']})"}
        return {"t": t, "r": hits[n - 1]}

    def item(it: dict) -> dict:
        ref = resolve(it["ref"])
        label = fill(it["label"], {"m": month_of(ref["r"]), "day": day_of(ref["r"])})
        return dict(it, label=label, ref=ref)

    cur: dict = {k: text.get(k, []) for k in ("indexLead", "lead", "watch")}
    cur["kpis"] = [item(it) for it in layout["kpis"]]
    cur["changeChart"] = [item(it) for it in layout["changeChart"]]

    spreads = []
    for sp in layout["spreads"]:
        refs = [resolve(leg["ref"]) for leg in sp["legs"]]
        if sp.get("sameMonth"):
            idx = [fut_index(r["r"]) for r in refs]
            known = [i for i in idx if i is not None]
            if known:
                target = fut_row(max(known))
                for k, (r, i) in enumerate(zip(refs, idx)):
                    if i is not None and r["r"] != target:
                        if (r["t"], target) in P.rows:
                            refs[k] = {"t": r["t"], "r": target}
                        else:
                            log.append(f"spread {sp['label']}: {r['t']} has no {target}; kept {r['r']}")
        months = [month_of(r["r"]) for r in refs]
        values = {f"m{k}": m for k, m in enumerate(months)}
        values["m"] = next((m for m in months if m), "")
        legs = []
        for leg, ref, m in zip(sp["legs"], refs, months):
            out = dict(leg, ref=ref)
            if "short" in leg:
                out["short"] = fill(leg["short"], {"m": m})
            legs.append(out)
        d = {k: v for k, v in sp.items() if k != "sameMonth"}
        d.update(label=fill(sp["label"], values), legs=legs)
        for k in ("note", "read"):
            if k in d:
                d[k] = fill(d[k], values)
        spreads.append(d)
    cur["spreads"] = spreads

    curves = []
    for cv in layout["curves"]:
        pts = []
        for p in cv["pts"]:
            ref = resolve(p["ref"])
            pts.append(dict(p, x=fill(p["x"], {"m": month_of(ref["r"])}), ref=ref))
        curves.append(dict(cv, pts=pts))
    cur["curves"] = curves

    cur["diff"] = diff
    cur["eiaTable"] = P.find_table(lambda n: n.startswith("EIA weekly summary") and "Total US stocks" in n)
    cur["freightTable"] = P.find_table(lambda n: n.startswith("Spot tanker rates") and n.endswith("- Dirty"))
    for k in ("eiaTable", "freightTable"):
        if not cur[k]:
            problems.append(f"MISSING {k}: no such table in prices_{date}.json")

    def refs(o):
        if isinstance(o, dict):
            if set(o) >= {"t", "r"} and isinstance(o.get("t"), str):
                yield o
            for v in o.values():
                yield from refs(v)
        elif isinstance(o, list):
            for v in o:
                yield from refs(v)

    all_refs = list(refs({k: cur[k] for k in ("kpis", "spreads", "changeChart", "curves")}))
    for r in all_refs:
        row = P.rows.get((r["t"], r["r"]))
        if row is None:
            problems.append(f"MISSING {r['t']} / {r['r']}")
        elif row.get("value") is None and row.get("low") is None:
            log.append(f"NO VALUE (shown as –) {r['t']} / {r['r']}")
    fronts = sorted({f"{r['t'].split(' - ', 1)[-1]} {r['r']}" for r in all_refs
                     if r["t"].startswith("Futures settlements") and fut_index(r["r"]) is not None})
    log.insert(0, f"{len(all_refs)} prices, futures months used: " + "; ".join(fronts))
    return cur, log, problems


def run(date: str, dry_run: bool = False) -> int:
    B = folder.BUILD
    need = [folder.DATA / f"prices_{date}.json", B / f"diff_{date}.json"]
    if not dry_run:
        need.append(B / f"curtext_{date}.json")
    for p in need:
        if not p.exists():
            print(f"{date}: {p.name} is missing" + (" (run opr/prices.py first)" if "curtext" not in p.name
                                                    else " (write the headline lines and watch-list first)"))
            return 1
    ct = B / f"curtext_{date}.json"
    text = folder.load_json(ct) if ct.exists() else {}
    cur, log, problems = make(date, folder.load_json(folder.LAYOUT / "cur_layout.json"),
                              folder.load_json(need[0]), folder.load_json(need[1]), text)
    print(f"{date}: " + "\n   ".join(log))
    for p in problems:
        print("   " + p)
    if problems:
        print(f"   not written: {len(problems)} prices are missing")
        return 1
    if not dry_run:
        folder.write_json(B / f"cur_{date}.json", cur, indent=1)
        print(f"   wrote {B / f'cur_{date}.json'}")
    return 0


if __name__ == "__main__":
    folder.utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("date")
    ap.add_argument("--dry-run", action="store_true", help="check only; curtext may be missing")
    a = ap.parse_args()
    sys.exit(run(folder.check_date(a.date), a.dry_run))
