// Widget view models: pure functions of (widget, spec, computed report).
import type { Aggregate, ReportSpec, Widget } from "../api/types";
import type { ComputedReport } from "./compute";
import { rowMask } from "./compute";
import type { Scalar } from "./formula";

export const MAX_SERIES = 8; // categorical palette size: a 9th series folds into "Other"
export const MAX_SCATTER_SERIES = 3; // all-pairs palette cap for scatter

export type ChartView =
  | { kind: "cartesian"; categories: string[]; series: { name: string; data: (number | null)[] }[] }
  | { kind: "pie"; slices: { name: string; value: number }[] }
  | { kind: "scatter"; xLabel: string; yLabel: string; series: { name: string; data: [number, number][] }[] }
  | { kind: "error"; message: string };

function filteredRows(w: Widget, report: ComputedReport): number[] | { error: string } {
  const d = report.data[w.dataset_id!];
  if (!w.filter) return Array.from({ length: d.n }, (_, i) => i);
  const res = rowMask(w.filter, w.dataset_id!, report);
  if ("error" in res) return { error: `filter: ${res.error}` };
  const out: number[] = [];
  res.mask.forEach((ok, i) => ok && out.push(i));
  return out;
}

function reduce(values: number[], agg: Aggregate, rowsInBucket: number): number | null {
  if (agg === "count") return rowsInBucket;
  if (!values.length) return null;
  switch (agg) {
    case "avg":
      return values.reduce((a, b) => a + b, 0) / values.length;
    case "min":
      return Math.min(...values);
    case "max":
      return Math.max(...values);
    case "none":
      return values[values.length - 1];
    default:
      return values.reduce((a, b) => a + b, 0);
  }
}

const label = (v: Scalar): string => (v === null ? "(blank)" : String(v));

/** Unique values in first-appearance order (identity-stable colors), optionally sorted. */
function uniq(values: Scalar[], sort: boolean): Scalar[] {
  const seen = new Set<string>();
  const out: Scalar[] = [];
  for (const v of values) {
    const k = label(v);
    if (!seen.has(k)) {
      seen.add(k);
      out.push(v);
    }
  }
  if (sort) out.sort((a, b) => (a === null ? 1 : b === null ? -1 : a < b ? -1 : a > b ? 1 : 0));
  return out;
}

