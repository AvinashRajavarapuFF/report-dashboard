"""Tokens of a Platts OPR PDF: every text fragment with its page and position, and the Platts codes in the price pages.

Parsed pages are cached as JSON in the local cache folder (licensed content; local disk, never in git).
"""
import json
import re

from .folder import CACHE, pdf_path

CODE = re.compile(r"^[A-Z][A-Z0-9]{6}$")
NUM = re.compile(r"^[+-]?(\d[\d,]*)?\.?\d+\**$")
RNG = re.compile(r"^([+-]?\d[\d,]*\.?\d*)[–—/�-]([+-]?\d[\d,]*\.?\d*)\**$")


def iscode(t):
    return bool(CODE.match(t)) and (any(c.isdigit() for c in t) or t[-2:] in ("SZ", "CY", "RV"))


def frags(date):
    """[[ (y, x, text), ... ] per page] for OPR_<date>.pdf."""
    from pypdf import PdfReader

    pdf = pdf_path(date)
    if not pdf.exists():
        raise FileNotFoundError(f"{pdf} is missing; fetch it first (opr/fetch.py {date})")
    cp = CACHE / f"frags_{date}_{pdf.stat().st_size}.json"
    if cp.exists():
        return json.loads(cp.read_text(encoding="utf-8"))
    pages = []
    for pg in PdfReader(str(pdf)).pages:
        out = []

        def v(text, cm, tm, fd, fs):
            if text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                out.append([round(y, 1), round(x, 1), text])

        try:
            pg.extract_text(visitor_text=v)
        except Exception:
            pass
        pages.append(out)
    CACHE.mkdir(parents=True, exist_ok=True)
    s = json.dumps(pages, ensure_ascii=False)
    cp.write_text(s, encoding="utf-8")
    return json.loads(s)


def num(t):
    t = t.replace(",", "").rstrip("*")
    if t.startswith("+"):
        t = t[1:]
    return float(t)


class Doc:
    def __init__(self, date):
        self.date = date
        self.pages = frags(date)
        self.toks = []  # (page, y, x, fragidx, token)
        for pi, fr in enumerate(self.pages):
            for fi, (y, x, t) in enumerate(fr):
                for tk in t.split():
                    self.toks.append((pi + 1, y, x, fi, tk))
        # price page range: EIA heading page .. last Feeder/Futures settlements heading page
        lo = hi = None
        for pi, fr in enumerate(self.pages):
            for y, x, t in fr:
                if re.match(r"\s*EIA weekly summary, \w+ \d+\s*$", t) and lo is None:
                    lo = pi + 1
                if re.match(r"\s*(Futures settlements, \w+ \d+|Platts Weekly Feeder Crudes: .*\d{4})\s*$", t):
                    hi = pi + 1
        self.lo, self.hi = lo or 1, hi or len(self.pages)
        self.idx = {}
        for i, (p, y, x, fi, t) in enumerate(self.toks):
            if iscode(t) and self.lo <= p <= self.hi:
                self.idx.setdefault(t, []).append(i)

    def after(self, code, occ=0, pagefilter=None):
        L = self.idx.get(code)
        if not L:
            return None
        cands = [i for i in L if (pagefilter is None or pagefilter(self.toks[i][0]))]
        if not cands:
            return None
        i = cands[occ] if occ < len(cands) else cands[0]
        p, y, x, fi, _ = self.toks[i]
        out = []
        j = i + 1
        while j < len(self.toks):
            p2, y2, x2, fi2, t = self.toks[j]
            if p2 != p or abs(y2 - y) > 3 or iscode(t):
                break
            if NUM.match(t) or RNG.match(t) or t.startswith("NA") or t in ("–",):
                out.append(t)
            else:
                break
            j += 1
        return dict(page=p, y=y, x=x, toks=out, i=i)

    def label(self, code, occ=0):
        L = self.idx.get(code)
        if not L:
            return None
        i = L[occ]
        p, y, x, fi, _ = self.toks[i]
        fr = self.pages[p - 1]
        cands = [f for f in fr[:fi] if abs(f[0] - y) <= 3 and f[1] < x]
        return cands[-1][2].strip() if cands else None


def generic(toks):
    """returns value, low, high, change, rest"""
    low = high = None
    rest = list(toks)
    if rest and RNG.match(rest[0]):
        m = RNG.match(rest[0])
        try:
            low, high = num(m.group(1)), num(m.group(2))
        except Exception:
            low = high = None
        rest = rest[1:]
    vals = []
    for t in rest:
        if t.startswith("NA"):
            vals.append(None)
        elif RNG.match(t) and not NUM.match(t):
            vals.append(t)
        else:
            vals.append(num(t))
    v = vals[0] if vals else None
    c = vals[1] if len(vals) > 1 else None
    return v, low, high, c, vals[2:]
