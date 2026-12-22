"""OPR dashboard -> Excel workbook that reads like the dashboard.

One sheet per dashboard tab, in the same order as the dashboard's jump bar:
  Snapshot · Impact board · Analytics · Market voices · OPR flow · <one sheet per OPR section> · Price tables · Glossary
Charts sit inside their sheet next to their data (Analytics). Each sheet starts with the dashboard header.
Column widths and row heights are sized from the text they hold. Cells hold values (numbers stay numbers);
day changes use a number format with ▲/▼ and green/red, like the dashboard.
"""
from __future__ import annotations

import io
import math
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.marker import DataPoint
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.worksheet import Worksheet

from app.services import opr as oprs

# ---------------------------------------------------------------- look (the dashboard's light theme)

INK, INK2, ACCENT = "191919", "666666", "257DE0"
UP, DOWN = "006C10", "C42B2C"
SURFACE2, QUOTE_BG, GRID = "F3F4F6", "F1F6FD", "E7E7E7"
BADGE = {"high": ("FFFFFF", "DC3C3D"), "medium": ("0B0B0B", "F18A59"), "low": (INK, "E5E7EB")}
S1, S2, S3, S4 = "257DE0", "F47230", "00B894", "F2A600"

F_TITLE = Font(name="Calibri", size=16, bold=True, color=INK)
F_SUB = Font(name="Calibri", size=10, color=INK2)
F_H2 = Font(name="Calibri", size=13, bold=True, color=INK)
F_H3 = Font(name="Calibri", size=12, bold=True, color=INK)
F_SMALL = Font(name="Calibri", size=9, color=INK2)
F_LABEL = Font(name="Calibri", size=9, bold=True, color=INK2)
F_TH = Font(name="Calibri", size=10, bold=True, color=INK2)
F_BODY = Font(name="Calibri", size=11, color=INK)
F_BOLD = Font(name="Calibri", size=11, bold=True, color=INK)
F_KPI = Font(name="Calibri", size=20, bold=True, color=INK)
F_LINK = Font(name="Calibri", size=11, color=ACCENT, underline="single")
F_QUOTE = Font(name="Calibri", size=11, italic=True, color=INK)

WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")
RIGHT = Alignment(horizontal="right", vertical="top")
CENTER = Alignment(horizontal="center", vertical="center")
LINE = Side(style="thin", color=GRID)
B_BOTTOM = Border(bottom=LINE)
B_HEAD = Border(bottom=Side(style="medium", color=INK))

NUM = '#,##0.00##'
CHG = f'[Color10]"▲ +"#,##0.00##;[Red]"▼ −"#,##0.00##;"■ 0"'   # Color10 = dark green
HEADER_ROWS = 6        # title, issue line, portal link, blank, heading, sub-heading
SECTION_ORDER_FIXED =["Snapshot", "Impact board", "Analytics", "Market voices", "OPR flow"]
RANK = {"high": 0, "medium": 1, "low": 2}


def _txt(v):
    if isinstance(v, str):
        return ILLEGAL_CHARACTERS_RE.sub("", v)[:32_000]
    return v


def put(ws: Worksheet, r: int, c: int, v, font=F_BODY, align=TOP, fmt: str | None = None, fill: str | None = None,
        border=None):
    v = _txt(v)
    cell = ws.cell(row=r, column=c, value=v)
    if isinstance(v, str) and v.startswith("="):
        cell.data_type = "s"           # never a formula
    cell.font, cell.alignment = font, align
    if fmt and isinstance(v, (int, float)) and not isinstance(v, bool):
        cell.number_format = fmt
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    if border:
        cell.border = border
    return cell


def rich(segments: list[tuple[str, InlineFont | None]]) -> CellRichText:
    out = CellRichText()
    for text, font in segments:
        text = _txt(text)
        if text:
            out.append(TextBlock(font, text) if font else text)
    return out


_B = InlineFont(rFont="Calibri", sz=11, b=True, color=INK)
_N = InlineFont(rFont="Calibri", sz=11, color=INK)
_G = InlineFont(rFont="Calibri", sz=9, color=INK2)
_GI = InlineFont(rFont="Calibri", sz=10, i=True, color=INK2)


def html_rich(s: str) -> CellRichText:
    """'<b>x</b> y' -> rich text with x bold. Other tags dropped."""
    segs: list[tuple[str, InlineFont]] = []
    for part in re.split(r"(<b>.*?</b>)", s or "", flags=re.S):
        if part.startswith("<b>"):
            segs.append((oprs.plain(part[3:-4]), _B))
        elif part:
            segs.append((oprs.plain(part), _N))
    return rich(segs)


