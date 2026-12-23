"""Maintainers only: rebuild prices_layout.json from a reference issue.

    python opr/layout/compile_layout.py <date> <prices_<date>.json checked by hand>

Needed only when Platts changes its price tables (opr/prices.py then reports MISSING codes). The reference issue's PDF
must be in the OPR folder. The layout keeps table and row names, Platts codes, units, each row's printed label, and how
to rebuild each note from a new PDF (numbers become slots). It holds no prices, so it can be in git.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from oprlib.folder import LAYOUT, issue_label, load_json, utf8_stdout, write_json  # noqa: E402
from oprlib.prices_parser import Src, kind_of  # noqa: E402

STATIC_NOTE_CODES = {"AAEUQ00", "PJGL000", "PJGLO00", "AMIFB00"}
SECRE = re.compile(r"\b([A-Z][A-Z0-9]{6})\b (-?[\d.]+)( \(([+-]?[\d.]+)\))?")
FREENUM = re.compile(r"(?<![\w.])([+-]?\d+(?:\.\d+)?)(?![\w.])")
REDNOTE = re.compile(r"; change printed as [\d.]+ without sign \(shown in red\)|"
                     r"^change printed as [\d.]+ without sign \(shown in red\)$")
UNLEARNED = []


def raw(t):
    return t.rstrip("*")


def norm(x):
    return x.lstrip("+")


def learn_note(tsrc, row, ptoks):
    """Turn the reference note into parts: ('s', text) | ('sec', code, has_change) | ('slot', code, k, plus)."""
    note = row["note"]
    if not note or row["code"] in STATIC_NOTE_CODES:
        return [("s", note)] if note else None
    note = REDNOTE.sub("", note)
    if note == "":
        return None
    parts = []
    pos = 0
    rc = None
    used = set()

    def slot_for(numstr, after_idx):
        nonlocal rc
        cands = [(row["code"], ptoks)]
        if rc is None:
            pc = tsrc.find(row["code"])
            rc = tsrc.rowcodes(pc)
            lab = (tsrc.label(pc) or "").strip()
            pg = tsrc.d.toks[tsrc.d.idx[pc][0]][0]
            for c2, L2 in tsrc.d.idx.items():
                if c2 == pc or c2 in rc:
                    continue
                if tsrc.d.toks[L2[0]][0] == pg and (tsrc.label(c2) or "").strip() == lab and lab:
                    a2 = tsrc.d.after(c2)
                    rc[c2] = a2["toks"] if a2 else []
        cands += list(rc.items())
        for c, tk in cands:
            for k, t in enumerate(tk):
                if (c, k) in used:
                    continue
                if norm(raw(t)) == norm(numstr):
                    used.add((c, k))
                    return (c, k)
        return None

    for m in SECRE.finditer(note):
        seg = note[pos:m.start()]
        parts += free_parts(seg, slot_for)
        parts.append(("sec", m.group(1), m.group(3) is not None))
        pos = m.end()
    parts += free_parts(note[pos:], slot_for)
    return parts


def free_parts(seg, slot_for):
    out = []
    pos = 0
    for m in FREENUM.finditer(seg):
        sl = slot_for(m.group(1), None)
        if not sl and "." in m.group(1):
            UNLEARNED.append((seg, m.group(1)))
        if sl:
            out.append(("s", seg[pos:m.start()]))
            out.append(("slot", sl[0], sl[1], m.group(1).startswith("+")))
            pos = m.end()
    out.append(("s", seg[pos:]))
    return [p for p in out if not (p[0] == "s" and p[1] == "")]


def compile_layout(ref_date, prices_path):
    T = load_json(Path(prices_path))
    tsrc = Src(ref_date)
    lbl = issue_label(ref_date)
    tables = []
    for tt in T["tables"]:
        kind = kind_of(tt["name"])
        name = tt["name"]
        if kind == "eia":
            name = re.sub(r"EIA weekly summary, \w+ \d+", "EIA weekly summary, {eia}", name)
        elif kind == "feed":
            name = re.sub(r"Feeder Crudes: .*? - (US .*)$", lambda m: "Feeder Crudes: {feed} - " + m.group(1), name)
        else:
            name = name.replace(lbl, "{date}")
        out = dict(name=name, kind=kind, group=tt["group"], unit=tt["unit"])
        if "columns_note" in tt:
            cn = tt["columns_note"]
            if kind == "eia":
                cn = re.sub(r"week \S+; change on week; note=year ago \S+",
                            "week {eiawk}; change on week; note=year ago {eialab}", cn)
            out["columns_note"] = cn
        rows = []
        rows_in = tt["rows"]["value"] if isinstance(tt["rows"], dict) else tt["rows"]
        for r in rows_in:
            c21 = tsrc.find(r["code"])
            if not c21:
                raise SystemExit(f"{r['code']} ({tt['name']} / {r['name']}) is not in the reference PDF")
            row = dict(name=r["name"], code=r["code"], unit=r["unit"], label=tsrc.label(c21))
            if kind == "fut":
                if r["code"].startswith("AMIF"):
                    nt = r["note"]
                else:
                    nt = r["note"] if r["note"] and not r["note"].startswith("Vol") else None
                if nt is not None:
                    row["note_text"] = nt
            elif kind in ("tank", "gen", "feed"):
                parts = None if (kind != "tank" and r["note"] == "NA") else learn_note(tsrc, r, tsrc.toks(c21)["toks"])
                if parts is not None:
                    row["note_parts"] = [list(p) for p in parts]
            rows.append(row)
        out["rows"] = rows
        tables.append(out)
    gl = T["glossary_terms"]
    gl = gl.get("value", gl) if isinstance(gl, dict) else gl
    return {
        "_about": ("Price tables the OPR tools read, in dashboard order. {date} = issue date ('Dec 22'), {eia}/{feed} "
                   "= dates printed in the EIA and feeder headings. label = how the row was labelled in the reference "
                   "issue (used to follow contract-month renames). note_parts rebuild a row's note from the new PDF: "
                   "['s', text] | ['sec', code, has_change] | ['slot', code, token_index, plus]. No prices."),
        "reference_issue": ref_date,
        "tables": tables,
        "glossary_terms": gl,
    }


def main():
    utf8_stdout()
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    layout = compile_layout(sys.argv[1], sys.argv[2])
    write_json(LAYOUT / "prices_layout.json", layout, indent=1)
    rows = sum(len(t["rows"]) for t in layout["tables"])
    print(f"wrote {LAYOUT / 'prices_layout.json'}: {len(layout['tables'])} tables, {rows} rows")
    if UNLEARNED:
        print("numbers left as text (check they are not prices):", UNLEARNED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
