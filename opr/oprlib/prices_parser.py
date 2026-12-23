"""Read one OPR issue's price tables from its PDF, by Platts code, using layout/prices_layout.json.

The layout lists every table and row to read (names, codes, units) and how to rebuild each row's note from the new PDF.
It holds no prices. Gas liquids, marine fuel and resid rows are not in it.
"""
import re

from .folder import LAYOUT, issue_label, load_json
from .pdftok import NUM, RNG, Doc, generic, iscode, num  # noqa: F401  (num is used by diffs)

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
# rows printed NA in the layout's reference issue that the parser adds when a later issue prints them
OPTIONAL = [("AAPLD00", "Asia, {date} - Singapore", "Naphtha pap. (bal month)", "PAAAQ00")]


class ParseError(Exception):
    pass


def load_layout():
    return load_json(LAYOUT / "prices_layout.json")


def raw(t):
    return t.rstrip("*")


def mid_chg_raw(toks):
    """raw strings of mid and change for a code's token list (generic layout)"""
    r = list(toks)
    if r and (r[0] in ("–", "-")):
        r = r[1:]
    if r and RNG.match(r[0]) and not NUM.match(r[0]):
        r = r[1:]
    m = raw(r[0]) if r else None
    c = raw(r[1]) if len(r) > 1 else None
    return m, c


def fnum(s):
    if s is None or s.startswith("NA"):
        return None
    return num(s)


def norm(x):
    return x.lstrip("+")


class Src:
    def __init__(self, date):
        self.d = Doc(date)
        self.date = date

    def find(self, code):
        d = self.d
        for c in [code, code.replace("0", "O"), code.replace("O", "0")]:
            if c in d.idx:
                return c
        # single char swaps O<->0
        for i, ch in enumerate(code):
            if ch in "0O":
                c = code[:i] + ("O" if ch == "0" else "0") + code[i + 1:]
                if c in d.idx:
                    return c
        return None

    def toks(self, code):
        return self.d.after(code)

    def rowcodes(self, code):
        """codes on same row (page,y within 3) as code -> {code: toks}"""
        d = self.d
        i = d.idx[code][0]
        p, y, x, fi, _ = d.toks[i]
        out = {}
        for c, L in d.idx.items():
            for j in L:
                pj, yj, xj, _, _ = d.toks[j]
                if pj == p and abs(yj - y) <= 3 and c != code:
                    a = d.after(c)
                    out[c] = a["toks"] if a else []
        return out

    def label(self, code):
        return self.d.label(code)


def render_note(parts, src, primary_code, ptoks, issues):
    """parts: ['s', text] | ['sec', code, has_change] | ['slot', code, k, plus] -> note text from this PDF."""
    if parts is None:
        return None
    out = ""
    for p in parts:
        if p[0] == "s":
            out += p[1]
        elif p[0] == "sec":
            c = src.find(p[1])
            if not c:
                issues.append("note code %s missing" % p[1])
                out += p[1] + " NA"
                continue
            a = src.toks(c)
            m, ch = mid_chg_raw(a["toks"])
            out += c + " " + (m or "NA") + ((" (" + (ch or "NA") + ")") if p[2] else "")
        elif p[0] == "slot":
            c, k = p[1], p[2]
            if c == primary_code:
                tk = ptoks
            else:
                cc = src.find(c)
                tk = src.toks(cc)["toks"] if cc else []
                if not cc:
                    issues.append("note slot code %s missing" % c)
            v = raw(tk[k]) if k < len(tk) else "NA"
            if k >= len(tk):
                issues.append("note slot %s[%d] missing" % (c, k))
            out += v
    return out


def kind_of(tname):
    if tname.startswith("Futures settlements"):
        return "fut"
    if tname.startswith("EIA weekly"):
        return "eia"
    if tname.startswith("Spot tanker"):
        return "tank"
    if tname.startswith("Platts Weekly Feeder"):
        return "feed"
    return "gen"


def parse_vals(kind, toks, code):
    t = [x for x in toks]
    if kind == "fut":
        f = [fnum(raw(x)) if not x.startswith("NA") else None for x in t]
        if code.endswith("000") and not code.startswith("AMIF"):  # total
            return None, None, None, None
        if len(f) >= 4:
            return f[0], f[2], f[3], f[1]
        if len(f) == 3:
            return f[0], None, None, f[1]
        if len(f) == 2:
            return f[0], None, None, f[1]
        if len(f) == 1:
            return f[0], None, None, None
        return None, None, None, None
    if kind == "eia":
        f = [fnum(raw(x)) for x in t]
        if len(f) >= 3:
            return f[0], None, None, f[1]
        return (f[0] if f else None), None, None, None
    if kind in ("tank", "feed"):
        return (fnum(raw(t[0])) if t else None), None, None, None
    if t and t[0] in ("–", "-"):
        t = t[1:]
    if t and t[0].startswith("NA"):
        return None, None, None, None
    v, lo, hi, c, rest = generic(t)
    return v, lo, hi, c


def headings(src):
    """EIA report date, EIA week, its year-ago label, and the feeder-crudes heading, as printed in this issue."""
    eia = eiawk = eialab = feed = None
    for fr in src.d.pages:
        for y, x, t in fr:
            m = re.match(r"\s*EIA weekly summary, (\w+ \d+)\s*$", t)
            if m:
                eia = m.group(1)
            m = re.match(r"\s*(\S+)\s+on week\s+(\S+)\s*$", t)
            if m:
                eiawk = m.group(1)
                eialab = m.group(2)
            m = re.match(r"\s*Platts Weekly Feeder Crudes: (.+?)\s*$", t)
            if m and "...." not in t:
                feed = m.group(1)
    return eia, eiawk, eialab, feed


