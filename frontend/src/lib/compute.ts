// computeReport(spec): pure, memoized in stages so an edit only redoes what depends on it.
//   1. plan    (dependency graph + compiled formulas): keyed on ids + formulas, not values
//   2. columns (raw -> columnar), per dataset: keyed on `rows` identity (immer keeps it for untouched datasets)
//   3. computed columns: keyed on rows identity + the parameter values they read
//   4. metrics: recomputed every time (cheap)
import type { Cell, Dataset, ReportSpec } from "../api/types";
import {
  type Catalog,
  type Compiled,
  type DataCols,
  type Env,
  type Fn,
  type Scalar,
  type Value,
  catalogKey,
  compileMetric,
  compileRow,
  isErr,
} from "./formula";

export interface ComputedDataset extends DataCols {
  colErrors: Record<string, string>;
}

export interface ComputedReport {
  data: Record<string, ComputedDataset>;
  params: Record<string, number>;
  metrics: Record<string, Value>;
  /** Compile / cycle errors by node: "metric:<id>" or "col:<ds>.<col>". */
  formulaErrors: Record<string, string>;
  catalog: Catalog;
  catKey: string;
  ms: number;
}

interface DsPlan {
  computed: { id: string; fn: Fn }[];
  paramDeps: string[];
}

interface Plan {
  key: string;
  catalog: Catalog;
  catKey: string;
  datasets: Record<string, DsPlan>;
  metrics: { id: string; fn: Fn | null }[];
  errors: Record<string, string>;
}

export function catalogOf(spec: ReportSpec): Catalog {
  const datasets: Record<string, Set<string>> = {};
  for (const ds of spec.datasets) datasets[ds.id] = new Set(ds.columns.map((c) => c.id));
  return {
    datasets,
    params: new Set(spec.parameters.map((p) => p.id)),
    metrics: new Set(spec.metrics.map((m) => m.id)),
  };
}

function structureKey(spec: ReportSpec): string {
  const parts: string[] = [];
  for (const ds of spec.datasets) {
    parts.push(`D${ds.id}`);
    for (const c of ds.columns) parts.push(`${c.id}=${c.formula ?? ""}`);
  }
  parts.push("P" + spec.parameters.map((p) => p.id).join(","));
  for (const m of spec.metrics) parts.push(`M${m.id}=${m.formula}`);
  return parts.join("\u0001");
}

let lastPlan: Plan | null = null;

function buildPlan(spec: ReportSpec): Plan {
  const key = structureKey(spec);
  if (lastPlan && lastPlan.key === key) return lastPlan;

  const catalog = catalogOf(spec);
  const catKey = catalogKey(catalog);
  const errors: Record<string, string> = {};
  const compiled = new Map<string, Compiled>();
  const graph = new Map<string, string[]>();

  for (const ds of spec.datasets) {
    for (const c of ds.columns) {
      if (!c.formula) continue;
      const node = `col:${ds.id}.${c.id}`;
      try {
        const comp = compileRow(c.formula, ds.id, catalog, catKey);
        compiled.set(node, comp);
        graph.set(node, [...comp.deps.columns].map((d) => `col:${d}`));
      } catch (e) {
        errors[node] = (e as Error).message;
      }
    }
  }
  for (const m of spec.metrics) {
    const node = `metric:${m.id}`;
    try {
      const comp = compileMetric(m.formula, catalog, catKey);
      compiled.set(node, comp);
      graph.set(node, [
        ...[...comp.deps.metrics].map((d) => `metric:${d}`),
        ...[...comp.deps.columns].map((d) => `col:${d}`),
      ]);
    } catch (e) {
      errors[node] = (e as Error).message;
    }
  }

  const order = topoOrder(graph, errors);

  const datasets: Record<string, DsPlan> = {};
  for (const ds of spec.datasets) datasets[ds.id] = { computed: [], paramDeps: [] };
  const metrics: Plan["metrics"] = [];
  const metricDone = new Set<string>();
  for (const node of order) {
    const comp = compiled.get(node);
    if (node.startsWith("col:")) {
      const [dsId, colId] = node.slice(4).split(".");
      if (comp && !errors[node]) {
        datasets[dsId].computed.push({ id: colId, fn: comp.fn });
        for (const p of comp.deps.params) if (!datasets[dsId].paramDeps.includes(p)) datasets[dsId].paramDeps.push(p);
      }
    } else {
      const id = node.slice(7);
      metrics.push({ id, fn: comp && !errors[node] ? comp.fn : null });
      metricDone.add(id);
    }
  }
  // metrics that failed to compile are not in the graph: still list them (value = error)
  for (const m of spec.metrics) if (!metricDone.has(m.id)) metrics.push({ id: m.id, fn: null });

  lastPlan = { key, catalog, catKey, datasets, metrics, errors };
  return lastPlan;
}

/** Topological order (dependencies first). Nodes on a cycle get an error and are dropped. */
function topoOrder(graph: Map<string, string[]>, errors: Record<string, string>): string[] {
  const state = new Map<string, 1 | 2>();
  const out: string[] = [];
  const stack: string[] = [];
  const visit = (n: string): void => {
    const s = state.get(n);
    if (s === 2) return;
    if (s === 1) {
      const cyc = [...stack.slice(stack.indexOf(n)), n];
      const msg = `dependency cycle: ${cyc.map((x) => x.split(":")[1]).join(" -> ")}`;
      for (const c of cyc) errors[c] = msg;
      return;
    }
    state.set(n, 1);
    stack.push(n);
    for (const d of graph.get(n) ?? []) if (graph.has(d)) visit(d);
    stack.pop();
    state.set(n, 2);
    out.push(n);
  };
  for (const n of graph.keys()) visit(n);
  return out.filter((n) => !errors[n]);
}

