import { useMutation, useQuery } from "@tanstack/react-query";
import { type CSSProperties, type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { keys, queryClient, useAiName, useDashboard } from "../api/hooks";
import type { DashboardDetail, ReportSpec, VersionInfo, Widget } from "../api/types";
import { ConfirmDialog, Dialog, timeAgo } from "../components/Dialog";
import { flushSave, retrySave, useAutosave } from "../hooks/useAutosave";
import { useGeneration } from "../hooks/useGeneration";
import { type ComputedReport, computeReport, metricInputs } from "../lib/compute";
import { buildExportModel } from "../lib/exportModel";
import { formattedMetrics, metricBasis } from "../lib/placeholders";
import { isDirty, useEditor } from "../store/editor";
import { AdvancedPanel } from "../widgets/AdvancedPanel";
import { Chart } from "../widgets/Chart";
import { DataTable } from "../widgets/DataTable";
import { Kpi, WidgetError } from "../widgets/Kpi";
import { Narrative } from "../widgets/Narrative";
import { ParamControl } from "../widgets/ParamControl";

export default function Dashboard() {
  const { id = "" } = useParams();
  const { data: detail, error, isLoading } = useDashboard(id);
  const gen = useGeneration(id, detail?.status);

  // Load server state into the editor: on open, and when the server has a newer version
  // that we did not produce (generation finished, restore, another tab) while we have no local edits.
  const editorId = useEditor((s) => s.id);
  useEffect(() => {
    if (!detail) return;
    const s = useEditor.getState();
    if (s.id !== detail.id || (detail.version > s.version && !isDirty(s))) s.load(detail);
  }, [detail]);

  const spec = useEditor((s) => s.spec);
  const ready = !!detail && editorId === detail.id;
  useAutosave(ready && !!spec);

  if (isLoading) return <p className="muted">Loading…</p>;
  if (error) {
    const notFound = error instanceof ApiError && error.status === 404;
    return (
      <div>
        <p className="mb-3">{notFound ? "This dashboard does not exist (it may have been deleted)." : (error as Error).message}</p>
        <Link to="/" className="btn">
          Back to dashboards
        </Link>
      </div>
    );
  }
  if (!detail || !ready) return null;

  if (!spec) return <NoReport detail={detail} phase={gen.phase} chars={gen.chars} />;
  return <Editor detail={detail} spec={spec} phase={gen.phase} chars={gen.chars} />;
}

// ------------------------------------------------------------------ generating / failed without a report

function Progress({ phase, chars }: { phase: string; chars: number }) {
  const pct = Math.min(95, (chars / 45_000) * 100);
  return (
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span className="pulse first-letter:uppercase">{phase}…</span>
        <span className="muted tabular">{chars ? `${(chars / 1000).toFixed(1)}k chars` : "thinking"}</span>
      </div>
      <div className="h-2 overflow-hidden rounded bg-black/10 dark:bg-white/10" role="progressbar" aria-valuenow={Math.round(pct)}>
        <div className="h-full rounded bg-[#338ced] transition-[width]" style={{ width: `${chars ? pct : 4}%` }} />
      </div>
    </div>
  );
}

function NoReport({ detail, phase, chars }: { detail: DashboardDetail; phase: string; chars: number }) {
  const aiName = useAiName();
  const retry = useMutation({
    mutationFn: () => api.regenerate(detail.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.detail(detail.id) }),
  });
  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="mb-4 text-2xl font-semibold">{detail.title}</h1>
      <div className="card mb-4 p-5">
        {detail.status === "generating" ? (
          <>
            <p className="mb-4 text-sm">{aiName} is reading your files and building the report. This usually takes a minute or two.</p>
            <Progress phase={phase} chars={chars} />
          </>
        ) : (
          <>
            <p className="mb-2 font-medium text-red-600">Generation failed</p>
            <p className="mb-4 text-sm">{detail.error ?? "Unknown error."}</p>
            <button className="btn btn-primary" onClick={() => retry.mutate()} disabled={retry.isPending}>
              Retry
            </button>
            {retry.error && <p className="mt-2 text-sm text-red-600">{(retry.error as Error).message}</p>}
          </>
        )}
      </div>
      <Inputs detail={detail} />
    </div>
  );
}

