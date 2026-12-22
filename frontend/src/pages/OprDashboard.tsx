// One Platts OPR dashboard: the OPR trader-dashboard page (served by the backend) full width, plus the Excel export.
// The page's own "Export to Excel" button posts {type: "opr-export"} to this window.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import { Dialog } from "../components/Dialog";

export default function OprDashboard() {
  const { date = "" } = useParams();
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if (e.origin === window.location.origin && e.data?.type === "opr-export") setExporting(true);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  return (
    <>
      <iframe
        key={date}
        title={`Platts OPR ${date}`}
        src={`/api/oprs/${date}/view`}
        className="block w-full border-0"
        style={{ height: "calc(100vh - 56px)" }}
      />
      {exporting && <OprExportDialog date={date} onClose={() => setExporting(false)} />}
    </>
  );
}

function OprExportDialog({ date, onClose }: { date: string; onClose: () => void }) {
  const { data: storage } = useQuery({ queryKey: ["storage"], queryFn: () => api.storage() });
  const [busy, setBusy] = useState<null | "download" | "onedrive">(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const onedrive = !!storage?.enabled;

  const run = async (target: "download" | "onedrive") => {
    setBusy(target);
    setResult(null);
    try {
      if (target === "download") {
        setResult({ ok: true, text: `Downloaded ${await api.downloadOprExcel(date)}` });
      } else {
        const r = await api.exportOprToOneDrive(date);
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
      <p className="mb-2">The workbook follows this dashboard, one sheet per tab:</p>
      <p className="mb-3 text-sm">
        <strong>Snapshot</strong> · <strong>Impact board</strong> · <strong>Analytics</strong> (with its charts) ·{" "}
        <strong>Market voices</strong> · <strong>OPR flow</strong> · one sheet per report section (News, International
        Crude, …) · <strong>Price tables</strong> (filterable) · <strong>Glossary</strong>
      </p>
      <p className="muted text-xs">
        Numbers stay numbers; day changes show ▲/▼ in green/red. Stories link to their full article.{" "}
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
