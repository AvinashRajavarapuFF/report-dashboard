import { useEffect, useRef } from "react";
import { ApiError, api } from "../api/client";
import { keys, queryClient } from "../api/hooks";
import type { PreviewItem, ReportSpec } from "../api/types";
import { computeReport } from "../lib/compute";
import { formatValue, metricFmt } from "../lib/format";
import { isDirty, useEditor } from "../store/editor";

const DEBOUNCE_MS = 600;

/** First three KPI values, shown on the Home card. */
export function previewOf(spec: ReportSpec): PreviewItem[] {
  const report = computeReport(spec);
  const out: PreviewItem[] = [];
  for (const s of spec.sections)
    for (const w of s.widgets) {
      if (w.type !== "kpi" || !w.metric_id || out.length >= 3) continue;
      const m = spec.metrics.find((x) => x.id === w.metric_id);
      if (m) out.push({ label: w.title, value: formatValue(report.metrics[m.id], metricFmt(m)) });
    }
  return out;
}

let inFlight: Promise<void> | null = null;

async function save(keepalive = false): Promise<void> {
  if (inFlight) await inFlight;
  const s = useEditor.getState();
  if (!s.id || !s.spec || !isDirty(s) || s.saveState === "saving" || s.saveState === "conflict") return;
  const sentSeq = s.seq;
  const sentSpecSeq = s.specSeq;
  const sendSpec = s.specSeq !== s.savedSpecSeq;
  const sentTitle = s.pendingTitle;
  const sentBasis = s.pendingBasis;
  s.markSaving();
  const run = (async () => {
    try {
      const res = await api.patchDashboard(
        s.id!,
        {
          version: s.version,
          ...(sendSpec || sentBasis ? { preview: previewOf(s.spec!) } : {}),
          ...(sendSpec ? { spec: s.spec! } : {}),
          ...(sentTitle ? { title: s.title } : {}),
          ...(sentBasis && s.basis ? { narrative_basis: s.basis } : {}),
        },
        keepalive,
      );
      useEditor.getState().markSaved(res.version, sentSeq, sentSpecSeq, sentTitle, sentBasis);
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
    } catch (e) {
      const st = useEditor.getState();
      if (e instanceof ApiError && e.status === 409) {
        const cur = (e.body as { current_version?: number } | null)?.current_version;
        if (typeof cur === "number") st.markConflict(cur);
        else st.markError(e.message);
      } else if (e instanceof ApiError && e.status === 422) {
        st.markInvalid(e.validationErrors);
      } else {
        st.markError(e instanceof Error ? e.message : "Save failed");
      }
    }
  })();
  inFlight = run;
  try {
    await run;
  } finally {
    inFlight = null;
  }
}

/** Save now (before an action that needs the server to have the latest version). */
export async function flushSave(): Promise<boolean> {
  await save();
  const s = useEditor.getState();
  return !isDirty(s) && s.saveState === "saved";
}

/** Debounced autosave of the editor store; flushes on tab hide and on unmount. */
export function useAutosave(enabled: boolean): void {
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (!enabled) return;
    const schedule = () => {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => void save().then(reschedule), DEBOUNCE_MS);
    };
    // A save that finished while more edits arrived leaves the store dirty: go again.
    const reschedule = () => {
      const s = useEditor.getState();
      if (isDirty(s) && s.saveState === "dirty") schedule();
    };
    const unsub = useEditor.subscribe((s, prev) => {
      if (s.seq !== prev.seq && s.saveState === "dirty") schedule();
    });
    const flush = () => {
      if (document.visibilityState === "hidden") {
        window.clearTimeout(timer.current);
        void save(true);
      }
    };
    document.addEventListener("visibilitychange", flush);
    return () => {
      unsub();
      document.removeEventListener("visibilitychange", flush);
      window.clearTimeout(timer.current);
      void save(true); // route leave
    };
  }, [enabled]);
}

/** Retry after an error (e.g. offline) when the user asks. */
export const retrySave = () => {
  const s = useEditor.getState();
  if (s.saveState === "error" || s.saveState === "invalid") {
    useEditor.setState({ saveState: "dirty" });
    void save();
  }
};
