import { memo } from "react";
import type { Metric, Widget } from "../api/types";
import { type Value, isErr } from "../lib/formula";
import { formatNumber, formatValue, metricFmt } from "../lib/format";

interface Props {
  w: Widget;
  metric: Metric | undefined;
  value: Value;
  compareMetric: Metric | undefined;
  compareValue: Value;
  inputs: { metrics: string[]; params: string[]; columns: string[] };
}

export const Kpi = memo(function Kpi({ w, metric, value, compareMetric, compareValue, inputs }: Props) {
  if (!metric) return <WidgetError title={w.title} message={`unknown metric ${w.metric_id}`} />;
  const fmt = metricFmt(metric);
  const err = isErr(value) ? value.error : null;

  let delta: { text: string; good: boolean | null; up: boolean } | null = null;
  if (compareMetric && typeof value === "number" && typeof compareValue === "number") {
    const diff = value - compareValue;
    const pct = compareValue !== 0 ? diff / Math.abs(compareValue) : null;
    const up = diff >= 0;
    const good = w.good_direction === "up" ? up : w.good_direction === "down" ? !up : null;
    const abs = formatNumber(Math.abs(diff), metric.format === "percent" ? { ...fmt, decimals: Math.max(1, fmt.decimals) } : fmt);
    const pctText = pct === null || metric.format === "percent" ? "" : ` (${up ? "+" : "−"}${formatNumber(Math.abs(pct), { format: "percent", unit: null, decimals: 1 })})`;
    delta = { text: `${up ? "+" : "−"}${abs}${pctText} vs ${compareMetric.label}`, good, up };
  }

  return (
    <div className="card h-full p-4">
      <div className="muted mb-1 truncate text-sm" title={metric.description}>
        {w.title}
      </div>
      <div
        className="text-3xl font-semibold"
        title={err ? `Cannot compute: ${err}` : value === null ? "No value (empty data or division by zero)" : `${metric.label} = ${metric.formula}`}
      >
        {formatValue(value, fmt)}
        {err && (
          <span className="ml-2 align-middle text-xs font-medium text-red-600" role="img" aria-label="error">
            ⚠
          </span>
        )}
      </div>
      {delta && (
        <div
          className="mt-1 text-sm font-medium"
          style={{ color: delta.good === null ? "var(--text-secondary)" : delta.good ? "var(--delta-good)" : "var(--delta-bad)" }}
        >
          <span aria-hidden>{delta.up ? "▲" : "▼"}</span> {delta.text}
        </div>
      )}
      <details className="mt-2 text-xs">
        <summary className="muted cursor-pointer select-none">How is this calculated?</summary>
        <p className="mt-1">{metric.description}</p>
        <code className="mt-1 block break-words rounded bg-black/5 p-1 dark:bg-white/10">{metric.formula}</code>
        {(inputs.columns.length > 0 || inputs.params.length > 0 || inputs.metrics.length > 0) && (
          <p className="muted mt-1">
            Inputs: {[...inputs.columns, ...inputs.params.map((p) => `$${p}`), ...inputs.metrics.map((m) => `@${m}`)].join(", ")}
          </p>
        )}
        {err && <p className="mt-1 text-red-600">{err}</p>}
      </details>
    </div>
  );
});

export function WidgetError({ title, message }: { title: string; message: string }) {
  return (
    <div className="card h-full p-4">
      <div className="mb-1 font-medium">{title}</div>
      <p className="text-sm text-red-600">⚠ {message}</p>
    </div>
  );
}