def link(ws: Worksheet, r: int, c: int, text: str, target: str, font=F_LINK, align=TOP):
    cell = put(ws, r, c, text, font=font, align=align)
    if target.startswith(("http://", "https://")):
        cell.hyperlink = target
    else:
        cell.hyperlink = Hyperlink(ref=cell.coordinate, location=target, display=text)
    return cell


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


# ---------------------------------------------------------------- sizing: widths from content, heights from wrap

def _plain_len_lines(v) -> list[int]:
    s = str(v) if not isinstance(v, (int, float)) else f"{v:,.4f}".rstrip("0").rstrip(".") + "  "
    return [len(line) for line in s.split("\n")]


class Sizer:
    """Collects fixed widths, then fits other columns to their content and every row to its wrapped text."""

    def __init__(self, ws: Worksheet, fixed: dict[int, float] | None = None, max_width: float = 60,
                 filter_row: int | None = None):
        self.ws, self.fixed, self.max_width = ws, dict(fixed or {}), max_width
        self.filter_row = filter_row     # header row with filter buttons: leave room for the ▼

    def run(self) -> None:
        ws = self.ws
        merged_cells: dict[tuple[int, int], tuple[int, int]] = {}
        for rng in ws.merged_cells.ranges:
            merged_cells[(rng.min_row, rng.min_col)] = (rng.min_col, rng.max_col)
            for row in range(rng.min_row, rng.max_row + 1):
                for col in range(rng.min_col, rng.max_col + 1):
                    if (row, col) != (rng.min_row, rng.min_col):
                        merged_cells[(row, col)] = (-1, -1)
        # 1. widths
        widths: dict[int, float] = {}
        for row in ws.iter_rows(min_row=HEADER_ROWS + 1):     # the sheet header overflows freely; it sets no width
            for c in row:
                if c.value is None or (c.row, c.column) in merged_cells or c.column in self.fixed:
                    continue
                size = (c.font.sz or 11) / 11 if c.font else 1
                bold = 1.08 if c.font and c.font.b else 1
                longest = max(_plain_len_lines(c.value))
                w = longest * size * bold + 2 + (6 if c.row == self.filter_row else 0)
                if c.alignment and c.alignment.wrap_text:
                    w = min(w, self.max_width)
                widths[c.column] = max(widths.get(c.column, 0), w)
        for col, w in widths.items():
            ws.column_dimensions[get_column_letter(col)].width = max(8.0, min(self.max_width, w))
        for col, w in self.fixed.items():
            ws.column_dimensions[get_column_letter(col)].width = w

        def width(col: int) -> float:
            return ws.column_dimensions[get_column_letter(col)].width or 8.43

        # 2. heights for rows holding wrapped text
        need: dict[int, float] = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                span = merged_cells.get((c.row, c.column))
                if span == (-1, -1):
                    continue
                size = (c.font.sz or 11) if c.font else 11
                line_h = size * 1.32 + 1
                if c.alignment and c.alignment.wrap_text:
                    w = sum(width(x) for x in range(span[0], span[1] + 1)) if span else width(c.column)
                    per_line = max(1.0, w * 1.0 * 11 / size)
                    lines = sum(max(1, math.ceil(n / per_line)) for n in _plain_len_lines(c.value))
                    h = lines * line_h + 4
                else:
                    h = line_h + 4
                need[c.row] = max(need.get(c.row, 0), h)
        for r, h in need.items():
            if h > 16:
                ws.row_dimensions[r].height = min(409, h)


# ---------------------------------------------------------------- common header (the dashboard's top bar)

