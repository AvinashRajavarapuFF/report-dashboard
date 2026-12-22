// Excel export model: everything the dashboard shows, with the values computed here in the browser.
// The backend (services/excel.py) lays it out as sheets; it does not evaluate formulas itself.
import type { Cell, Column, NarrativeBasis, ReportSpec, Widget } from "../api/types";
import { type ComputedReport } from "./compute";
import { isErr, type Value } from "./formula";
import { formatValue, isPercentParam, metricFmt, overrideFmt, paramFmt } from "./format";
import { PLACEHOLDER_RE, isNarrativeStale } from "./placeholders";
import { buildChartView, buildTableRows } from "./views";

export interface ExportWidget {
  id: string;
  section: string;
  type: Widget["type"];
  title: string;
  error: string | null;
  metric_id: string | null;
  compare_metric_id: string | null;
  chart_type: string | null;
  dataset_id: string | null;
  settings: string;
  headers: string[];
  rows: Cell[][];
  text: string | null;
  stale: boolean;
}

export interface ExportModel {
  version: number;
  summary: string;
  parameters: {
    id: string; label: string; value: number; text: string; kind: string; unit: string | null;
    percent: boolean; min: number | null; max: number | null; rationale: string;
  }[];
  metrics: {
    id: string; label: string; value: Cell; text: string; format: string; unit: string | null;
    decimals: number; formula: string; description: string; error: string | null;
  }[];
  sections: { title: string; description: string | null }[];
  widgets: ExportWidget[];
  datasets: {
    id: string; label: string; source: string;
    columns: (Pick<Column, "id" | "label" | "type" | "unit" | "formula" | "editable"> & { error: string | null })[];
    rows: Cell[][];
  }[];
  sources: ReportSpec["sources"];
  warnings: string[];
}

const cell = (v: Value | undefined): Cell => (v === undefined || isErr(v) ? null : v);
const withUnit = (label: string, unit: string | null) => (unit && unit !== "units" ? `${label} (${unit})` : label);

/** Narrative as plain text: placeholders become their values; Markdown emphasis and links are dropped. */
export function narrativeText(markdown: string, spec: ReportSpec, report: ComputedReport): string {
  const filled = markdown.replace(PLACEHOLDER_RE, (_all, sigil: string, id: string, override?: string) => {
    if (sigil === "@") {
      const m = spec.metrics.find((x) => x.id === id);
      if (!m) return `[missing: ${id}]`;
      const v = report.metrics[id];
      return isErr(v) ? "—" : formatValue(v, overrideFmt(metricFmt(m), override));
    }
    const p = spec.parameters.find((x) => x.id === id);
    return p ? formatValue(p.value, overrideFmt(paramFmt(p), override)) : `[missing: ${id}]`;
  });
  return filled
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/(\*\*|__)(.+?)\1/g, "$2")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*[-*]\s+/gm, "• ")
    .trim();
}

function chartWidget(w: Widget, spec: ReportSpec, report: ComputedReport): Pick<ExportWidget, "headers" | "rows" | "error"> {
  const view = buildChartView(w, spec, report);
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  const xLabel = ds?.columns.find((c) => c.id === w.x)?.label ?? "Category";
  switch (view.kind) {
    case "error":
      return { headers: [], rows: [], error: view.message };
    case "pie":
      return { headers: [xLabel, ds?.columns.find((c) => c.id === w.y?.[0])?.label ?? "Value"], rows: view.slices.map((s) => [s.name, s.value]), error: null };
    case "scatter":
      return {
        headers: ["Series", view.xLabel, view.yLabel],
        rows: view.series.flatMap((s) => s.data.map(([x, y]) => [s.name, x, y] as Cell[])),
        error: null,
      };
    default:
      return {
        headers: [xLabel, ...view.series.map((s) => s.name)],
        rows: view.categories.map((c, i) => [c, ...view.series.map((s) => s.data[i])]),
        error: null,
      };
  }
}

