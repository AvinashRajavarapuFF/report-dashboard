"""Semantic validation of a ReportSpec (runs on every generation and every save).

Returns a list of {path, message}; the same list is sent back to Claude in the repair round.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from pydantic import ValidationError

from app.models import ReportSpec
from app.services.formula import ID_RE, Catalog, Deps, FormulaError, check_metric, check_row, parse

MAX_CELLS = 200_000
SPANS = {3, 4, 6, 8, 12}
PLACEHOLDER_RE = re.compile(r"\{\{\s*([@$])([A-Za-z0-9_]+)\s*(?:\|\s*([a-z]+(?::\d+)?))?\s*\}\}")
FORMAT_OVERRIDES = re.compile(r"^(number(:\d+)?|integer|currency|percent)$")

Err = dict[str, str]


def pydantic_errors(e: ValidationError) -> list[Err]:
    out = []
    for item in e.errors()[:50]:
        path = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in item["loc"]).lstrip(".")
        out.append({"path": path or "spec", "message": item["msg"]})
    return out


def parse_spec(raw: dict[str, Any]) -> tuple[ReportSpec | None, list[Err]]:
    """Shape check (Pydantic) + semantic check."""
    try:
        spec = ReportSpec.model_validate(raw)
    except ValidationError as e:
        return None, pydantic_errors(e)
    return spec, validate_spec(spec)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_spec(spec: ReportSpec) -> list[Err]:
    errs: list[Err] = []

    def err(path: str, msg: str) -> None:
        errs.append({"path": path, "message": msg})

    def check_id(path: str, value: str, seen: set[str], kind: str) -> None:
        if not ID_RE.match(value):
            err(path, f"invalid {kind} id {value!r} (lowercase snake_case, starts with a letter)")
        if value in seen:
            err(path, f"duplicate {kind} id {value!r}")
        seen.add(value)

    if spec.schema_version != "1":
        err("schema_version", "must be \"1\"")

    # ---- ids
    ds_cols: dict[str, set[str]] = {}
    seen: set[str] = set()
    for i, ds in enumerate(spec.datasets):
        check_id(f"datasets[{i}].id", ds.id, seen, "dataset")
        cols: set[str] = set()
        for j, c in enumerate(ds.columns):
            check_id(f"datasets[{i}].columns[{j}].id", c.id, cols, "column")
        ds_cols[ds.id] = cols
    params: set[str] = set()
    for i, p in enumerate(spec.parameters):
        check_id(f"parameters[{i}].id", p.id, params, "parameter")
        if p.min is not None and p.max is not None and not (p.min <= p.value <= p.max):
            err(f"parameters[{i}].value", f"{p.value} is outside [{p.min}, {p.max}]")
        if p.step is not None and p.step <= 0:
            err(f"parameters[{i}].step", "must be > 0")
    metrics: set[str] = set()
    for i, m in enumerate(spec.metrics):
        check_id(f"metrics[{i}].id", m.id, metrics, "metric")
        if not 0 <= m.decimals <= 10:
            err(f"metrics[{i}].decimals", "must be between 0 and 10")
    cat = Catalog(ds_cols, params, metrics)

    # ---- rows and cell types
    total_cells = 0
    for i, ds in enumerate(spec.datasets):
        ncol = len(ds.columns)
        total_cells += ncol * len(ds.rows)
        raw_types = [(j, c.type) for j, c in enumerate(ds.columns) if not c.formula]
        for r, row in enumerate(ds.rows):
            if len(row) != ncol:
                err(f"datasets[{i}].rows[{r}]", f"has {len(row)} values, expected {ncol}")
                continue
            for j, t in raw_types:
                v = row[j]
                if v is None:
                    continue
                bad = (
                    (t == "number" and not _is_num(v))
                    or (t == "boolean" and not isinstance(v, bool))
                    or (t == "date" and not _iso_date(v))
                )
                if bad:
                    err(f"datasets[{i}].rows[{r}][{j}]", f"{v!r} is not a valid {t} for column {ds.columns[j].id}")
            if len(errs) > 200:
                return errs
    if total_cells > MAX_CELLS:
        err("datasets", f"{total_cells} cells exceeds the {MAX_CELLS} limit; aggregate the data first")

    # ---- formulas + dependency graph
    graph: dict[str, set[str]] = {}
    for i, ds in enumerate(spec.datasets):
        for j, c in enumerate(ds.columns):
            if not c.formula:
                continue
            node = f"col:{ds.id}.{c.id}"
            try:
                deps = Deps(set(), set(), set())
                check_row(parse(c.formula), ds.id, cat, deps)
                graph[node] = {f"col:{d}.{cc}" for d, cc in deps.columns}
            except FormulaError as e:
                err(f"datasets[{i}].columns[{j}].formula", str(e))
    for i, m in enumerate(spec.metrics):
        node = f"metric:{m.id}"
        try:
            deps = Deps(set(), set(), set())
            check_metric(parse(m.formula), cat, deps)
            graph[node] = {f"metric:{d}" for d in deps.metrics} | {f"col:{d}.{c}" for d, c in deps.columns}
        except FormulaError as e:
            err(f"metrics[{i}].formula", str(e))
    for cyc in _cycles(graph):
        err("formulas", "dependency cycle: " + " -> ".join(n.split(":", 1)[1] for n in cyc))

    # ---- widgets
    wids: set[str] = set()
    sids: set[str] = set()
    for si, sec in enumerate(spec.sections):
        check_id(f"sections[{si}].id", sec.id, sids, "section")
        for wi, w in enumerate(sec.widgets):
            path = f"sections[{si}].widgets[{wi}]"
            check_id(f"{path}.id", w.id, wids, "widget")
            if w.span not in SPANS:
                err(f"{path}.span", f"must be one of {sorted(SPANS)}")
            if w.limit is not None and w.limit <= 0:
                err(f"{path}.limit", "must be > 0")
            _check_widget(w, path, spec, cat, err)

    return errs


def _iso_date(v: Any) -> bool:
    if not isinstance(v, str) or len(v) != 10:
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def _check_widget(w, path: str, spec: ReportSpec, cat: Catalog, err) -> None:
    if w.type == "kpi":
        if not w.metric_id:
            err(path, "kpi needs metric_id")
        elif w.metric_id not in cat.metrics:
            err(f"{path}.metric_id", f"unknown metric {w.metric_id}")
        if w.compare_metric_id and w.compare_metric_id not in cat.metrics:
            err(f"{path}.compare_metric_id", f"unknown metric {w.compare_metric_id}")
        return
    if w.type == "text":
        if w.markdown is None:
            err(path, "text needs markdown")
            return
        for m in PLACEHOLDER_RE.finditer(w.markdown):
            sigil, ident, fmt = m.groups()
            pool = cat.metrics if sigil == "@" else cat.params
            if ident not in pool:
                err(f"{path}.markdown", f"unknown placeholder {sigil}{ident}")
            if fmt and not FORMAT_OVERRIDES.match(fmt):
                err(f"{path}.markdown", f"unknown format override |{fmt}")
        return
    # chart / table
    if not w.dataset_id:
        err(path, f"{w.type} needs dataset_id")
        return
    cols = cat.datasets.get(w.dataset_id)
    if cols is None:
        err(f"{path}.dataset_id", f"unknown dataset {w.dataset_id}")
        return

    def col(field: str, c: str | None) -> None:
        if c is not None and c not in cols:
            err(f"{path}.{field}", f"unknown column {w.dataset_id}.{c}")

    if w.type == "chart":
        if not w.chart_type:
            err(path, "chart needs chart_type")
        if not w.x:
            err(path, "chart needs x")
        if not w.y:
            err(path, "chart needs y")
        col("x", w.x)
        for c in w.y or []:
            col("y", c)
        col("group_by", w.group_by)
    else:
        for c in w.columns or []:
            col("columns", c)
        col("sort_by", w.sort_by)
    if w.filter:
        try:
            check_row(parse(w.filter), w.dataset_id, cat, Deps(set(), set(), set()))
        except FormulaError as e:
            err(f"{path}.filter", str(e))


def _cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Return one representative path per cycle (iterative DFS, white/grey/black)."""
    color: dict[str, int] = {}
    found: list[list[str]] = []
    for start in graph:
        if color.get(start):
            continue
        stack: list[tuple[str, iter]] = [(start, iter(graph.get(start, ())))]
        path = [start]
        color[start] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = 2
                stack.pop()
                path.pop()
                continue
            c = color.get(nxt, 0)
            if c == 1:
                found.append(path[path.index(nxt):] + [nxt])
            elif c == 0 and nxt in graph:
                color[nxt] = 1
                stack.append((nxt, iter(graph[nxt])))
                path.append(nxt)
    return found


def placeholder_ids(markdown: str) -> set[str]:
    return {m.group(2) for m in PLACEHOLDER_RE.finditer(markdown) if m.group(1) == "@"}