class Book:
    def __init__(self, opr: dict):
        self.opr = opr
        self.meta = opr["meta"]
        self.wb = Workbook()
        self.first = True
        self.sizers: list[Sizer] = []
        self.src = f"Platts OPR {self.meta['dateLabel']}"

    def sheet(self, title: str, heading: str, sub: str = "", tab: str = ACCENT) -> tuple[Worksheet, int]:
        ws = self.wb.active if self.first else self.wb.create_sheet()
        self.first = False
        ws.title = title[:31]
        ws.sheet_properties.tabColor = tab
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 100
        put(ws, 1, 1, f"Platts Oilgram Price Report — {self.meta['dateLabel']}", F_TITLE)
        put(ws, 2, 1, f"Volume {self.meta['volume']} / Issue {self.meta['issue']} · Trader dashboard", F_SUB)
        link(ws, 3, 1, "Open OPR (Platts portal) ↗", self.meta["portal"], font=Font(size=10, color=ACCENT, underline="single"))
        put(ws, 5, 1, heading, F_H2, border=B_HEAD)
        if sub:
            put(ws, 6, 1, sub, F_SMALL)
        return ws, 8 if sub else 7

    def finish(self) -> bytes:
        for s in self.sizers:
            s.run()
        for ws in self.wb.worksheets:   # header cells span the sheet visually without widening column A
            ws.cell(row=1, column=1).alignment = Alignment(vertical="center")
        buf = io.BytesIO()
        self.wb.save(buf)
        return buf.getvalue()


def _sec_sheet_name(section: str, taken: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", section).strip()[:31] or "Section"
    name, i = base, 2
    while name.lower() in taken:
        name, i = f"{base[:27]} ({i})", i + 1
    taken.add(name.lower())
    return name


# ---------------------------------------------------------------- sheets

def build(opr: dict) -> bytes:
    b = Book(opr)
    arts = [dict(a, i=i) for i, a in enumerate(opr["text"].get("articles") or [])]
    sections: list[str] = []
    for a in arts:
        if a["section"] not in sections:
            sections.append(a["section"])
    taken = {s.lower() for s in SECTION_ORDER_FIXED} | {"price tables", "glossary"}
    sec_sheet = {s: _sec_sheet_name(s, taken) for s in sections}
    art_loc: dict[int, str] = {}     # article index -> "'Sheet'!A12", filled while writing section sheets

    _snapshot(b)
    impact_ws = _impact(b, arts, sec_sheet)
    _analytics(b)
    voices_ws = _voices(b, arts, sec_sheet)
    flow_ws = _flow(b, arts, sections, sec_sheet)
    for s in sections:
        _section(b, s, [a for a in arts if a["section"] == s], sec_sheet[s], art_loc)
    _prices(b)
    _glossary(b)
    # point story links at the article itself now that its row is known
    for ws in (impact_ws, voices_ws, flow_ws):
        for row in ws.iter_rows():
            for c in row:
                if c.hyperlink and c.hyperlink.location and c.hyperlink.location.startswith("art-"):
                    i = int(c.hyperlink.location[4:])
                    c.hyperlink = Hyperlink(ref=c.coordinate, location=art_loc.get(i, "'OPR flow'!A1"),
                                            display=str(c.value))
    return b.finish()


def _snapshot(b: Book) -> None:
    opr, cur = b.opr, b.opr["cur"]
    ws, r = b.sheet("Snapshot", "Market snapshot", f"Settlements & assessments as printed · {b.src}")
    per_row, col_w = 4, 30
    tiles = [(k, oprs.find_row(opr, k.get("ref"))) for k in cur.get("kpis") or []]
    tiles = [(k, f) for k, f in tiles if f]
    for n, (k, f) in enumerate(tiles):
        top, col = r + (n // per_row) * 5, 1 + n % per_row
        fill = SURFACE2
        put(ws, top, col, k["label"], F_LABEL, fill=fill)
        d = k.get("d")
        fmt = f"#,##0.{'0' * d}" if d else NUM
        put(ws, top + 1, col, num(f["value"]), F_KPI, fmt=fmt, fill=fill)
        chg = put(ws, top + 2, col, num(f["change"]), Font(size=11, bold=True), fmt=CHG, fill=fill)
        if f["change"] is None:
            chg.value = "–"
        put(ws, top + 3, col, f"{k.get('unit') or f['unit'] or ''} · {f['table']['name']} · p.{f['page']}",
            Font(size=8, color=INK2), align=Alignment(wrap_text=True, vertical="top"), fill=fill)
    r += math.ceil(len(tiles) / per_row) * 5 + 1

    put(ws, r, 1, "Front page", F_H2, border=B_HEAD)
    put(ws, r, 2, f"{b.src}, p.1", F_SMALL)
    r += 1
    for p in cur.get("lead") or []:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=per_row)
        c = ws.cell(row=r, column=1, value=html_rich(p))
        c.alignment = WRAP
        r += 1
    r += 1
    put(ws, r, 1, "Trader watch-list", F_H2, border=B_HEAD)
    put(ws, r, 2, "Drawn from this OPR", F_SMALL)
    r += 1
    for w in cur.get("watch") or []:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=per_row)
        rt = html_rich("▸ " + w["text"])
        rt.append(TextBlock(_G, f"   {w.get('src', '')}"))
        c = ws.cell(row=r, column=1, value=rt)
        c.alignment, c.border = WRAP, B_BOTTOM
        r += 1
    b.sizers.append(Sizer(ws, fixed={i: col_w for i in range(1, per_row + 1)}))