function tableWidget(w: Widget, spec: ReportSpec, report: ComputedReport): Pick<ExportWidget, "headers" | "rows" | "error"> {
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  const data = ds && report.data[ds.id];
  if (!ds || !data) return { headers: [], rows: [], error: `unknown dataset ${w.dataset_id}` };
  const ids = w.columns?.length ? w.columns : ds.columns.map((c) => c.id);
  const cols = ids.map((id) => ds.columns.find((c) => c.id === id)).filter((c): c is Column => !!c);
  const view = buildTableRows(w, report, null, true); // all rows, not only the first `limit`
  if ("error" in view) return { headers: cols.map((c) => withUnit(c.label, c.unit)), rows: [], error: view.error };
  return {
    headers: cols.map((c) => withUnit(c.label, c.unit)),
    rows: view.rows.map((i) => cols.map((c) => data.cols[c.id]?.[i] ?? null)),
    error: null,
  };
}

function settingsText(w: Widget, spec: ReportSpec): string {
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  const col = (id: string | null) => (id ? ds?.columns.find((c) => c.id === id)?.label ?? id : null);
  const parts: string[] = [];
  if (ds) parts.push(`Data: ${ds.label}`);
  if (w.type === "chart") {
    if (w.x) parts.push(`X: ${col(w.x)}`);
    if (w.y?.length) parts.push(`Y: ${w.y.map(col).join(", ")}`);
    if (w.group_by) parts.push(`Grouped by: ${col(w.group_by)}`);
    parts.push(`Aggregate: ${w.aggregate ?? "sum"}`);
  }
  if (w.filter) parts.push(`Filter: ${w.filter}`);
  if (w.type === "table" && w.sort_by) parts.push(`Sorted by: ${col(w.sort_by)} ${w.sort_dir ?? "asc"}`);
  return parts.join(" · ");
}

export function buildExportModel(spec: ReportSpec, report: ComputedReport, version: number, basis: NarrativeBasis | null): ExportModel {
  const widgets: ExportWidget[] = [];
  for (const sec of spec.sections) {
    for (const w of sec.widgets) {
      const base: ExportWidget = {
        id: w.id, section: sec.title, type: w.type, title: w.title, error: null,
        metric_id: w.metric_id, compare_metric_id: w.compare_metric_id, chart_type: w.chart_type,
        dataset_id: w.dataset_id, settings: settingsText(w, spec), headers: [], rows: [], text: null, stale: false,
      };
      if (w.type === "chart") Object.assign(base, chartWidget(w, spec, report));
      else if (w.type === "table") Object.assign(base, tableWidget(w, spec, report));
      else if (w.type === "text") {
        base.text = narrativeText(w.markdown ?? "", spec, report);
        base.stale = isNarrativeStale(w.markdown ?? "", basis, report);
      } else if (w.type === "kpi") {
        const v = w.metric_id ? report.metrics[w.metric_id] : undefined;
        if (v === undefined) base.error = `unknown metric ${w.metric_id}`;
        else if (isErr(v)) base.error = v.error;
      }
      widgets.push(base);
    }
  }

  return {
    version,
    summary: spec.summary,
    parameters: spec.parameters.map((p) => ({
      id: p.id, label: p.label, value: p.value, text: formatValue(p.value, paramFmt(p)), kind: p.kind,
      unit: p.unit, percent: isPercentParam(p), min: p.min, max: p.max, rationale: p.rationale,
    })),
    metrics: spec.metrics.map((m) => {
      const v = report.metrics[m.id];
      return {
        id: m.id, label: m.label, value: cell(v), text: formatValue(v, metricFmt(m)), format: m.format, unit: m.unit,
        decimals: m.decimals, formula: m.formula, description: m.description,
        error: isErr(v) ? v.error : (report.formulaErrors[`metric:${m.id}`] ?? null),
      };
    }),
    sections: spec.sections.map((s) => ({ title: s.title, description: s.description })),
    widgets,
    datasets: spec.datasets.map((ds) => {
      const data = report.data[ds.id];
      return {
        id: ds.id, label: ds.label, source: ds.source,
        columns: ds.columns.map((c) => ({
          id: c.id, label: c.label, type: c.type, unit: c.unit, formula: c.formula, editable: c.editable,
          error: report.formulaErrors[`col:${ds.id}.${c.id}`] ?? data?.colErrors[c.id] ?? null,
        })),
        rows: Array.from({ length: data?.n ?? 0 }, (_, i) => ds.columns.map((c) => data.cols[c.id]?.[i] ?? null)),
      };
    }),
    sources: spec.sources,
    warnings: spec.warnings,
  };
}
