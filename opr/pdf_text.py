"""Write an OPR issue's page text to one file, and say which pages hold the articles to use.

    python opr/pdf_text.py <date>

Writes <local cache>/pages_<date>.txt with a "=====PAGE n=====" line before each page, then prints the sections and
the page each starts on (from the headings in the PDF), which ones to leave out, and where Subscriber Notes begins.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from oprlib import folder  # noqa: E402

SECTIONS = ["International Crude", "Americas Crude", "Gasoline", "Jet", "Diesel", "Marine Fuel", "Resid",
            "Feedstocks", "Gas Liquids", "Tankers", "News", "Refinery updates", "Subscriber Notes"]
LEAVE_OUT = {"marine fuel", "resid", "feedstocks", "gas liquids"}


def page_texts(date: str) -> list[str]:
    """Plain text of every page (cached)."""
    from pypdf import PdfReader

    pdf = folder.pdf_path(date)
    if not pdf.exists():
        raise SystemExit(f"{pdf} is missing; fetch it first: python opr/fetch.py {date}")
    cp = folder.CACHE / f"pages_{date}_{pdf.stat().st_size}.json"
    if cp.exists():
        return folder.load_json(cp)
    pages = [(p.extract_text() or "") for p in PdfReader(str(pdf)).pages]
    folder.write_json(cp, pages, indent=None)
    return pages


def section_map(pages: list[str]) -> list[tuple[str, int]]:
    """[(section, first page)] in page order, from page 3 on (pages 1-2 hold the front page and the contents),
    up to Subscriber Notes."""
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    for n, text in enumerate(pages[2:], start=3):
        for line in text.splitlines():
            name = line.strip()
            hit = next((s for s in SECTIONS if s.lower() == name.lower()), None)
            if hit and hit not in seen:
                seen.add(hit)
                out.append((hit, n))
        if "Subscriber Notes" in seen:
            break
    return out


def stop_page(pages: list[str]) -> int:
    """Page of the Subscriber Notes heading (articles end at that heading), else the page before the price tables."""
    for s, n in section_map(pages):
        if s == "Subscriber Notes":
            return n
    for n, text in enumerate(pages, start=1):
        if "EIA weekly summary" in text:
            return n - 1
    return len(pages)


def main(date: str) -> int:
    pages = page_texts(date)
    out = folder.CACHE / f"pages_{date}.txt"
    out.write_text("".join(f"\n=====PAGE {n}=====\n{t}" for n, t in enumerate(pages, start=1)), encoding="utf-8")
    found = folder.read_issue(folder.pdf_path(date))
    head = f"Volume {found[0]} / Issue {found[1]} / {found[2]}" if found else "no issue line on page 1"
    print(f"OPR {date}: {len(pages)} pages ({head})")
    print(f"Page text: {out}")
    parts = []
    for s, n in section_map(pages):
        note = " (leave out)" if s.lower() in LEAVE_OUT else " (stop: not included)" if s == "Subscriber Notes" else ""
        parts.append(f"{s} p.{n}{note}")
    print("Sections from page 3: " + ", ".join(parts))
    print(f"Write articles from page 1 up to the Subscriber Notes heading (page {stop_page(pages)}). Page 1 is the front "
          f"page; its stories continue later in the PDF.")
    return 0


if __name__ == "__main__":
    folder.utf8_stdout()
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(folder.check_date(sys.argv[1])))
