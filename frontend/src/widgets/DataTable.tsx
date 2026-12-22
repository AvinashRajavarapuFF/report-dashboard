import { useVirtualizer } from "@tanstack/react-virtual";
import { memo, startTransition, useMemo, useRef, useState } from "react";
import type { Cell, Column, ReportSpec, Widget } from "../api/types";
import type { ComputedReport } from "../lib/compute";
import type { Scalar } from "../lib/formula";
import { formatNumber, parseNumberInput } from "../lib/format";
import { buildTableRows } from "../lib/views";
import { useEditor } from "../store/editor";

const ROW_H = 34;

function display(v: Scalar, col: Column): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") {
    if (col.unit && /^[A-Z]{3}$/.test(col.unit))
      return formatNumber(v, { format: "currency", unit: col.unit, decimals: Number.isInteger(v) ? 0 : 2 });
    return formatNumber(v, { format: "number", unit: col.unit === "%" ? "%" : null, decimals: 4 });
  }
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return v;
}

/** Parse input for a raw cell; undefined = invalid. */
function parseCell(raw: string, col: Column): Cell | undefined {
  if (col.type === "number") return parseNumberInput(raw, "plain");
  const s = raw.trim();
  if (s === "") return null;
  if (col.type === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s) || Number.isNaN(Date.parse(s))) return undefined;
    return s;
  }
  if (col.type === "boolean") {
    if (/^(true|yes|1)$/i.test(s)) return true;
    if (/^(false|no|0)$/i.test(s)) return false;
    return undefined;
  }
  return raw;
}

interface Props {
  w: Widget;
  spec: ReportSpec;
  report: ComputedReport;
}