def _badge(ws, r, c, impact: str, suffix: str = ""):
    fg, bg = BADGE.get(impact, BADGE["low"])
    return put(ws, r, c, (impact or "").upper() + suffix, Font(size=9, bold=True, color=fg), align=CENTER, fill=bg)


def _impact(b: Book, arts: list[dict], sec_sheet: dict) -> Worksheet:
    ws, r = b.sheet("Impact board", "Impact board", "All covered stories, highest market impact first")
    heads = ["Impact", "Story", "Region", "Section", "Pages"]
    for j, h in enumerate(heads, 1):
        put(ws, r, j, h, F_TH, border=B_BOTTOM)
    ws.freeze_panes = ws.cell(row=r + 1, column=1)
    r += 1
    ranked = sorted(arts, key=lambda a: (RANK.get(a.get("impact"), 3), a["i"]))
    low_start = None
    for a in ranked:
        if a.get("impact") == "low" and low_start is None:
            low_start = r
        _badge(ws, r, 1, a.get("impact", ""))
        c = ws.cell(row=r, column=2, value=rich([(a["title"], _B), ("\n" + (a.get("impact_reason") or ""), _GI)]))
        c.alignment, c.border = WRAP, B_BOTTOM
        c.hyperlink = Hyperlink(ref=c.coordinate, location=f"art-{a['i']}", display=a["title"])
        put(ws, r, 3, a.get("region") or "", F_SMALL, border=B_BOTTOM)
        put(ws, r, 4, a["section"], F_SMALL, border=B_BOTTOM)
        put(ws, r, 5, _pages(a.get("pages")), F_SMALL, border=B_BOTTOM)
        r += 1
    if low_start:   # like "Show N low-impact stories": collapsible group
        ws.row_dimensions.group(low_start, r - 1, outline_level=1, hidden=False)
    b.sizers.append(Sizer(ws, fixed={1: 10, 2: 100}))
    return ws


def _pages(p) -> str:
    return " → ".join(f"p.{x}" for x in (p or []))


def _table(ws, r: int, heads: list[str], rows: list[list], fmts: list[str | None], c0: int = 1,
           fonts: list | None = None) -> int:
    for j, h in enumerate(heads):
        put(ws, r, c0 + j, h, F_TH, align=RIGHT if fmts[j] else TOP, border=B_BOTTOM)
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row):
            font = (fonts[j] if fonts and fonts[j] else F_BODY)
            put(ws, r + i, c0 + j, v, font, align=RIGHT if fmts[j] else WRAP, fmt=fmts[j], border=B_BOTTOM)
    return r + len(rows) + 1


ROW_CM = 0.53      # default row height in cm, to reserve rows under a chart


def _hbar(ws, title: str, top: int, n: int, val_col: int, colors: list[str], anchor_col: int) -> int:
    """Horizontal bar chart of ws[val_col] rows top+1..top+n, labels from column A, one colour per bar.
    Returns the rows the chart covers."""
    ch = BarChart()
    ch.type, ch.legend, ch.title = "bar", None, title
    ch.add_data(Reference(ws, min_col=val_col, min_row=top, max_row=top + n), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=top + 1, max_row=top + n))
    s = ch.series[0]
    s.invertIfNegative = False
    for i, color in enumerate(colors):
        pt = DataPoint(idx=i, invertIfNegative=False)
        pt.graphicalProperties.solidFill = color
        pt.graphicalProperties.line.noFill = True
        s.dPt.append(pt)
    s.dLbls = DataLabelList()
    s.dLbls.showVal, s.dLbls.showSerName, s.dLbls.showCatName, s.dLbls.showLegendKey = True, False, False, False
    ch.x_axis.delete = False
    ch.y_axis.delete = True                      # values are on the bars; an axis on top would hit the title
    ch.x_axis.scaling.orientation = "maxMin"     # first item at the top, like the dashboard
    ch.x_axis.tickLblPos = "low"                 # labels left of the plot even when values are negative
    ch.y_axis.majorGridlines = None
    ch.gapWidth = 60
    ch.width, ch.height = 17, max(6.5, 0.62 * n + 2)
    ws.add_chart(ch, f"{get_column_letter(anchor_col)}{top}")
    return math.ceil(ch.height / ROW_CM)


