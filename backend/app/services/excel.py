"""Excel export: one .xlsx with everything a dashboard shows, in a structured layout.

Sheets, in order:
  Contents     title, summary, details, the layout (every section and widget, with links to its sheet),
               attachments, sources, warnings
  KPIs         every metric: value (Excel number format), text as shown, unit, description, formula
  Assumptions  every parameter: value, text as shown, kind, range, rationale
  Narrative    every text widget, numbers filled in
  Chart …      one per chart: the plotted data (after filter/group/aggregate) and a native Excel chart
  Table …      one per table widget: the rows as shown (filter + sort, all rows)
  Data …       one per dataset: every row and column (computed columns included), as an Excel table
  Columns      data dictionary: every column's type, unit, formula, editable

Values come from the browser, which computes the report; cells hold values, not live formulas (the formulas
are listed as text). Text from attachments or the AI is written as text: a value starting with "=" never
becomes an Excel formula.
"""
from __future__ import annotations

import io
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart, Series
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from app.models import ExportBody, XWidget

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
TITLE_FONT = Font(bold=True, size=16)
H2_FONT = Font(bold=True, size=12)
MUTED_FONT = Font(italic=True, color="666666")
LINK_FONT = Font(color="0563C1", underline="single")
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")

_SYMBOL = {"USD": '"$"', "EUR": '"€"', "GBP": '"£"', "JPY": '"¥"', "INR": '"₹"'}
_ISO_CCY = re.compile(r"[A-Z]{3}")
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")
_MAX_TEXT = 32_767


# ---------------------------------------------------------------- cells and formats

def _clean(v):
    if isinstance(v, str):
        return ILLEGAL_CHARACTERS_RE.sub("", v)[:_MAX_TEXT]
    if isinstance(v, float) and v != v:   # NaN
        return None
    return v


def put(ws: Worksheet, row: int, col: int, value, fmt: str | None = None, font=None, align=None):
    value = _clean(value)
    c = ws.cell(row=row, column=col, value=value)
    if isinstance(value, str) and value.startswith("="):
        c.data_type = "s"          # text, never a formula
    if fmt and isinstance(value, (int, float)) and not isinstance(value, bool):
        c.number_format = fmt
    if font:
        c.font = font
    if align:
        c.alignment = align
    return c


def number_format(fmt: str, unit: str | None, decimals: int) -> str:
    d = max(0, min(10, decimals))
    dec = "." + "0" * d if d else ""
    if fmt == "percent":
        return f"0{dec}%"
    base = "#,##0" if fmt == "integer" else f"#,##0{dec}"
    if fmt == "currency" and unit and _ISO_CCY.fullmatch(unit):
        sym = _SYMBOL.get(unit)
        return f"{sym}{base}" if sym else f'{base} "{unit}"'
    if unit == "%":
        return f'{base}"%"'
    if unit and unit != "units":
        return f'{base} "{unit.replace(chr(34), "")}"'
    return base


def _as_date(v):
    if not isinstance(v, str):
        return v
    s = v.strip()
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        if len(s) > 10 and s[4] == "-" and s[10] in "T ":
            return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        pass
    return v


def _header_row(ws: Worksheet, row: int, headers: list[str], col: int = 1) -> None:
    for j, h in enumerate(headers):
        put(ws, row, col + j, h, font=HEADER_FONT).fill = HEADER_FILL


def _widths(ws: Worksheet, minimum: int = 8, maximum: int = 60, fixed: dict[int, int] | None = None) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for c in row:
            if c.value is None:
                continue
            n = len(str(c.value)) if not isinstance(c.value, (int, float)) else len(f"{c.value:,.2f}")
            widths[c.column] = max(widths.get(c.column, 0), n)
    for col, n in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(minimum, min(maximum, n + 2))
    for col, n in (fixed or {}).items():
        ws.column_dimensions[get_column_letter(col)].width = n


class _Names:
    """Unique, valid sheet and table names."""

    def __init__(self):
        self.sheets: set[str] = set()
        self.tables: set[str] = set()

    def sheet(self, name: str) -> str:
        base = _BAD_SHEET.sub(" ", name).strip().strip("'") or "Sheet"
        cand, i = base[:31], 2
        while cand.lower() in self.sheets:
            suffix = f" ({i})"
            cand, i = base[: 31 - len(suffix)] + suffix, i + 1
        self.sheets.add(cand.lower())
        return cand

    def table(self, name: str) -> str:
        base = "T_" + re.sub(r"[^A-Za-z0-9_]", "_", name)[:200]
        cand, i = base, 2
        while cand.lower() in self.tables:
            cand, i = f"{base}_{i}", i + 1
        self.tables.add(cand.lower())
        return cand