def build(date, layout=None):
    """-> ({issue_date, tables, glossary_terms}, [notes to review])"""
    L = layout or load_layout()
    src = Src(date)
    eia, eiawk, eialab, feed = headings(src)
    if not eia or not eiawk:
        raise ParseError("no 'EIA weekly summary' heading or week line in this PDF; is it an Oilgram Price Report?")
    issues = []
    tables = []
    for tt in L["tables"]:
        kind = tt["kind"]
        if kind == "eia":
            name = tt["name"].replace("{eia}", eia)
        elif kind == "feed":
            if not feed:
                issues.append("no feeder table")
                continue
            name = tt["name"].replace("{feed}", feed)
        else:
            name = tt["name"].replace("{date}", issue_label(date))
        rows = []
        page = None
        for r in tt["rows"]:
            c = src.find(r["code"])
            if not c:
                issues.append("MISSING %s | %s | %s" % (name, r["name"], r["code"]))
                continue
            a = src.toks(c)
            ptoks = a["toks"]
            if page is None:
                page = a["page"]
            v, lo, hi, ch = parse_vals(kind, ptoks, c)
            rn = r["name"]
            # month-dependent names: compare the reference issue's printed label with this issue's
            l21 = r["label"] or ""
            ln = src.label(c) or ""
            if kind == "fut" and rn not in ("Total",) and not rn.startswith("Murban vs"):
                rn = ln.strip() or rn
            elif r["code"] == "AAEUQ00":
                rn = "OPEC basket " + ln.strip()
            elif (" ".join(l21.split()) == " ".join(r["name"].split()) and " ".join(ln.split()) != " ".join(l21.split())
                  and ln.strip()):
                rn = " ".join(ln.split())
                issues.append("RENAMED %s | %s -> %s" % (name, r["name"], rn))
            else:
                m21 = re.findall(r"\b(%s)\b" % MONTHS, l21)
                mn = re.findall(r"\b(%s)\b" % MONTHS, ln)
                if m21 and mn and m21 != mn and len(m21) == len(mn):
                    for a_, b_ in zip(m21, mn):
                        if a_ != b_ and re.search(r"\b%s\b" % a_, rn):
                            rn = re.sub(r"\b%s\b" % a_, b_, rn, count=1)
                    issues.append("RENAMED %s | %s -> %s" % (name, r["name"], rn))
            # note
            if kind == "fut":
                if c.endswith("000") and not c.startswith("AMIF"):
                    note = "Vol %s" % raw(ptoks[0]) if ptoks else None
                    j = a["i"] + 1 + len(ptoks)
                    nx = src.d.toks[j][4] if j < len(src.d.toks) else ""
                    if iscode(nx):
                        sa = src.toks(nx)
                        note += "; PNT %s %s" % (nx, raw(sa["toks"][0]) if sa["toks"] else "NA")
                elif c.startswith("XDOA"):
                    note = "Vol %s" % raw(ptoks[2]) if len(ptoks) > 2 else None
                elif c == "AMIFB00":
                    lab = src.label("AMIFA00") or "Feb 27"
                    note = re.sub(r"\(\w+ \d+\)", "(%s)" % lab.strip(), r["note_text"]) if r.get("note_text") else None
                elif c.startswith("AMIF"):
                    note = r.get("note_text")
                else:
                    note = ("Vol %s; OI %s" % (raw(ptoks[4]), raw(ptoks[5]))) if len(ptoks) >= 6 else r.get("note_text")
            elif kind == "eia":
                note = ("%s: %s" % (eialab, raw(ptoks[-1]))) if len(ptoks) >= 2 else None
            elif kind == "tank":
                note = render_note(r.get("note_parts"), src, c, ptoks, issues)
                star = ptoks and ptoks[0].endswith("*")
                if note:
                    note = note.replace("*value in lumpsum; ", "")
                    if star:
                        note = "*value in lumpsum; " + note
            else:
                note = render_note(r.get("note_parts"), src, c, ptoks, issues)
                # unsigned non-zero change => printed in red
                chraw = None
                if kind == "gen":
                    _, chraw = mid_chg_raw(ptoks)
                if chraw and re.match(r"^\d", chraw) and float(chraw) != 0:
                    add = "change printed as %s without sign (shown in red)" % chraw
                    note = (note + "; " + add) if note else add
                    issues.append("UNSIGNED change %s | %s | %s" % (name, rn, chraw))
            if v is None and kind not in ("fut",):
                note = "NA"
                lo = hi = ch = None
                issues.append("NA %s | %s" % (name, rn))
            rows.append(dict(name=rn, code=c, value=v, low=lo, high=hi, change=ch, unit=r["unit"], note=note))
        for oc, otab, oname, before in OPTIONAL:
            if tt["name"] == otab and src.find(oc):
                a = src.toks(src.find(oc))
                v, lo, hi, ch = parse_vals(kind, a["toks"], oc)
                if v is not None:
                    k = [i for i, x in enumerate(rows) if x["code"] == before]
                    k = k[0] if k else len(rows)
                    rows.insert(k, dict(name=oname, code=src.find(oc), value=v, low=lo, high=hi, change=ch, unit=None,
                                        note=None))
                    issues.append("ADDED %s | %s %s" % (name, oname, a["toks"]))
        if rows:
            td = dict(name=name, page=page, group=tt["group"], unit=tt["unit"])
            if "columns_note" in tt:
                td["columns_note"] = tt["columns_note"].replace("{eiawk}", eiawk).replace("{eialab}", eialab or "")
            td["rows"] = rows
            tables.append(td)
    return dict(issue_date=date, tables=tables, glossary_terms=L["glossary_terms"]), issues