export function buildChartView(w: Widget, spec: ReportSpec, report: ComputedReport): ChartView {
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  if (!ds || !report.data[ds.id]) return { kind: "error", message: `unknown dataset ${w.dataset_id}` };
  const d = report.data[ds.id];
  const colOf = (id: string | null) => (id ? ds.columns.find((c) => c.id === id) : undefined);
  const xCol = colOf(w.x);
  const yIds = (w.y ?? []).filter((id) => colOf(id));
  if (!xCol || !yIds.length) return { kind: "error", message: "chart needs x and y columns" };
  const rows = filteredRows(w, report);
  if ("error" in rows) return { kind: "error", message: rows.error };
  const agg: Aggregate = w.aggregate ?? "sum";
  const xs = d.cols[xCol.id];
  const groupCol = colOf(w.group_by);
  const type = w.chart_type ?? "bar";

  if (type === "scatter") {
    const yv = d.cols[yIds[0]];
    const groups = groupCol ? uniq(rows.map((i) => d.cols[groupCol.id][i]), false) : [null];
    const keep = groups.slice(0, MAX_SCATTER_SERIES).map(label);
    const series = new Map<string, [number, number][]>();
    for (const i of rows) {
      const x = xs[i];
      const y = yv[i];
      if (typeof x !== "number" || typeof y !== "number") continue;
      let g = groupCol ? label(d.cols[groupCol.id][i]) : colOf(yIds[0])!.label;
      if (groupCol && !keep.includes(g)) g = "Other";
      if (!series.has(g)) series.set(g, []);
      series.get(g)!.push([x, y]);
    }
    return {
      kind: "scatter",
      xLabel: xCol.label,
      yLabel: colOf(yIds[0])!.label,
      series: [...series.entries()].map(([name, data]) => ({ name, data })),
    };
  }

  if (type === "pie") {
    const yv = d.cols[yIds[0]];
    const buckets = new Map<string, { vals: number[]; n: number }>();
    for (const i of rows) {
      const k = label(xs[i]);
      const b = buckets.get(k) ?? { vals: [], n: 0 };
      b.n++;
      const v = yv[i];
      if (typeof v === "number") b.vals.push(v);
      buckets.set(k, b);
    }
    let slices = [...buckets.entries()]
      .map(([name, b]) => ({ name, value: reduce(b.vals, agg === "none" ? "sum" : agg, b.n) ?? 0 }))
      .filter((s) => s.value > 0);
    if (slices.length > MAX_SERIES) {
      const sorted = [...slices].sort((a, b) => b.value - a.value);
      const keep = new Set(sorted.slice(0, MAX_SERIES - 1).map((s) => s.name));
      const other = slices.filter((s) => !keep.has(s.name)).reduce((s, x) => s + x.value, 0);
      slices = [...slices.filter((s) => keep.has(s.name)), { name: "Other", value: other }];
    }
    return { kind: "pie", slices };
  }

  // cartesian: line / bar / stacked_bar / area
  const sortX = xCol.type === "date" || xCol.type === "number";
  if (agg === "none" && !groupCol) {
    const ordered = sortX
      ? [...rows].sort((a, b) => {
          const x = xs[a], y = xs[b];
          return x === null ? 1 : y === null ? -1 : x < y ? -1 : x > y ? 1 : 0;
        })
      : rows;
    return {
      kind: "cartesian",
      categories: ordered.map((i) => label(xs[i])),
      series: yIds.map((id) => ({
        name: colOf(id)!.label,
        data: ordered.map((i) => {
          const v = d.cols[id][i];
          return typeof v === "number" ? v : null;
        }),
      })),
    };
  }

  const cats = uniq(rows.map((i) => xs[i]), sortX).map(label);
  const catIndex = new Map(cats.map((c, i) => [c, i]));
  let groupNames: string[] = [];
  let groupOf = (_i: number): string => "";
  if (groupCol) {
    const all = uniq(rows.map((i) => d.cols[groupCol.id][i]), false).map(label);
    const keep = new Set(all.length > MAX_SERIES ? topGroups(all, rows, groupCol.id, yIds[0], report, ds.id) : all);
    groupNames = all.filter((g) => keep.has(g));
    if (all.length > keep.size) groupNames.push("Other");
    groupOf = (i) => {
      const g = label(d.cols[groupCol.id][i]);
      return keep.has(g) ? g : "Other";
    };
  }

  const series: { name: string; data: (number | null)[] }[] = [];
  for (const yId of yIds) {
    const yLabel = colOf(yId)!.label;
    const keys = groupCol ? groupNames : [""];
    const buckets = new Map<string, { vals: number[]; n: number }[]>();
    for (const k of keys) buckets.set(k, cats.map(() => ({ vals: [], n: 0 })));
    for (const i of rows) {
      const b = buckets.get(groupOf(i))![catIndex.get(label(xs[i]))!];
      b.n++;
      const v = d.cols[yId][i];
      if (typeof v === "number") b.vals.push(v);
    }
    for (const k of keys) {
      const name = !groupCol ? yLabel : yIds.length > 1 ? `${yLabel} · ${k}` : k;
      series.push({ name, data: buckets.get(k)!.map((b) => reduce(b.vals, agg, b.n)) });
    }
  }
  return { kind: "cartesian", categories: cats, series: series.slice(0, MAX_SERIES + 1) };
}

/** Keep the largest MAX_SERIES-1 groups by total y; the rest fold into "Other". */
function topGroups(all: string[], rows: number[], groupId: string, yId: string, report: ComputedReport, dsId: string): string[] {
  const d = report.data[dsId];
  const totals = new Map<string, number>(all.map((g) => [g, 0]));
  for (const i of rows) {
    const v = d.cols[yId][i];
    if (typeof v === "number") totals.set(label(d.cols[groupId][i]), (totals.get(label(d.cols[groupId][i])) ?? 0) + v);
  }
  return [...totals.entries()].sort((a, b) => b[1] - a[1]).slice(0, MAX_SERIES - 1).map(([g]) => g);
}

/** Table rows: filter -> sort -> limit. Returns dataset row indices (edits map back to the spec). */
export function buildTableRows(
  w: Widget,
  report: ComputedReport,
  sort: { col: string; dir: "asc" | "desc" } | null,
  showAll: boolean,
): { rows: number[]; total: number } | { error: string } {
  const d = report.data[w.dataset_id!];
  if (!d) return { error: `unknown dataset ${w.dataset_id}` };
  const filtered = filteredRows(w, report);
  if ("error" in filtered) return filtered;
  const s = sort ?? (w.sort_by ? { col: w.sort_by, dir: w.sort_dir ?? "asc" } : null);
  let rows = filtered;
  if (s && d.cols[s.col]) {
    const v = d.cols[s.col];
    const dir = s.dir === "desc" ? -1 : 1;
    rows = [...filtered].sort((a, b) => {
      const x = v[a], y = v[b];
      if (x === y) return a - b;
      if (x === null) return 1;
      if (y === null) return -1;
      return (x < y ? -1 : 1) * dir;
    });
  }
  const total = rows.length;
  if (!showAll && w.limit) rows = rows.slice(0, w.limit);
  return { rows, total };
}