def _unique_headers(headers: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for h in headers:
        h = (h or "Column").strip() or "Column"
        k = h.lower()
        if k in seen:
            seen[k] += 1
            h = f"{h} ({seen[k]})"
        else:
            seen[k] = 1
        out.append(h)
    return out


def _link(ws: Worksheet, row: int, col: int, sheet: str, text: str = "Open"):
    c = put(ws, row, col, text, font=LINK_FONT)
    c.hyperlink = Hyperlink(ref=c.coordinate, location=f"'{sheet}'!A1", display=text)   # link inside the workbook
    return c


# ---------------------------------------------------------------- the workbook

def build_workbook(body: ExportBody, meta: dict) -> bytes:
    """meta: title, requirement, version, updated_at, exported_at, attachments [{filename, size_bytes}]."""
    wb = Workbook()
    names = _Names()
    contents = wb.active
    contents.title = names.sheet("Contents")
    metrics = {m.id: m for m in body.metrics}

    kpis = wb.create_sheet(names.sheet("KPIs"))
    _kpi_sheet(kpis, body, meta)
    params = wb.create_sheet(names.sheet("Assumptions"))
    _param_sheet(params, body)
    narrative = wb.create_sheet(names.sheet("Narrative"))
    _narrative_sheet(narrative, body)

    widget_sheet: dict[str, str] = {}
    for w in body.widgets:
        if w.type in ("chart", "table"):
            ws = wb.create_sheet(names.sheet(f"{'Chart' if w.type == 'chart' else 'Table'} - {w.title}"))
            widget_sheet[w.id] = ws.title
            _chart_sheet(ws, w, names) if w.type == "chart" else _table_sheet(ws, w, names)
        elif w.type == "kpi":
            widget_sheet[w.id] = kpis.title
        else:
            widget_sheet[w.id] = narrative.title

    data_sheet: dict[str, str] = {}
    for ds in body.datasets:
        ws = wb.create_sheet(names.sheet(f"Data - {ds.label}"))
        data_sheet[ds.id] = ws.title
        _data_sheet(ws, ds, names)
    columns = wb.create_sheet(names.sheet("Columns"))
    _columns_sheet(columns, body, data_sheet)

    _contents_sheet(contents, body, meta, metrics, widget_sheet, data_sheet,
                    {"kpis": kpis.title, "params": params.title, "narrative": narrative.title, "columns": columns.title})

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _contents_sheet(ws, body: ExportBody, meta, metrics, widget_sheet, data_sheet, fixed_sheets) -> None:
    put(ws, 1, 1, meta["title"], font=TITLE_FONT)
    put(ws, 2, 1, body.summary, align=WRAP)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=5)
    ws.row_dimensions[2].height = 45
    r = 4
    for label, value in (
        ("Dashboard version", meta["version"]),
        ("Last saved (UTC)", meta["updated_at"]),
        ("Exported (UTC)", meta["exported_at"]),
        ("Requirement", meta["requirement"]),
    ):
        put(ws, r, 1, label, font=Font(bold=True))
        put(ws, r, 2, value, align=WRAP)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
        r += 1
    put(ws, r, 1, "Values as computed on the dashboard when exported; formulas are listed as text.", font=MUTED_FONT)
    r += 2

    put(ws, r, 1, "Layout", font=H2_FONT)
    r += 1
    _header_row(ws, r, ["Section", "Widget", "Type", "Shows", "Sheet"])
    r += 1
    for w in body.widgets:
        if w.type == "kpi":
            m = metrics.get(w.metric_id or "")
            shows = m.text if m else "(unknown metric)"
            if w.compare_metric_id and w.compare_metric_id in metrics:
                c = metrics[w.compare_metric_id]
                shows += f"  ({c.label}: {c.text})"
        elif w.type == "chart":
            shows = f"{(w.chart_type or 'chart').replace('_', ' ')} chart, {len(w.rows)} rows of data"
        elif w.type == "table":
            shows = f"{len(w.rows)} rows"
        else:
            shows = "text"
        if w.error:
            shows = f"Error: {w.error}"
        put(ws, r, 1, w.section, align=TOP)
        put(ws, r, 2, w.title, align=TOP)
        put(ws, r, 3, w.type.upper() if w.type == "kpi" else w.type.capitalize(), align=TOP)
        put(ws, r, 4, shows, align=WRAP)
        _link(ws, r, 5, widget_sheet[w.id], widget_sheet[w.id])
        r += 1

    r += 1
    put(ws, r, 1, "Other sheets", font=H2_FONT)
    r += 1
    for sheet, what in (
        (fixed_sheets["kpis"], "Every metric with its value, unit and formula"),
        (fixed_sheets["params"], "Assumptions, targets and thresholds used in the formulas"),
        (fixed_sheets["narrative"], "Text sections with the current numbers"),
        *[(s, "Full dataset, computed columns included") for s in data_sheet.values()],
        (fixed_sheets["columns"], "Data dictionary: column types, units and formulas"),
    ):
        _link(ws, r, 1, sheet, sheet)
        put(ws, r, 2, what)
        r += 1

    for title, rows in (
        ("Attachments", [[a["filename"], f"{a['size_bytes'] / 1024:,.0f} KB"] for a in meta["attachments"]]),
        ("Sources", [[s.attachment, s.used_for] for s in body.sources]),
        ("Warnings", [[w] for w in body.warnings]),
    ):
        if not rows:
            continue
        r += 1
        put(ws, r, 1, title, font=H2_FONT)
        r += 1
        for row in rows:
            for j, v in enumerate(row):
                put(ws, r, 1 + j, v, align=WRAP)
            r += 1
    _widths(ws, fixed={1: 24, 2: 40, 3: 10, 4: 50, 5: 30})