def _analytics(b: Book) -> None:
    opr, cur = b.opr, b.opr["cur"]
    ws, r = b.sheet("Analytics", "Analytics", "Derived only from prices printed in this OPR")

    # Key spreads & cracks
    put(ws, r, 1, "Key spreads & cracks", F_H3)
    put(ws, r + 1, 1, "Computed from the OPR's printed settlements/assessments. Product legs converted to $/b "
                      "(1 b = 42 gal; ¢/gal ÷ 100).", F_SMALL)
    r += 2
    rows = []
    for sp in cur.get("spreads") or []:
        res = oprs.calc_spread(opr, sp)
        if res:
            rows.append([rich([(sp["label"], _B), ("\n" + (sp.get("note") or ""), _G)]), res["v"], sp.get("unit") or "$/b",
                         res["c"] if res["c"] is not None else "–", sp.get("read") or "", "; ".join(res["parts"])])
    r = _table(ws, r, ["Spread", "Level", "Unit", "Day chg", "Read", "How it is computed"], rows,
               [None, "#,##0.00", None, CHG, None, None], fonts=[None, F_BOLD, F_SMALL, None, F_SMALL, F_SMALL]) + 1

    # Day change by benchmark + bar chart
    put(ws, r, 1, "Day change by benchmark ($/b)", F_H3)
    r += 1
    chg = []
    for k in cur.get("changeChart") or []:
        f = oprs.find_row(opr, k["ref"])
        if f and f["change"] is not None:
            chg.append([k["label"], num(f["value"]), num(f["change"]), f["unit"] or "", f"{f['table']['name']}, p.{f['page']}"])
    top = r
    r = _table(ws, r, ["Benchmark", "Level", "Day chg", "Unit", "Source"], chg, [None, NUM, CHG, None, None],
               fonts=[None, None, None, F_SMALL, F_SMALL])
    if chg:
        rows_used = _hbar(ws, "Day change by benchmark ($/b) · blue up, orange down", top, len(chg), 3,
                          [S1 if row[2] >= 0 else S2 for row in chg], anchor_col=6)
        r = max(r, top + rows_used)
    r += 1

    # Forward structure: months x curves + line chart
    put(ws, r, 1, "Forward structure", F_H3)
    put(ws, r + 1, 1, "Futures settlement by contract month, as printed.", F_SMALL)
    r += 2
    curves = []
    for cv in cur.get("curves") or []:
        pts = []
        for p in cv["pts"]:
            f = oprs.find_row(opr, p["ref"])
            if f and f["value"] is not None:
                pts.append((p["x"], num(f["value"])))
        if len(pts) > 1:
            curves.append((cv["name"], dict(pts), [x for x, _ in pts]))
    months: list[str] = []
    for _, _, xs in curves:
        for x in xs:
            if x not in months:
                months.append(x)
    top = r
    r = _table(ws, r, ["Contract month"] + [n for n, _, _ in curves],
               [[m] + [d.get(m) for _, d, _ in curves] for m in months], [None] + [NUM] * len(curves))
    if curves:
        ch = LineChart()
        ch.title, ch.style = "Forward structure ($/b)", 12
        ch.add_data(Reference(ws, min_col=2, max_col=1 + len(curves), min_row=top, max_row=top + len(months)),
                    titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=top + 1, max_row=top + len(months)))
        for s, color in zip(ch.series, (S1, S2, S3, S4)):
            s.graphicalProperties.line.solidFill = color
            s.graphicalProperties.line.width = 28575
            s.marker.symbol, s.marker.size = "circle", 7
            s.marker.graphicalProperties.solidFill = color
            s.marker.graphicalProperties.line.solidFill = color
            s.smooth = False
        ys = [v for _, d, _ in curves for v in d.values() if isinstance(v, (int, float))]
        ch.y_axis.scaling.min, ch.y_axis.scaling.max = math.floor(min(ys)) - 1, math.ceil(max(ys)) + 1
        ch.x_axis.delete = ch.y_axis.delete = False
        ch.y_axis.numFmt = "0"
        ch.legend.position = "r"
        ch.width, ch.height = 17, 8
        ws.add_chart(ch, f"{get_column_letter(len(curves) + 3)}{top}")
        r = max(r, top + math.ceil(ch.height / ROW_CM))
    r += 1

    # Crude differentials (as printed)
    diff = cur.get("diff")
    if diff:
        put(ws, r, 1, diff.get("title") or "Crude grades", F_H3)
        put(ws, r + 1, 1, diff.get("sub") or "", F_SMALL)
        r += 2
        items = []
        for k in diff.get("items") or []:
            if "v" in k:
                items.append([k["label"], num(k["v"]), num(k.get("c")), k.get("src") or ""])
            else:
                f = oprs.find_row(opr, k.get("ref"))
                if f and f["value"] is not None:
                    items.append([k["label"], num(f["value"]), num(f["change"]), f"{f['table']['name']}, p.{f['page']}"])
        top = r
        r = _table(ws, r, ["Grade", f"Differential ({diff.get('unit') or '$/b'})", "Day chg", "Source"], items,
                   [None, NUM, CHG, None], fonts=[None, F_BOLD, None, F_SMALL])
        if items:
            rows_used = _hbar(ws, diff.get("title") or "Crude differentials", top, len(items), 2,
                              [S3] * len(items), anchor_col=6)
            r = max(r, top + rows_used)
        r += 1

    # EIA weekly summary + spot tanker rates
    for key, title in (("eiaTable", "EIA weekly summary"), ("freightTable", "Spot tanker rates")):
        t = next((t for t in oprs.tables(opr) if t["name"] == cur.get(key)), None)
        if not t:
            continue
        put(ws, r, 1, title, F_H3)
        put(ws, r + 1, 1, f"{t['name']} · {t.get('unit') or ''} · p.{t.get('page')}", F_SMALL)
        r += 2
        rows = []
        for row in t.get("rows") or []:
            v = row.get("value")
            if v is None and row.get("low") is not None:
                v = f"{row['low']}–{row['high']}"
            rows.append([row["name"] + (f"  ({row['note']})" if row.get("note") else ""), num(v),
                         num(row.get("change")) if row.get("change") is not None else "–", row.get("unit") or t.get("unit") or ""])
        r = _table(ws, r, ["Item", "Value", "Change", "Unit"], rows, [None, NUM, CHG, None],
                   fonts=[None, F_BOLD, None, F_SMALL]) + 1
    b.sizers.append(Sizer(ws, fixed={1: 44, 5: 40, 6: 50}))