function Inputs({ detail }: { detail: DashboardDetail }) {
  return (
    <div className="card p-5 text-sm">
      <h2 className="mb-1 font-medium">Requirement</h2>
      <p className="muted mb-3 whitespace-pre-wrap">{detail.requirement}</p>
      {detail.attachments.length > 0 && (
        <>
          <h2 className="mb-1 font-medium">Attachments</h2>
          <ul className="muted">
            {detail.attachments.map((a) => (
              <li key={a.id}>
                {a.filename} ({(a.size_bytes / 1024).toFixed(0)} KB)
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ the editor

function Editor({ detail, spec, phase, chars }: { detail: DashboardDetail; spec: ReportSpec; phase: string; chars: number }) {
  const navigate = useNavigate();
  const aiName = useAiName();
  const report = useMemo(() => computeReport(spec), [spec]);
  const basis = useEditor((s) => s.basis);
  const advanced = useEditor((s) => s.advanced);
  const generating = detail.status === "generating";

  // First open after generation: remember the numbers the narrative was written for.
  useEffect(() => {
    if (!basis && !generating) useEditor.getState().setBasis(metricBasis(report));
  }, [basis, generating, report]);

  useUndoShortcuts(!generating);

  const [refreshing, setRefreshing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const refreshNarrative = useCallback(async () => {
    setRefreshing(true);
    setActionError(null);
    try {
      if (!(await flushSave())) throw new Error("Save your edits first (see the message above).");
      const s = useEditor.getState();
      const r = computeReport(s.spec!);
      const res = await api.refreshNarrative(detail.id, s.version, formattedMetrics(s.spec!, r), metricBasis(r));
      useEditor.getState().replaceFromServer(res.spec, res.version, res.narrative_basis);
      queryClient.setQueryData<DashboardDetail>(keys.detail(detail.id), (d) =>
        d ? { ...d, spec: res.spec, version: res.version, narrative_basis: res.narrative_basis } : d,
      );
    } catch (e) {
      setActionError(`Refresh narrative failed: ${(e as Error).message}`);
    } finally {
      setRefreshing(false);
    }
  }, [detail.id]);

  const kpiInputs = useMemo(() => {
    const out: Record<string, ReturnType<typeof metricInputs>> = {};
    for (const m of spec.metrics) out[m.id] = metricInputs(spec, m.id);
    return out;
  }, [spec]);

  return (
    <div>
      <Header detail={detail} spec={spec} onRefreshNarrative={refreshNarrative} refreshing={refreshing} onDeleted={() => navigate("/")} />
      <SaveBanners />
      {actionError && <Banner tone="error" onClose={() => setActionError(null)}>{actionError}</Banner>}
      {generating && (
        <div className="card mb-4 p-4">
          <p className="mb-2 text-sm">Regenerating with {aiName}. Editing is paused until the new version arrives.</p>
          <Progress phase={phase} chars={chars} />
        </div>
      )}
      {detail.status === "failed" && detail.error && (
        <Banner tone="error">Last regeneration failed: {detail.error} The previous report is shown.</Banner>
      )}

      <fieldset disabled={generating} className="min-w-0">
        {spec.parameters.length > 0 && (
          <section className="card sticky top-16 z-20 mb-6 p-4 shadow-sm" aria-label="Assumptions">
            <h2 className="mb-3 text-sm font-semibold">Assumptions</h2>
            <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
              {spec.parameters.map((p) => (
                <ParamControl key={p.id} p={p} />
              ))}
            </div>
          </section>
        )}

        {advanced && <AdvancedPanel spec={spec} report={report} />}

        {spec.sections.map((sec) => (
          <section key={sec.id} className="mb-8">
            <h2 className="text-lg font-semibold">{sec.title}</h2>
            {sec.description && <p className="muted mb-1 text-sm">{sec.description}</p>}
            <div className="mt-3 grid grid-cols-12 gap-4">
              {sec.widgets.map((w) => (
                <div key={w.id} className="wspan" style={{ "--span": w.span } as CSSProperties}>
                  <WidgetView w={w} spec={spec} report={report} inputs={kpiInputs} onRefresh={refreshNarrative} refreshing={refreshing} />
                </div>
              ))}
            </div>
          </section>
        ))}
      </fieldset>

      <Footer spec={spec} report={report} detail={detail} />
    </div>
  );
}

function WidgetView({
  w,
  spec,
  report,
  inputs,
  onRefresh,
  refreshing,
}: {
  w: Widget;
  spec: ReportSpec;
  report: ComputedReport;
  inputs: Record<string, ReturnType<typeof metricInputs>>;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  const basis = useEditor((s) => s.basis);
  switch (w.type) {
    case "kpi": {
      const metric = spec.metrics.find((m) => m.id === w.metric_id);
      const cmp = w.compare_metric_id ? spec.metrics.find((m) => m.id === w.compare_metric_id) : undefined;
      return (
        <Kpi
          w={w}
          metric={metric}
          value={metric ? report.metrics[metric.id] : null}
          compareMetric={cmp}
          compareValue={cmp ? report.metrics[cmp.id] : null}
          inputs={inputs[w.metric_id ?? ""] ?? EMPTY_INPUTS}
        />
      );
    }
    case "chart":
      return <Chart w={w} spec={spec} report={report} />;
    case "table":
      return <DataTable w={w} spec={spec} report={report} />;
    case "text":
      return <Narrative w={w} spec={spec} report={report} basis={basis} onRefresh={onRefresh} refreshing={refreshing} />;
    default:
      return <WidgetError title={w.title} message={`unknown widget type ${(w as Widget).type}`} />;
  }
}

const EMPTY_INPUTS = { metrics: [], params: [], columns: [] };

function useUndoShortcuts(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, select, [contenteditable]")) return; // native undo in fields
      if (!(e.ctrlKey || e.metaKey)) return;
      const k = e.key.toLowerCase();
      if (k === "z" && !e.shiftKey) {
        e.preventDefault();
        useEditor.getState().undo();
      } else if (k === "y" || (k === "z" && e.shiftKey)) {
        e.preventDefault();
        useEditor.getState().redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);
}

// ------------------------------------------------------------------ header + actions

function SaveLabel() {
  const st = useEditor((s) => s.saveState);
  const text = { saved: "Saved", dirty: "Unsaved changes", saving: "Saving…", error: "Not saved", conflict: "Conflict", invalid: "Not saved (invalid)" }[st];
  const color = st === "saved" ? "var(--text-secondary)" : st === "error" || st === "invalid" || st === "conflict" ? "#dc3c3d" : "var(--text-secondary)";
  return (
    <span className="text-xs" style={{ color }} aria-live="polite">
      {text}
    </span>
  );
}

function Header({
  detail,
  spec,
  onRefreshNarrative,
  refreshing,
  onDeleted,
}: {
  detail: DashboardDetail;
  spec: ReportSpec;
  onRefreshNarrative: () => void;
  refreshing: boolean;
  onDeleted: () => void;
}) {
  const navigate = useNavigate();
  const aiName = useAiName();
  const title = useEditor((s) => s.title);
  const setTitle = useEditor((s) => s.setTitle);
  const canUndo = useEditor((s) => s.past.length > 0);
  const canRedo = useEditor((s) => s.future.length > 0);
  const advanced = useEditor((s) => s.advanced);
  const generating = detail.status === "generating";
  const hasText = spec.sections.some((s) => s.widgets.some((w) => w.type === "text"));

  const [dialog, setDialog] = useState<null | "regen" | "delete" | "history" | "export">(null);
  const [extra, setExtra] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const regen = useMutation({
    mutationFn: async () => {
      await flushSave();
      return api.regenerate(detail.id, extra.trim() || undefined);
    },
    onSuccess: () => {
      setDialog(null);
      setExtra("");
      void queryClient.invalidateQueries({ queryKey: keys.detail(detail.id) });
    },
    onError: (e) => setErr((e as Error).message),
  });
  const dup = useMutation({
    mutationFn: async () => {
      await flushSave();
      return api.duplicate(detail.id);
    },
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
      navigate(`/dashboards/${r.id}`);
    },
    onError: (e) => setErr((e as Error).message),
  });
  const del = useMutation({
    mutationFn: () => api.deleteDashboard(detail.id),
    onSuccess: () => {
      useEditor.setState({ id: null, spec: null }); // nothing left to autosave
      queryClient.removeQueries({ queryKey: keys.detail(detail.id) });
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
      onDeleted();
    },
  });

  return (
    <div className="mb-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Link to="/" className="muted text-sm hover:underline">
          ← Dashboards
        </Link>
        <span className="ml-auto">
          <SaveLabel />
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input
          className="mr-auto min-w-0 flex-1 rounded bg-transparent px-1 text-2xl font-semibold outline-none hover:bg-black/5 focus:bg-black/5 dark:hover:bg-white/5"
          value={title}
          aria-label="Dashboard title"
          disabled={generating}
          onChange={(e) => setTitle(e.target.value)}
        />
        <button className="btn" onClick={() => useEditor.getState().undo()} disabled={!canUndo || generating} title="Undo (Ctrl+Z)">
          ↶ Undo
        </button>
        <button className="btn" onClick={() => useEditor.getState().redo()} disabled={!canRedo || generating} title="Redo (Ctrl+Y)">
          ↷ Redo
        </button>
        {hasText && (
          <button className="btn" onClick={onRefreshNarrative} disabled={refreshing || generating} title={`${aiName} rewrites the prose for the current numbers`}>
            {refreshing ? "Refreshing…" : "Refresh narrative"}
          </button>
        )}
        <button className="btn" onClick={() => setDialog("regen")} disabled={generating}>
          Regenerate
        </button>
        <button className="btn" onClick={() => setDialog("export")} disabled={generating} title="Excel workbook with every value, chart, table and text">
          Export
        </button>
        <details className="relative">
          <summary className="btn list-none">More ▾</summary>
          <div className="card absolute right-0 z-40 mt-1 flex w-48 flex-col p-1 shadow-lg">
            <button className="btn justify-start border-0" onClick={() => setDialog("history")}>
              Version history
            </button>
            <button className="btn justify-start border-0" onClick={() => dup.mutate()} disabled={dup.isPending || generating}>
              Duplicate
            </button>
            <label className="btn justify-start border-0">
              <input type="checkbox" checked={advanced} onChange={(e) => useEditor.getState().setAdvanced(e.target.checked)} />
              Advanced (formulas)
            </label>
            <button className="btn btn-danger justify-start border-0" onClick={() => setDialog("delete")}>
              Delete
            </button>
          </div>
        </details>
      </div>
      <p className="muted mt-1 px-1 text-sm">{spec.summary}</p>
      {err && <Banner tone="error" onClose={() => setErr(null)}>{err}</Banner>}

      <Dialog
        open={dialog === "regen"}
        onClose={() => setDialog(null)}
        title="Regenerate report"
        footer={
          <>
            <button className="btn" onClick={() => setDialog(null)}>
              Cancel
            </button>
            <button className="btn btn-primary" onClick={() => regen.mutate()} disabled={regen.isPending}>
              {regen.isPending ? "Starting…" : "Regenerate"}
            </button>
          </>
        }
      >
        <p className="mb-3">
          {aiName} rebuilds the report from the same attachments and requirement. Your current version stays in the history, so you can
          restore it.
        </p>
        <label htmlFor="extra" className="mb-1 block font-medium">
          Extra instruction (optional)
        </label>
        <textarea id="extra" className="input min-h-24" value={extra} onChange={(e) => setExtra(e.target.value)} placeholder="e.g. Focus on the EU and add a monthly margin chart." />
      </Dialog>

      <ConfirmDialog
        open={dialog === "delete"}
        title="Delete dashboard?"
        message={
          <>
            <strong>{detail.title}</strong>, its attachments and its history will be deleted. This cannot be undone.
          </>
        }
        confirmLabel="Delete"
        danger
        onCancel={() => setDialog(null)}
        onConfirm={() => del.mutate()}
      />

      {dialog === "history" && <HistoryDialog id={detail.id} onClose={() => setDialog(null)} />}
      {dialog === "export" && <ExportDialog id={detail.id} onClose={() => setDialog(null)} />}
    </div>
  );
}

function ExportDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const { data: storage } = useQuery({ queryKey: ["storage"], queryFn: () => api.storage() });
  const [busy, setBusy] = useState<null | "download" | "onedrive">(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const onedrive = !!storage?.enabled;

  const run = async (target: "download" | "onedrive") => {
    setBusy(target);
    setResult(null);
    try {
      // Export the saved version: the file then matches what is stored (and synced) for this dashboard.
      if (!(await flushSave())) throw new Error("Save your edits first (see the message above).");
      const s = useEditor.getState();
      const model = buildExportModel(s.spec!, computeReport(s.spec!), s.version, s.basis);
      if (target === "download") {
        const name = await api.downloadExcel(id, model);
        setResult({ ok: true, text: `Downloaded ${name}` });
      } else {
        const r = await api.exportToOneDrive(id, model);
        setResult({ ok: true, text: `Saved to OneDrive: ${r.saved_to}` });
      }
    } catch (e) {
      setResult({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dialog
      open
      onClose={onClose}
      title="Export to Excel"
      footer={
        <>
          <button className="btn" onClick={onClose}>
            Close
          </button>
          <button
            className="btn"
            onClick={() => void run("onedrive")}
            disabled={!!busy || !onedrive}
            title={onedrive ? `Saves to ${storage?.folder}\\exports` : "OneDrive is not connected (Settings → Storage)"}
          >
            {busy === "onedrive" ? "Saving…" : "Save to OneDrive"}
          </button>
          <button className="btn btn-primary" onClick={() => void run("download")} disabled={!!busy}>
            {busy === "download" ? "Preparing…" : "Download Excel"}
          </button>
        </>
      }
    >
      <p className="mb-2">One workbook with everything on this dashboard, as it is now:</p>
      <ul className="mb-3 list-disc pl-5 text-sm">
        <li>
          <strong>Contents</strong>: summary, requirement, layout with links to each sheet, attachments, sources and warnings
        </li>
        <li>
          <strong>KPIs</strong> and <strong>Assumptions</strong>: values in Excel number formats, with units and formulas
        </li>
        <li>
          <strong>Chart</strong> sheets: the plotted data and an Excel chart. <strong>Table</strong> sheets: all rows, filtered and sorted
        </li>
        <li>
          <strong>Narrative</strong>: the text with current numbers. <strong>Data</strong> sheets: every dataset, computed columns included
        </li>
      </ul>
      <p className="muted text-xs">
        Cells hold values, not live formulas.{" "}
        {onedrive
          ? "Save to OneDrive adds a new dated file to ReportDashboard\\exports; earlier exports are kept."
          : "Save to OneDrive is off because OneDrive is not connected (see Settings → Storage)."}
      </p>
      {result && (
        <p className={`mt-3 break-all text-sm ${result.ok ? "text-green-700" : "text-red-600"}`} role="status">
          {result.text}
        </p>
      )}
    </Dialog>
  );
}

function HistoryDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const [versions, setVersions] = useState<VersionInfo[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const current = useEditor((s) => s.version);
  useEffect(() => {
    api.versions(id).then(setVersions, (e) => setErr((e as Error).message));
  }, [id]);

  const restore = async (v: number) => {
    setErr(null);
    try {
      await flushSave();
      const res = await api.restore(id, v, useEditor.getState().version);
      const fresh = await api.getDashboard(id);
      useEditor.getState().load({ ...fresh, version: res.version });
      queryClient.setQueryData(keys.detail(id), fresh);
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const label = { generated: "Generated by AI", edit: "Edited", narrative: "Narrative refreshed", restore: "Restored" };
  return (
    <Dialog open onClose={onClose} title="Version history" footer={<button className="btn" onClick={onClose}>Close</button>}>
      {err && <p className="mb-2 text-red-600">{err}</p>}
      {!versions && !err && <p className="muted">Loading…</p>}
      <ul className="max-h-80 space-y-1 overflow-auto">
        {versions?.map((v) => (
          <li key={v.version} className="flex items-center gap-2 border-b border-black/5 py-1 dark:border-white/5">
            <span className="tabular w-10 text-right">v{v.version}</span>
            <span className="mr-auto">
              {label[v.reason]} <span className="muted text-xs">{timeAgo(v.created_at)}</span>
            </span>
            {v.version === current ? (
              <span className="muted text-xs">current</span>
            ) : (
              <button className="btn px-2 py-0.5 text-xs" onClick={() => void restore(v.version)}>
                Restore
              </button>
            )}
          </li>
        ))}
      </ul>
      <p className="muted mt-2 text-xs">The last 50 versions are kept. Restoring creates a new version; nothing is lost.</p>
    </Dialog>
  );
}

// ------------------------------------------------------------------ banners + footer

function Banner({ tone, children, onClose }: { tone: "error" | "warn"; children: ReactNode; onClose?: () => void }) {
  return (
    <div
      role="alert"
      className={`mb-4 flex items-center gap-3 rounded-lg border px-3 py-2 text-sm ${tone === "error" ? "border-red-500/40 bg-red-500/10" : "border-amber-500/40 bg-amber-500/10"}`}
    >
      <div className="mr-auto">{children}</div>
      {onClose && (
        <button className="btn px-2 py-0 text-xs" onClick={onClose} aria-label="Dismiss">
          ×
        </button>
      )}
    </div>
  );
}

function SaveBanners() {
  const st = useEditor((s) => s.saveState);
  const errors = useEditor((s) => s.errors);
  const saveError = useEditor((s) => s.saveError);
  const id = useEditor((s) => s.id);

  const reload = async () => {
    if (!id) return;
    const fresh = await api.getDashboard(id);
    queryClient.setQueryData(keys.detail(id), fresh);
    useEditor.getState().load(fresh);
  };

  if (st === "conflict")
    return (
      <Banner tone="warn">
        <span className="mr-2">This dashboard changed elsewhere.</span>
        <button className="btn mr-1 px-2 py-0.5 text-xs" onClick={() => void reload()}>
          Reload (discard mine)
        </button>
        <button className="btn px-2 py-0.5 text-xs" onClick={() => useEditor.getState().keepMine()}>
          Keep mine
        </button>
      </Banner>
    );
  if (st === "invalid")
    return (
      <Banner tone="error">
        <p className="mb-1 font-medium">Not saved: the report has problems.</p>
        <ul className="list-disc pl-5 text-xs">
          {errors.slice(0, 8).map((e) => (
            <li key={e.path + e.message}>
              <code>{e.path}</code>: {e.message}
            </li>
          ))}
        </ul>
        <p className="muted mt-1 text-xs">Fix the formula or undo the last change; it saves automatically once valid.</p>
      </Banner>
    );
  if (st === "error")
    return (
      <Banner tone="error">
        Not saved: {saveError}{" "}
        <button className="btn ml-2 px-2 py-0.5 text-xs" onClick={retrySave}>
          Retry
        </button>
      </Banner>
    );
  return null;
}

function Footer({ spec, report, detail }: { spec: ReportSpec; report: ComputedReport; detail: DashboardDetail }) {
  return (
    <footer className="mt-10 space-y-2 text-sm">
      {spec.warnings.length > 0 && (
        <details className="card p-3" open>
          <summary className="cursor-pointer font-medium">Warnings ({spec.warnings.length})</summary>
          <ul className="mt-2 list-disc pl-5">
            {spec.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </details>
      )}
      <details className="card p-3">
        <summary className="cursor-pointer font-medium">Sources and inputs</summary>
        <ul className="mt-2 list-disc pl-5">
          {spec.sources.map((s, i) => (
            <li key={i}>
              <strong>{s.attachment}</strong>: {s.used_for}
            </li>
          ))}
        </ul>
        <p className="muted mt-2 whitespace-pre-wrap">Requirement: {detail.requirement}</p>
      </details>
      <p className="muted text-xs">Recomputed in {report.ms.toFixed(1)} ms in your browser.</p>
    </footer>
  );
}
