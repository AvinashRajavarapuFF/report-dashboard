"""Crude differentials block for the Analytics tab: each grade against its benchmark, as printed."""
import re

from .prices_parser import Src, mid_chg_raw, num

ITEMS = [("Oseberg vs fwd Dtd", "AAGXF00", "North Sea"),
         ("Bonny Light vs fwd Dtd", "AAGXL00", "West Africa"),
         ("Murban vs Dubai", "AARBZ00", "Asia Pacific/ME spot crude"),
         ("WTI Midland FOB NS vs fwd Dtd", "ALNDB00", "North Sea"),
         ("Forties vs fwd Dtd", "AAGWZ00", "North Sea"),
         ("Johan Sverdrup vs fwd Dtd", "AJSVB00", "North Sea"),
         ("CPC Blend CIF vs fwd Dtd", "AAHPL00", "Mediterranean"),
         ("Flotta Gold vs fwd Dtd", "AAGXH00", "North Sea"),
         ("Mars vs WTI ({m})", "AAGWH00", "United States"),
         ("Urals (Med) vs fwd Dtd", "AAGXX00", "Mediterranean"),
         ("WCS ex-Cushing vs WTI CMA", "AAWTZ00", "United States"),
         ("Upper Zakum vs Dubai", "DBDUZ00", "Asia Pacific/ME spot crude"),
         ("Al Shaheen vs Dubai", "AAPEW00", "Asia Pacific/ME spot crude")]


def mk(date, src=None):
    """-> (block, [labels not found])"""
    s = src or Src(date)
    items = []
    miss = []
    for lab, code, sec in ITEMS:
        c = s.find(code)
        if not c:
            miss.append(lab)
            continue
        a = s.toks(c)
        m, ch = mid_chg_raw(a["toks"])
        if m is None or m.startswith("NA"):
            miss.append(lab)
            continue
        if "{m}" in lab:
            mm = re.findall(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b", s.label(c) or "")
            lab = lab.format(m=mm[0] if mm else "Jan")
        items.append(dict(label=lab, v=num(m), c=(num(ch) if ch and not ch.startswith("NA") else None),
                          src="%s, p.%d" % (sec, a["page"])))
    items.sort(key=lambda x: -x["v"])
    return dict(title="Crude differentials as printed ($/b)",
                sub="Each grade against the benchmark named in the OPR (fwd Dated Brent, Dubai or WTI). Hover for day change.",
                unit="$/b", items=items), miss