def _voices(b: Book, arts: list[dict], sec_sheet: dict) -> Worksheet:
    allq = [(q, a) for a in arts for q in (a.get("quotes") or [])]
    allq.sort(key=lambda qa: (RANK.get(qa[1].get("impact"), 3), qa[1]["i"]))
    ws, r = b.sheet("Market voices", "Market voices",
                    f"Verbatim quotes from the OPR ({len(allq)}), highest-impact stories first")
    for j, h in enumerate(["Quote", "Who", "Story", "Impact", "Pages"], 1):
        put(ws, r, j, h, F_TH, border=B_BOTTOM)
    r += 1
    for q, a in allq:
        put(ws, r, 1, f"“{q['text']}”", F_QUOTE, align=WRAP, fill=QUOTE_BG, border=B_BOTTOM)
        put(ws, r, 2, q.get("speaker") or "", F_SMALL, align=WRAP, border=B_BOTTOM)
        c = put(ws, r, 3, a["title"], Font(size=10, color=ACCENT, underline="single"), align=WRAP, border=B_BOTTOM)
        c.hyperlink = Hyperlink(ref=c.coordinate, location=f"art-{a['i']}", display=a["title"])
        _badge(ws, r, 4, a.get("impact", ""))
        put(ws, r, 5, _pages(a.get("pages")), F_SMALL, border=B_BOTTOM)
        r += 1
    if not allq:
        put(ws, r, 1, "No quotes in this issue.", F_SMALL)
    b.sizers.append(Sizer(ws, fixed={1: 80, 2: 30, 3: 45, 4: 10}))
    return ws


