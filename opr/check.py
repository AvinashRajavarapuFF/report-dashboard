"""Check an issue's article files against the PDF and the content rules, before they go into the app.

    python opr/check.py <date>

Checks <OPR folder>/_build/data/text_<date>.json (articles, charts, glossary) and _build/curtext_<date>.json
(headline lines and watch-list): file format, issue number, sections left out, page numbers, every quote word for word
in the PDF, and only <b> tags in the text shown as HTML. Prints ERROR lines (must fix) and WARN lines (look again), and
exits 1 if there is any ERROR. The rules are in .claude/skills/add-opr/references/articles.md.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import folder  # noqa: E402
from pdf_text import page_texts, stop_page  # noqa: E402

EXCLUDED = {"gas liquids", "marine fuel", "resid", "feedstocks", "subscriber notes"}
KNOWN = ["News", "International Crude", "Americas Crude", "Gasoline", "Jet", "Diesel", "Tankers", "Refinery updates"]
EXCLUDED_WORDS = re.compile(r"\b(naphtha|VGO|vacuum gasoil|fuel oil|bunker|LPG|propane|butane|NGL|resid)\b", re.I)
ARTICLE_KEYS = {"section": str, "title": str, "pages": list, "region": str, "impact": str, "impact_reason": str,
                "opr_bullets": list, "key_points": list, "prices": list, "quotes": list, "trader_watch": list}
PRICE_KEYS = ("label", "value", "unit", "change", "note")
TAG = re.compile(r"<[^>]*>")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def norm(s: str) -> str:
    """Same text, ignoring typography: quote marks, dashes, accents, soft hyphens, spacing."""
    s = s.replace("­", "").replace("…", "...").replace(" ", " ")
    s = re.sub("[‘’‚‛′`]", "'", s)
    s = re.sub("[“”„‟″]", '"', s)
    s = re.sub("[‐‑‒–—―−]", "-", s)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()


# page furniture printed between the two halves of a sentence that runs over a page break
FURNITURE = re.compile(r"^\s*(©\s?\d{4} .*|Platts Oilgram Price Report.*|\d{1,3}|www\.spglobal\.com/\S*|ISSN: .*)\s*$",
                       re.M)


class Haystack:
    """The PDF text, in three spellings of line-end hyphens, for word-for-word checks."""

    def __init__(self, pages: list[str]):
        text = FURNITURE.sub("", "\n".join(pages))
        self.variants = [norm(text), norm(re.sub(r"-\n", "", text)), norm(re.sub(r"-\n", "-", text))]
        self.lower = [v.lower() for v in self.variants]

    def has(self, s: str) -> bool:
        """Word for word, allowing the text to continue after a column or page break or a "continued on page N" jump
        (at most 4 pieces, in order, each piece but the last at least 20 characters). It catches changed, added or
        reordered words; it cannot tell a break from words skipped between long pieces (the rules require '...')."""
        s = norm(s)
        return any(s in v or _pieces(s, v) for v in self.variants)

    def has_ignoring_case(self, s: str) -> bool:
        s = norm(s).lower()
        return any(s in v or _pieces(s, v) for v in self.lower)

    def has_number(self, n: str) -> bool:
        plain = n.replace(",", "")
        return any(n in v or plain in v.replace(",", "") for v in self.variants)


def _pieces(s: str, hay: str, max_pieces: int = 4) -> bool:
    if len(s) < 30:
        return False
    pos, rest = 0, s
    for _ in range(max_pieces):
        lo, hi, at = 0, len(rest), -1          # longest prefix of rest found in hay[pos:end]
        while lo < hi:
            mid = (lo + hi + 1) // 2
            i = hay.find(rest[:mid], pos)
            if i >= 0:
                lo, at = mid, i
            else:
                hi = mid - 1
        if lo == len(rest):
            return True
        if lo < 20 or at < 0:
            return False
        pos = at + lo
        rest = rest[lo:].lstrip()
    return False


def quote_fragments(text: str) -> list[str]:
    """A quote may skip words with '...'; each part must be in the PDF."""
    t = norm(text).strip(" \"'")
    return [p.strip(" \"',;:") for p in re.split(r"\.\.\.|\[\.\.\.\]", t) if len(p.strip(" \"',;:")) >= 3]


def check(date: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []
    text_p = folder.DATA / f"text_{date}.json"
    cur_p = folder.BUILD / f"curtext_{date}.json"
    pdf = folder.pdf_path(date)
    if not pdf.exists():
        return [f"{pdf} is missing"], []
    pages = page_texts(date)
    hay = Haystack(pages)
    last = stop_page(pages)
    issue = folder.read_issue(pdf)

    def load(p: Path):
        if not p.exists():
            errors.append(f"{p.name} is missing")
            return None
        b = p.read_bytes()
        if b[:3] == b"\xef\xbb\xbf":
            errors.append(f"{p.name} starts with a byte-order mark; save it as UTF-8 without BOM")
        try:
            return json.loads(b.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            errors.append(f"{p.name} is not valid JSON: {e}")
            return None

    t = load(text_p)
    if isinstance(t, dict):
        for k, typ in (("issue", dict), ("articles", list), ("charts", list), ("glossary_terms", list)):
            if not isinstance(t.get(k), typ):
                errors.append(f"text: '{k}' must be a {typ.__name__}")
        iss = t.get("issue") if isinstance(t.get("issue"), dict) else {}
        if issue and (iss.get("date"), iss.get("volume"), iss.get("issue")) != (issue[2], issue[0], issue[1]):
            errors.append(f"text: issue is {iss}, the PDF says date {issue[2]}, volume {issue[0]}, issue {issue[1]}")
        arts = t.get("articles") if isinstance(t.get("articles"), list) else []
        if not arts:
            errors.append("text: no articles")
        elif len(arts) < 10:
            warns.append(f"text: only {len(arts)} articles; an issue usually has 20 or more")
        order: list[str] = []
        for i, a in enumerate(arts, start=1):
            where = f"article {i}"
            if not isinstance(a, dict):
                errors.append(f"{where}: not an object")
                continue
            where = f"article {i} ({str(a.get('title'))[:60]})"
            for k, typ in ARTICLE_KEYS.items():
                if not isinstance(a.get(k), typ):
                    errors.append(f"{where}: '{k}' must be a {typ.__name__}")
            extra = set(a) - set(ARTICLE_KEYS)
            if extra:
                warns.append(f"{where}: unknown fields {sorted(extra)} are ignored")
            sec = str(a.get("section") or "").strip()
            if sec.lower() in EXCLUDED:
                errors.append(f"{where}: section '{sec}' is left out of the dashboards; remove this article")
            elif sec not in KNOWN:
                warns.append(f"{where}: section '{sec}' is not one of {KNOWN}")
            if order and order[-1] != sec and sec in order and sec != "News":  # News: front page, then its section
                warns.append(f"{where}: section '{sec}' appears again after '{order[-1]}'; keep each section together")
            if not order or order[-1] != sec:
                order.append(sec)
            if EXCLUDED_WORDS.search(str(a.get("title") or "")):
                warns.append(f"{where}: the title mentions a left-out market (naphtha, VGO, fuel oil, LPG...); keep it "
                             f"only if the article is about crude, gasoline, jet, diesel, tankers or refineries")
            if a.get("impact") not in ("high", "medium", "low"):
                errors.append(f"{where}: impact must be high, medium or low")
            pg = a.get("pages") if isinstance(a.get("pages"), list) else []
            if not pg or not all(isinstance(p, int) and 1 <= p <= len(pages) for p in pg):
                errors.append(f"{where}: pages must be page numbers between 1 and {len(pages)}, got {pg}")
            elif max(pg) > last:
                warns.append(f"{where}: page {max(pg)} is after Subscriber Notes (page {last})")
            for k in ("opr_bullets", "key_points", "trader_watch"):
                if isinstance(a.get(k), list) and not all(isinstance(x, str) and x.strip() for x in a[k]):
                    errors.append(f"{where}: every item of '{k}' must be non-empty text")
            if isinstance(a.get("key_points"), list) and not a["key_points"]:
                errors.append(f"{where}: key_points is empty")
            for p in a.get("prices") if isinstance(a.get("prices"), list) else []:
                if not isinstance(p, dict) or set(p) != set(PRICE_KEYS):
                    errors.append(f"{where}: each price needs exactly {list(PRICE_KEYS)}")
                    continue
                if not all(p[k] is None or isinstance(p[k], str) for k in PRICE_KEYS) or not p["label"] or not p["value"]:
                    errors.append(f"{where}: price fields are text (or null for change/note/unit): {p}")
                    continue
                for n in NUMBER.findall(p["value"]):
                    if not hay.has_number(n):
                        warns.append(f"{where}: price '{p['label']}' value {n} is not printed in the PDF")
            for q in a.get("quotes") if isinstance(a.get("quotes"), list) else []:
                if not isinstance(q, dict) or set(q) != {"text", "speaker"} or not q.get("text") or not q.get("speaker"):
                    errors.append(f"{where}: each quote needs 'text' and 'speaker'")
                    continue
                for frag in quote_fragments(q["text"]):
                    if not hay.has(frag):
                        if hay.has_ignoring_case(frag):
                            warns.append(f"{where}: quote differs from the PDF in capital letters only: \"{frag[:80]}\"")
                        else:
                            errors.append(f"{where}: quote is not word for word in the PDF: \"{frag[:100]}\"")
        for i, c in enumerate(t.get("charts") if isinstance(t.get("charts"), list) else [], start=1):
            if (not isinstance(c, dict) or not isinstance(c.get("title"), str) or not isinstance(c.get("page"), int)
                    or not isinstance(c.get("message"), str) or not (c.get("latest_values") is None
                                                                     or isinstance(c.get("latest_values"), str))):
                errors.append(f"chart {i}: needs title (text), page (number), message (text), latest_values (text or null)")
            elif EXCLUDED_WORDS.search(c["title"]):
                warns.append(f"chart {i} ({c['title'][:60]}): about a left-out market?")
        gl = t.get("glossary_terms") if isinstance(t.get("glossary_terms"), list) else []
        if any(not isinstance(g, dict) or set(g) != {"term", "full_form", "definition"} for g in gl):
            errors.append("glossary: each term needs exactly term, full_form, definition")
        if len(gl) < 20:
            warns.append(f"glossary: only {len(gl)} terms; aim for 40 or more")
    ct = load(cur_p)
    if isinstance(ct, dict):
        il, ld, wl = ct.get("indexLead"), ct.get("lead"), ct.get("watch")
        if not (isinstance(il, list) and 3 <= len(il) <= 5 and all(isinstance(x, str) and x.strip() for x in il)):
            errors.append("curtext: indexLead must be 3 to 5 lines of text")
        elif any("<" in x for x in il):
            errors.append("curtext: indexLead is plain text (no HTML tags)")
        if not (isinstance(ld, list) and 2 <= len(ld) <= 5 and all(isinstance(x, str) and x.strip() for x in ld)):
            errors.append("curtext: lead must be 2 to 5 paragraphs of text")
        if not (isinstance(wl, list) and 5 <= len(wl) <= 10 and all(
                isinstance(w, dict) and set(w) == {"text", "src"} and isinstance(w["text"], str)
                and isinstance(w["src"], str) and re.match(r"^p\.\s?\d", w["src"]) for w in wl)):
            errors.append("curtext: watch must be 5 to 10 items of {text, src}, src like 'p.3' or 'p.1, 17'")
        shown = [x for x in (ld if isinstance(ld, list) else []) if isinstance(x, str)]
        shown += [w["text"] for w in (wl if isinstance(wl, list) else []) if isinstance(w, dict) and isinstance(w.get("text"), str)]
        for s in shown:
            bad = [m for m in TAG.findall(s) if m not in ("<b>", "</b>")]
            if bad:
                errors.append(f"curtext: only <b> and </b> tags are allowed, found {bad[:3]}")
        for s in shown + [x for x in (il if isinstance(il, list) else []) if isinstance(x, str)]:
            for n in NUMBER.findall(TAG.sub("", s)):
                if len(n.replace(",", "").replace(".", "")) >= 2 and not hay.has_number(n):
                    warns.append(f"curtext: number {n} is not printed in the PDF: \"{TAG.sub('', s)[:80]}\"")
    return errors, warns


def run(date: str) -> int:
    errors, warns = check(date)
    for w in warns:
        print("  WARN ", w)
    for e in errors:
        print("  ERROR", e)
    print(f"{date}: " + (f"{len(errors)} errors, {len(warns)} warnings" if errors else
                         f"OK ({len(warns)} warnings to look at)" if warns else "OK"))
    return 1 if errors else 0


if __name__ == "__main__":
    folder.utf8_stdout()
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    d = folder.check_date(sys.argv[1])
    if not folder.pdf_path(d).exists():
        print(f"{folder.pdf_path(d)} is missing; fetch it first: python opr/fetch.py {d}")
        sys.exit(1)
    sys.exit(run(d))