def _kpi_sheet(ws, body: ExportBody, meta) -> None:
    headers = ["Metric", "Value", "As shown", "Unit", "Description", "Formula", "Status", "Metric id"]
    _header_row(ws, 1, headers)
    for i, m in enumerate(body.metrics, start=2):
        put(ws, i, 1, m.label)
        put(ws, i, 2, m.value, fmt=number_format(m.format, m.unit, m.decimals))
        put(ws, i, 3, m.text)
        put(ws, i, 4, m.unit)
        put(ws, i, 5, m.description, align=WRAP)
        put(ws, i, 6, m.formula)
        put(ws, i, 7, f"Error: {m.error}" if m.error else "OK")
        put(ws, i, 8, m.id)
    ws.freeze_panes = "B2"
    _widths(ws, fixed={5: 50, 6: 50})


def _param_sheet(ws, body: ExportBody) -> None:
    _header_row(ws, 1, ["Assumption", "Value", "As shown", "Unit", "Kind", "Min", "Max", "Rationale", "Id"])
    for i, p in enumerate(body.parameters, start=2):
        fmt = "0.0#%" if p.percent else None
        put(ws, i, 1, p.label)
        put(ws, i, 2, p.value, fmt=fmt)
        put(ws, i, 3, p.text)
        put(ws, i, 4, "%" if p.percent else p.unit)
        put(ws, i, 5, p.kind)
        put(ws, i, 6, p.min, fmt=fmt)
        put(ws, i, 7, p.max, fmt=fmt)
        put(ws, i, 8, p.rationale, align=WRAP)
        put(ws, i, 9, p.id)
    if not body.parameters:
        put(ws, 2, 1, "This dashboard has no assumptions.", font=MUTED_FONT)
    ws.freeze_panes = "B2"
    _widths(ws, fixed={8: 60})


def _narrative_sheet(ws, body: ExportBody) -> None:
    _header_row(ws, 1, ["Section", "Title", "Text", "Note"])
    r = 2
    for w in body.widgets:
        if w.type != "text":
            continue
        put(ws, r, 1, w.section, align=TOP)
        put(ws, r, 2, w.title, align=TOP)
        put(ws, r, 3, w.text or "", align=WRAP)
        note = "Numbers changed since this text was written; refresh the narrative on the dashboard." if w.stale else ""
        put(ws, r, 4, f"Error: {w.error}" if w.error else note, align=WRAP)
        lines = (w.text or "").count("\n") + 1 + len(w.text or "") // 100
        ws.row_dimensions[r].height = min(409, 15 * lines)
        r += 1
    if r == 2:
        put(ws, 2, 1, "This dashboard has no text sections.", font=MUTED_FONT)
    _widths(ws, fixed={1: 20, 2: 28, 3: 100, 4: 30})


def _widget_header(ws, w: XWidget) -> int:
    put(ws, 1, 1, w.title, font=TITLE_FONT)
    put(ws, 2, 1, f"Section: {w.section}", font=MUTED_FONT)
    if w.settings:
        put(ws, 3, 1, w.settings, font=MUTED_FONT)
    if w.error:
        put(ws, 4, 1, f"Error on the dashboard: {w.error}", font=Font(color="C00000"))
    return 6


def _write_block(ws, top: int, headers: list[str], rows: list[list], names: _Names, table_name: str,
                 date_cols: set[int] = frozenset()) -> int:
    """Header + rows at `top`, as an Excel table when there are rows. Returns the last row written."""
    headers = _unique_headers(headers)
    _header_row(ws, top, headers)
    for i, row in enumerate(rows, start=top + 1):
        for j in range(len(headers)):
            v = row[j] if j < len(row) else None
            if j in date_cols:
                v = _as_date(v)
                c = put(ws, i, j + 1, v)
                if isinstance(v, (date, datetime)):
                    c.number_format = "yyyy-mm-dd" if type(v) is date else "yyyy-mm-dd hh:mm"
            else:
                put(ws, i, j + 1, v)
    last = top + len(rows)
    if rows and headers:
        ref = f"A{top}:{get_column_letter(len(headers))}{last}"
        t = Table(displayName=names.table(table_name), ref=ref)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        ws.add_table(t)
    ws.freeze_panes = ws.cell(row=top + 1, column=1)
    return last