def _flow(b: Book, arts: list[dict], sections: list[str], sec_sheet: dict) -> Worksheet:
    ws, r = b.sheet("OPR flow", "Report in OPR order", "Headings as printed; continuation pages merged")
    for s in sections:
        lst = [a for a in arts if a["section"] == s]
        link(ws, r, 1, s, f"'{sec_sheet[s]}'!A1", font=Font(size=13, bold=True, color=ACCENT, underline="single"))
        put(ws, r, 2, f"{len(lst)} {'story' if len(lst) == 1 else 'stories'}", F_SMALL)
        for c in range(1, 4):
            ws.cell(row=r, column=c).border = B_HEAD
        r += 1
        for a in lst:
            _badge(ws, r, 1, a.get("impact", ""))
            c = put(ws, r, 2, a["title"], Font(size=11, color=INK, underline="single"), align=WRAP, border=B_BOTTOM)
            c.hyperlink = Hyperlink(ref=c.coordinate, location=f"art-{a['i']}", display=a["title"])
            put(ws, r, 3, f"{a.get('region') or ''} · {_pages(a.get('pages'))}", F_SMALL, border=B_BOTTOM)
            r += 1
        r += 1
    charts = b.opr["text"].get("charts") or []
    if charts:
        put(ws, r, 1, "Charts in this OPR", F_H2, border=B_HEAD)
        r += 1
        r = _table(ws, r, ["Chart", "What it shows", "Readings", "Page"],
                   [[c.get("title"), c.get("message"), c.get("latest_values") or "–", f"p.{c.get('page')}"] for c in charts],
                   [None, None, None, None], fonts=[F_BOLD, None, F_SMALL, F_SMALL])
    b.sizers.append(Sizer(ws, fixed={1: 34, 2: 70, 3: 45}))
    return ws


def _section(b: Book, section: str, lst: list[dict], name: str, art_loc: dict) -> None:
    ws, r = b.sheet(name, section, f"{len(lst)} {'story' if len(lst) == 1 else 'stories'} · {b.src}", tab="8A8F98")
    ws.title = name
    width = 4      # columns A..D: item | value | change | unit/note
    for a in lst:
        art_loc[a["i"]] = f"'{name}'!A{r}"
        _badge(ws, r, 1, a.get("impact", ""), " IMPACT")
        put(ws, r, 2, a.get("region") or "", Font(size=9, bold=True, color=INK2), align=CENTER, fill=SURFACE2)
        put(ws, r, 3, f"{b.src} · {_pages(a.get('pages'))}", F_SMALL)
        r += 1
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=width)
        put(ws, r, 1, a["title"], Font(size=14, bold=True, color=INK), align=WRAP)
        r += 1
        if a.get("impact_reason"):
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=width)
            put(ws, r, 1, a["impact_reason"], Font(size=10, italic=True, color=INK2), align=WRAP)
            r += 1

        def bullets(label: str, items: list[str], font=F_BODY, fill: str | None = None, mark="•"):
            nonlocal r
            if not items:
                return
            put(ws, r, 1, label.upper(), F_LABEL)
            r += 1
            for it in items:
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=width)
                put(ws, r, 1, f"{mark} {it}", font, align=WRAP, fill=fill)
                r += 1

        bullets("OPR bullets", a.get("opr_bullets") or [], font=Font(size=11, bold=True), fill=SURFACE2, mark="▪")
        bullets("Key points", a.get("key_points") or [])
        if a.get("quotes"):
            put(ws, r, 1, "WHAT THE MARKET IS SAYING", F_LABEL)
            r += 1
            for q in a["quotes"]:
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=width)
                c = ws.cell(row=r, column=1, value=rich([(f"“{q['text']}”", InlineFont(rFont="Calibri", sz=11, i=True, color=INK)),
                                                         (f"\n— {q.get('speaker') or ''}", _G)]))
                c.alignment, c.fill = WRAP, PatternFill("solid", fgColor=QUOTE_BG)
                c.border = Border(left=Side(style="thick", color=ACCENT))
                r += 1
        if a.get("prices"):
            put(ws, r, 1, "NUMBERS IN THE STORY", F_LABEL)
            r += 1
            rows = [[p.get("label"), num(p.get("value")) if _is_number(p.get("value")) else p.get("value"),
                     p.get("change") if p.get("change") not in (None, "") else "–",
                     " · ".join(x for x in (p.get("unit"), p.get("note")) if x)] for p in a["prices"]]
            end = _table(ws, r, ["Item", "Value", "Change", "Unit / note"], rows, [None, "General", None, None],
                         fonts=[None, F_BOLD, None, F_SMALL])
            for rr in range(r + 1, end):             # colour text changes like the dashboard
                c = ws.cell(row=rr, column=3)
                s = str(c.value or "").strip()
                if re.match(r"^[-−–]", s) or re.search(r"down|lower|fell|drop", s, re.I):
                    c.font = Font(size=11, color=DOWN)
                elif s.startswith("+") or re.search(r"\bup\b|higher|rose|gain", s, re.I):
                    c.font = Font(size=11, color=UP)
                c.alignment = Alignment(horizontal="right", vertical="top", wrap_text=True)
            r = end
        bullets("Watch", a.get("trader_watch") or [], mark="▸")
        r += 1
        for c in range(1, width + 1):
            ws.cell(row=r, column=c).border = Border(top=Side(style="thin", color="C2C2C2"))
        r += 1
    b.sizers.append(Sizer(ws, fixed={1: 62, 2: 16, 3: 22, 4: 40}))


