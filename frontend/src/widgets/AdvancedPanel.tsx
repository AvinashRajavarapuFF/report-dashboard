import { useState } from "react";
import type { ReportSpec } from "../api/types";
import type { ComputedReport } from "../lib/compute";
import { catalogOf } from "../lib/compute";
import { checkFormula } from "../lib/formula";
import { formatValue, metricFmt } from "../lib/format";
import { useEditor } from "../store/editor";

/** Advanced mode: edit metric formulas and computed columns with live parse errors. */
export function AdvancedPanel({ spec, report }: { spec: ReportSpec; report: ComputedReport }) {
  const setMetric = useEditor((s) => s.setMetric);
  const setColumnFormula = useEditor((s) => s.setColumnFormula);
  const cat = catalogOf(spec);

  return (
    <section className="card mb-6 p-4">
      <h2 className="mb-1 font-semibold">Formulas</h2>
      <p className="muted mb-4 text-xs">
        Metrics: <code>sum|avg|min|max|median(ds.col[, condition])</code>, <code>count(ds[, condition])</code>,{" "}
        <code>distinct</code>, <code>first</code>, <code>last</code>, <code>@metric</code>, <code>$param</code>,{" "}
        <code>if</code>, <code>round</code>, <code>abs</code>, <code>least</code>, <code>greatest</code>, <code>safe_div</code>,{" "}
        <code>pct_change</code>, <code>coalesce</code>. Columns: other column ids of the same dataset and <code>$param</code>.
      </p>
      <div className="space-y-3">
        {spec.metrics.map((m) => (
          <FormulaRow
            key={m.id}
            label={`@${m.id}`}
            hint={m.label}
            value={m.formula}
            result={formatValue(report.metrics[m.id], metricFmt(m))}
            runtimeError={report.formulaErrors[`metric:${m.id}`]}
            check={(f) => checkFormula(f, { kind: "metric" }, cat)}
            onCommit={(f) => setMetric(m.id, { formula: f })}
          />
        ))}
        {spec.datasets.flatMap((ds) =>
          ds.columns
            .filter((c) => c.formula !== null)
            .map((c) => (
              <FormulaRow
                key={`${ds.id}.${c.id}`}
                label={`${ds.id}.${c.id}`}
                hint={`${c.label} (computed column)`}
                value={c.formula ?? ""}
                result={report.data[ds.id]?.colErrors[c.id] ? "error" : "per row"}
                runtimeError={report.formulaErrors[`col:${ds.id}.${c.id}`] ?? report.data[ds.id]?.colErrors[c.id]}
                check={(f) => checkFormula(f, { kind: "row", ds: ds.id }, cat)}
                onCommit={(f) => setColumnFormula(ds.id, c.id, f)}
              />
            )),
        )}
      </div>
    </section>
  );
}

function FormulaRow(props: {
  label: string;
  hint: string;
  value: string;
  result: string;
  runtimeError?: string;
  check: (f: string) => string | null;
  onCommit: (f: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const text = draft ?? props.value;
  const parseError = draft !== null ? props.check(draft) : null;
  const error = parseError ?? (draft === null ? props.runtimeError : undefined);
  return (
    <div className="grid gap-1 md:grid-cols-[12rem_1fr_8rem] md:items-center md:gap-3">
      <div className="min-w-0">
        <code className="block truncate text-xs font-semibold">{props.label}</code>
        <span className="muted block truncate text-xs">{props.hint}</span>
      </div>
      <div>
        <input
          className={`input font-mono text-xs ${error ? "outline-2 outline-red-500" : ""}`}
          value={text}
          spellCheck={false}
          aria-label={`Formula for ${props.label}`}
          aria-invalid={!!error}
          onChange={(e) => {
            const f = e.target.value;
            setDraft(f);
            if (!props.check(f)) props.onCommit(f); // apply as soon as it is valid: instant recompute
          }}
          onBlur={() => setDraft(null)}
        />
        {error && <p className="mt-0.5 text-xs text-red-600">⚠ {error}</p>}
      </div>
      <span className="tabular text-right text-sm">{props.result}</span>
    </div>
  );
}