def _chart_sheet(ws, w: XWidget, names: _Names) -> None:
    top = _widget_header(ws, w)
    if not w.headers:
        _widths(ws)
        return
    last = _write_block(ws, top, w.headers, w.rows, names, w.id)
    _widths(ws)
    n, ncols = len(w.rows), len(w.headers)
    if n == 0 or ncols < 2:
        return
    kind = w.chart_type or "bar"
    if kind == "scatter":
        chart = ScatterChart()
        chart.style = 13
        start = top + 1
        while start <= last:   # rows are grouped by series (column A): one Excel series per block
            name = ws.cell(row=start, column=1).value
            end = start
            while end + 1 <= last and ws.cell(row=end + 1, column=1).value == name:
                end += 1
            s = Series(Reference(ws, min_col=3, min_row=start, max_row=end),
                       Reference(ws, min_col=2, min_row=start, max_row=end), title=str(name))
            s.marker.symbol = "circle"
            s.graphicalProperties.line.noFill = True
            chart.series.append(s)
            start = end + 1
        chart.x_axis.title, chart.y_axis.title = w.headers[1], w.headers[2] if ncols > 2 else ""
    else:
        if kind == "pie":
            chart = PieChart()
        elif kind == "line":
            chart = LineChart()
        elif kind == "area":
            chart = AreaChart()
        else:
            chart = BarChart()
            chart.type = "col"
            if kind == "stacked_bar":
                chart.grouping, chart.overlap = "stacked", 100
        max_col = 2 if kind == "pie" else ncols
        chart.add_data(Reference(ws, min_col=2, max_col=max_col, min_row=top, max_row=last), titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=1, min_row=top + 1, max_row=last))
        if kind != "pie":
            chart.x_axis.title = w.headers[0]
    chart.title = w.title
    chart.width, chart.height = 24, 12
    ws.add_chart(chart, f"{get_column_letter(ncols + 2)}{top}")


def _table_sheet(ws, w: XWidget, names: _Names) -> None:
    top = _widget_header(ws, w)
    if w.headers:
        _write_block(ws, top, w.headers, w.rows, names, w.id)
    _widths(ws)


def _data_sheet(ws, ds, names: _Names) -> None:
    put(ws, 1, 1, ds.label, font=TITLE_FONT)
    put(ws, 2, 1, f"Source: {ds.source}" if ds.source else "", font=MUTED_FONT)
    computed = [c.label for c in ds.columns if c.formula]
    if computed:
        put(ws, 3, 1, "Computed columns (values from their formulas): " + ", ".join(computed), font=MUTED_FONT)
    headers = [f"{c.label} ({c.unit})" if c.unit and c.unit != "units" else c.label for c in ds.columns]
    dates = {j for j, c in enumerate(ds.columns) if c.type == "date"}
    _write_block(ws, 5, headers, ds.rows, names, ds.id, dates)
    _widths(ws)


def _columns_sheet(ws, body: ExportBody, data_sheet: dict[str, str]) -> None:
    _header_row(ws, 1, ["Dataset", "Column", "Type", "Unit", "Formula", "Editable", "Status", "Column id", "Sheet"])
    r = 2
    for ds in body.datasets:
        for c in ds.columns:
            put(ws, r, 1, ds.label)
            put(ws, r, 2, c.label)
            put(ws, r, 3, c.type)
            put(ws, r, 4, c.unit)
            put(ws, r, 5, c.formula or "")
            put(ws, r, 6, "Yes" if c.editable else "No")
            put(ws, r, 7, f"Error: {c.error}" if c.error else "OK")
            put(ws, r, 8, c.id)
            _link(ws, r, 9, data_sheet[ds.id], data_sheet[ds.id])
            r += 1
    ws.freeze_panes = "A2"
    _widths(ws, fixed={5: 50})


# ---------------------------------------------------------------- file names and OneDrive

def file_name(title: str, when: datetime) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title).strip(" .")[:80] or "Dashboard"
    return f"{safe} {when.strftime('%Y-%m-%d %H%M')}.xlsx"


def save_to_folder(folder: Path, name: str, data: bytes) -> Path:
    """Write to a temp name, then rename: OneDrive only ever uploads a complete file. Never overwrites."""
    folder.mkdir(parents=True, exist_ok=True)
    target, i = folder / name, 2
    while target.exists():
        target, i = folder / f"{name[:-5]} ({i}).xlsx", i + 1
    tmp = target.with_name(target.name + ".partial")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