def _is_number(v) -> bool:
    try:
        float(str(v).replace(",", ""))
        return "," not in str(v)       # keep "378,000" as printed text
    except (TypeError, ValueError):
        return False


def _prices(b: Book) -> None:
    ts = oprs.tables(b.opr)
    ws, r = b.sheet("Price tables", "Price tables",
                    "Gas liquids, marine fuel and resid excluded · use the filters (▼) to search an instrument, "
                    "code, table or group", tab="00A888")
    heads = ["Group", "Table", "Instrument", "Code", "Low", "High", "Value", "Change", "Unit", "Note", "Page"]
    for j, h in enumerate(heads, 1):
        put(ws, r, j, h, F_TH, align=RIGHT if h in ("Low", "High", "Value", "Change", "Page") else TOP, border=B_BOTTOM,
            fill=SURFACE2)
    head = r
    groups: list[str] = []
    for t in ts:
        if t.get("group") not in groups:
            groups.append(t.get("group"))
    for g in groups:
        for t in (t for t in ts if t.get("group") == g):
            for row in t.get("rows") or []:
                r += 1
                vals = [g, t["name"], row.get("name"), row.get("code") or "", num(row.get("low")), num(row.get("high")),
                        num(row.get("value")), num(row.get("change")), row.get("unit") or t.get("unit") or "",
                        row.get("note") or "", t.get("page")]
                fmts = [None, None, None, None, NUM, NUM, NUM, CHG, None, None, "0"]
                for j, v in enumerate(vals, 1):
                    font = F_SMALL if j in (1, 2, 4, 9, 10, 11) else (F_BOLD if j == 7 else F_BODY)
                    align = RIGHT if fmts[j - 1] else (WRAP if j == 10 else TOP)
                    put(ws, r, j, v, font, align=align, fmt=fmts[j - 1], border=B_BOTTOM)
    ws.auto_filter.ref = f"A{head}:{get_column_letter(len(heads))}{r}"
    ws.freeze_panes = ws.cell(row=head + 1, column=4)
    b.sizers.append(Sizer(ws, fixed={10: 45}, max_width=100, filter_row=head))


def _glossary(b: Book) -> None:
    terms: dict[str, dict] = {}

    def add(t, cat):
        if not t or not t.get("term"):
            return
        k = t["term"].strip().lower()
        g = terms.setdefault(k, {"term": t["term"].strip(), "full": t.get("full_form") or "",
                                 "def": t.get("definition") or "", "cats": []})
        g["full"] = g["full"] or t.get("full_form") or ""
        g["def"] = g["def"] or t.get("definition") or ""
        if cat not in g["cats"]:
            g["cats"].append(cat)

    for t in b.opr["text"].get("glossary_terms") or []:
        add(t, "News & analysis")
    for t in b.opr["data"].get("glossary_terms") or []:
        add(t, "Price tables")
    gl = sorted(terms.values(), key=lambda g: g["term"].lower())
    ws, r = b.sheet("Glossary", "Glossary", f"{len(gl)} key terms used in the {b.meta['dateLabel']} OPR", tab="8A8F98")
    heads = ["Term", "Full form", "Meaning", "Appears in"]
    end = _table(ws, r, heads, [[g["term"], g["full"] or "–", g["def"], ", ".join(g["cats"])] for g in gl],
                 [None] * 4, fonts=[F_BOLD, None, None, F_SMALL])
    ws.auto_filter.ref = f"A{r}:D{end - 1}"
    ws.freeze_panes = ws.cell(row=r + 1, column=2)
    b.sizers.append(Sizer(ws, fixed={3: 90}, filter_row=r))


def file_name(opr: dict, when: datetime | None = None) -> str:
    base = f"Platts OPR {opr['meta']['date']} (Issue {opr['meta']['issue']})"
    return f"{base} {when.strftime('%Y-%m-%d %H%M')}.xlsx" if when else f"{base}.xlsx"