// ------------------------------------------------------------------ stage 2-3: datasets

const rawCache = new WeakMap<Cell[][], { columns: Dataset["columns"]; cols: Record<string, Scalar[]> }>();

function columnar(ds: Dataset): Record<string, Scalar[]> {
  const hit = rawCache.get(ds.rows);
  if (hit && hit.columns === ds.columns) return hit.cols;
  const cols: Record<string, Scalar[]> = {};
  ds.columns.forEach((c, j) => {
    const arr: Scalar[] = new Array(ds.rows.length);
    if (!c.formula) for (let i = 0; i < ds.rows.length; i++) arr[i] = ds.rows[i][j] ?? null;
    cols[c.id] = arr;
  });
  rawCache.set(ds.rows, { columns: ds.columns, cols });
  return cols;
}

const dsCache = new WeakMap<Cell[][], { planKey: string; paramsKey: string; result: ComputedDataset }>();

function computeDataset(ds: Dataset, plan: Plan, params: Record<string, number>): ComputedDataset {
  const dp = plan.datasets[ds.id];
  const paramsKey = dp.paramDeps.map((p) => params[p]).join(",");
  const hit = dsCache.get(ds.rows);
  if (hit && hit.planKey === plan.key && hit.paramsKey === paramsKey) return hit.result;

  const n = ds.rows.length;
  const cols = { ...columnar(ds) };
  const colErrors: Record<string, string> = {};
  for (const c of ds.columns) {
    const err = plan.errors[`col:${ds.id}.${c.id}`];
    if (err) colErrors[c.id] = err;
  }
  const result: ComputedDataset = { n, cols, colErrors };
  const env: Env = { data: { [ds.id]: result }, params, metrics: {} };
  for (const { id, fn } of dp.computed) {
    const arr: Scalar[] = new Array(n);
    cols[id] = arr; // visible to later columns in this dataset
    for (let i = 0; i < n; i++) {
      const v = fn(env, i);
      if (isErr(v)) {
        colErrors[id] ??= v.error;
        arr[i] = null;
      } else arr[i] = typeof v === "number" && !Number.isFinite(v) ? null : v;
    }
  }
  dsCache.set(ds.rows, { planKey: plan.key, paramsKey, result });
  return result;
}

// ------------------------------------------------------------------ stage 4 + entry point

const reportCache = new WeakMap<ReportSpec, ComputedReport>();

export function computeReport(spec: ReportSpec): ComputedReport {
  const hit = reportCache.get(spec);
  if (hit) return hit;
  const t0 = performance.now();
  const plan = buildPlan(spec);

  const params: Record<string, number> = {};
  for (const p of spec.parameters) params[p.id] = p.value;

  const data: Record<string, ComputedDataset> = {};
  for (const ds of spec.datasets) data[ds.id] = computeDataset(ds, plan, params);

  const metrics: Record<string, Value> = {};
  const env: Env = { data, params, metrics };
  for (const { id, fn } of plan.metrics) {
    if (!fn) {
      metrics[id] = { error: plan.errors[`metric:${id}`] ?? "formula error" };
      continue;
    }
    const v = fn(env, 0);
    metrics[id] = typeof v === "number" && !Number.isFinite(v) ? null : v;
  }

  const result: ComputedReport = {
    data,
    params,
    metrics,
    formulaErrors: plan.errors,
    catalog: plan.catalog,
    catKey: plan.catKey,
    ms: performance.now() - t0,
  };
  reportCache.set(spec, result);
  return result;
}

/** Evaluate a row condition (widget filter) over a computed dataset. */
export function rowMask(
  filter: string,
  dsId: string,
  report: ComputedReport,
): { mask: boolean[] } | { error: string } {
  let comp: Compiled;
  try {
    comp = compileRow(filter, dsId, report.catalog, report.catKey);
  } catch (e) {
    return { error: (e as Error).message };
  }
  const d = report.data[dsId];
  const env: Env = { data: report.data, params: report.params, metrics: report.metrics };
  const mask = new Array<boolean>(d.n);
  for (let i = 0; i < d.n; i++) {
    const v = comp.fn(env, i);
    if (isErr(v)) return { error: v.error };
    mask[i] = v !== null && v !== false && v !== 0 && v !== "";
  }
  return { mask };
}

/** Which inputs feed a metric (for the KPI "Explain" view). */
export function metricInputs(spec: ReportSpec, metricId: string): { metrics: string[]; params: string[]; columns: string[] } {
  const m = spec.metrics.find((x) => x.id === metricId);
  if (!m) return { metrics: [], params: [], columns: [] };
  try {
    const comp = compileMetric(m.formula, catalogOf(spec));
    return { metrics: [...comp.deps.metrics], params: [...comp.deps.params], columns: [...comp.deps.columns] };
  } catch {
    return { metrics: [], params: [], columns: [] };
  }
}