export const DataTable = memo(function DataTable({ w, spec, report }: Props) {
  const ds = spec.datasets.find((d) => d.id === w.dataset_id);
  const [sort, setSort] = useState<{ col: string; dir: "asc" | "desc" } | null>(null);
  const [showAll, setShowAll] = useState(false);
  const addRow = useEditor((s) => s.addRow);
  const deleteRow = useEditor((s) => s.deleteRow);
  const scroller = useRef<HTMLDivElement>(null);

  const columns = useMemo(() => {
    if (!ds) return [];
    const ids = w.columns?.length ? w.columns : ds.columns.map((c) => c.id);
    return ids.map((id) => ds.columns.find((c) => c.id === id)).filter((c): c is Column => !!c);
  }, [ds, w.columns]);

  const view = useMemo(() => buildTableRows(w, report, sort, showAll), [w, report, sort, showAll]);
  const rows = "rows" in view ? view.rows : [];
  const virt = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW_H,
    overscan: 12,
  });

  if (!ds) return <p className="text-sm text-red-600">⚠ unknown dataset {w.dataset_id}</p>;
  const data = report.data[ds.id];
  const big = ds.rows.length > 2000;
  const template = `${columns.map((c) => (c.type === "string" ? "minmax(8rem,1.5fr)" : "minmax(6rem,1fr)")).join(" ")} 2rem`;

  return (
    <div className="card h-full p-4">
      <div className="mb-2 flex items-center gap-2">
        <h3 className="mr-auto truncate font-medium">{w.title}</h3>
        <span className="muted text-xs">{ds.source}</span>
      </div>
      {"error" in view ? (
        <p className="text-sm text-red-600">⚠ {view.error}</p>
      ) : (
        <>
          <div ref={scroller} className="max-h-[420px] overflow-auto rounded border border-black/10 dark:border-white/10" role="grid" aria-rowcount={rows.length}>
            <div className="min-w-max">
              <div
                className="sticky top-0 z-10 grid border-b border-black/10 bg-[var(--surface-1)] text-xs font-medium dark:border-white/10"
                style={{ gridTemplateColumns: template }}
                role="row"
              >
                {columns.map((c) => {
                  const active = sort?.col === c.id;
                  const err = data.colErrors[c.id];
                  return (
                    <button
                      key={c.id}
                      role="columnheader"
                      className={`muted flex items-center gap-1 px-2 py-2 text-left ${c.type === "number" ? "justify-end" : ""}`}
                      title={c.formula ? `= ${c.formula}${err ? `\n⚠ ${err}` : ""}` : c.label}
                      onClick={() =>
                        setSort(active ? (sort!.dir === "asc" ? { col: c.id, dir: "desc" } : null) : { col: c.id, dir: "asc" })
                      }
                    >
                      <span className="truncate">{c.label}</span>
                      {c.formula && <span aria-label="computed">ƒ</span>}
                      {err && <span className="text-red-600">⚠</span>}
                      {active && <span aria-hidden>{sort!.dir === "asc" ? "↑" : "↓"}</span>}
                    </button>
                  );
                })}
                <span />
              </div>
              <div style={{ height: virt.getTotalSize(), position: "relative" }}>
                {virt.getVirtualItems().map((vi) => {
                  const r = rows[vi.index];
                  return (
                    <div
                      key={r}
                      role="row"
                      className="group absolute left-0 grid w-full border-b border-black/5 text-sm dark:border-white/5"
                      style={{ gridTemplateColumns: template, height: ROW_H, transform: `translateY(${vi.start}px)` }}
                    >
                      {columns.map((c) =>
                        c.editable && !c.formula ? (
                          <EditableCell key={c.id} dsId={ds.id} row={r} col={c} value={data.cols[c.id][r]} transition={big} />
                        ) : (
                          <div
                            key={c.id}
                            role="gridcell"
                            className={`tabular truncate px-2 py-1.5 ${c.type === "number" ? "text-right" : ""} ${c.formula ? "muted" : ""}`}
                          >
                            {display(data.cols[c.id][r], c)}
                          </div>
                        ),
                      )}
                      <button
                        className="opacity-0 group-hover:opacity-100 focus:opacity-100"
                        title="Delete row"
                        aria-label={`Delete row ${r + 1}`}
                        onClick={() => deleteRow(ds.id, r)}
                      >
                        ×
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
          <div className="mt-2 flex items-center gap-2 text-xs">
            <span className="muted mr-auto">
              Showing {rows.length.toLocaleString()} of {view.total.toLocaleString()} rows
              {w.filter ? ` (filter: ${w.filter})` : ""}
            </span>
            {w.limit && view.total > w.limit && (
              <button className="btn px-2 py-0.5 text-xs" onClick={() => setShowAll((x) => !x)}>
                {showAll ? `Show first ${w.limit}` : "Show all"}
              </button>
            )}
            <button className="btn px-2 py-0.5 text-xs" onClick={() => addRow(ds.id)}>
              Add row
            </button>
          </div>
        </>
      )}
    </div>
  );
});

function EditableCell({ dsId, row, col, value, transition }: { dsId: string; row: number; col: Column; value: Scalar; transition: boolean }) {
  const setCell = useEditor((s) => s.setCell);
  const [draft, setDraft] = useState<string | null>(null);
  const invalid = draft !== null && parseCell(draft, col) === undefined;

  const commit = () => {
    if (draft === null) return;
    const v = parseCell(draft, col);
    if (v === undefined) return; // keep editing; red outline explains why
    setDraft(null);
    if (v !== value) {
      const apply = () => setCell(dsId, row, col.id, v);
      if (transition) startTransition(apply);
      else apply();
    }
  };

  if (draft === null)
    return (
      <button
        role="gridcell"
        className={`tabular truncate px-2 py-1.5 text-left hover:bg-blue-500/10 ${col.type === "number" ? "text-right" : ""}`}
        title="Click to edit"
        onClick={() => setDraft(value === null ? "" : String(value))}
      >
        {display(value, col) || <span className="muted">—</span>}
      </button>
    );
  return (
    <input
      autoFocus
      aria-label={`${col.label}, row ${row + 1}`}
      aria-invalid={invalid}
      title={invalid ? `Not a valid ${col.type}${col.type === "date" ? " (YYYY-MM-DD)" : ""}` : undefined}
      className={`tabular w-full bg-transparent px-2 text-sm outline-2 ${invalid ? "outline-red-500" : "outline-blue-500"} ${col.type === "number" ? "text-right" : ""}`}
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => (invalid ? setDraft(null) : commit())}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
        if (e.key === "Escape") setDraft(null);
      }}
    />
  );
}
