import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { keys, queryClient, useProviders } from "../api/hooks";

// Must match backend/app/services/files.py
const ACCEPT = [".csv", ".tsv", ".xlsx", ".pdf", ".txt", ".md", ".json", ".png", ".jpg", ".jpeg", ".gif", ".webp"];
const MAX_FILE = 25 * 1024 * 1024;
const MAX_TOTAL = 50 * 1024 * 1024;
const MAX_FILES = 10;

const EXAMPLES = [
  "Which regions and products drive revenue growth this quarter, and where are we behind target?",
  "Summarise late deliveries by carrier and month; what share is late and which carrier should we review?",
  "Compare budget vs actual spend by department and flag anything more than 10% over.",
];

const mb = (n: number) => `${(n / 1024 / 1024).toFixed(1)} MB`;

export default function NewDashboard() {
  const navigate = useNavigate();
  const status = useProviders();
  const connected = !!status.data?.connected;
  const aiName = status.data?.active_name ?? "AI";
  const [title, setTitle] = useState("");
  const [requirement, setRequirement] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [fileError, setFileError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const create = useMutation({
    mutationFn: () => api.createDashboard(title.trim(), requirement.trim(), files),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: keys.allLists });
      navigate(`/dashboards/${res.id}`);
    },
  });

  const addFiles = (list: FileList | File[]) => {
    const next = [...files];
    for (const f of Array.from(list)) {
      const ext = f.name.slice(f.name.lastIndexOf(".")).toLowerCase();
      if (!ACCEPT.includes(ext)) return setFileError(`${f.name}: unsupported type. Use ${ACCEPT.join(", ")}.`);
      if (f.size > MAX_FILE) return setFileError(`${f.name} is ${mb(f.size)}; the limit is 25 MB per file.`);
      if (f.size === 0) return setFileError(`${f.name} is empty.`);
      if (!next.some((x) => x.name === f.name && x.size === f.size)) next.push(f);
    }
    if (next.length > MAX_FILES) return setFileError(`At most ${MAX_FILES} files.`);
    if (next.reduce((s, f) => s + f.size, 0) > MAX_TOTAL) return setFileError("Attachments exceed 50 MB in total.");
    setFileError(null);
    setFiles(next);
  };

  const canSubmit = connected && title.trim() && requirement.trim() && !create.isPending;

  return (
    <form
      className="mx-auto max-w-2xl"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSubmit) create.mutate();
      }}
    >
      <h1 className="mb-6 text-2xl font-semibold">New dashboard</h1>

      {!status.isLoading && !connected && (
        <div className="mb-5 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
          {aiName} is not connected, so reports cannot be generated yet.{" "}
          <Link to="/settings" className="font-medium underline">
            Open Settings
          </Link>
        </div>
      )}
      {connected && (
        <p className="muted mb-5 text-sm">
          Generates with <strong>{aiName}</strong>
          {status.data?.model ? ` (${status.data.model})` : ""}.{" "}
          <Link to="/settings" className="underline">
            Change
          </Link>
        </p>
      )}

      <label className="mb-1 block text-sm font-medium" htmlFor="title">
        Title
      </label>
      <input id="title" className="input mb-5" value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={200} />

      <span className="mb-1 block text-sm font-medium">Attachments</span>
      <div
        className={`card mb-2 flex flex-col items-center justify-center gap-2 border-dashed p-6 text-sm ${dragOver ? "ring-2 ring-blue-500" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          addFiles(e.dataTransfer.files);
        }}
      >
        <span className="muted">Drop CSV, XLSX, PDF, TXT/MD, JSON or images here, or</span>
        <label className="btn">
          Choose files
          <input
            type="file"
            multiple
            accept={ACCEPT.join(",")}
            className="sr-only"
            onChange={(e) => {
              if (e.target.files) addFiles(e.target.files);
              e.target.value = "";
            }}
          />
        </label>
        <span className="muted text-xs">Up to 10 files, 25 MB each, 50 MB total.</span>
      </div>
      {fileError && <p className="mb-2 text-sm text-red-600">{fileError}</p>}
      {files.length > 0 && (
        <ul className="mb-5 space-y-1 text-sm">
          {files.map((f) => (
            <li key={f.name + f.size} className="flex items-center gap-2">
              <span className="truncate">{f.name}</span>
              <span className="muted text-xs">{mb(f.size)}</span>
              <button
                type="button"
                className="btn ml-auto px-2 py-0 text-xs"
                onClick={() => setFiles(files.filter((x) => x !== f))}
                aria-label={`Remove ${f.name}`}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <label className="mb-1 mt-3 block text-sm font-medium" htmlFor="req">
        Requirement
      </label>
      <textarea
        id="req"
        className="input mb-2 min-h-36"
        value={requirement}
        onChange={(e) => setRequirement(e.target.value)}
        placeholder={`What should the report answer? For example:\n• ${EXAMPLES.join("\n• ")}`}
        required
      />
      <p className="muted mb-6 text-xs">
        {aiName} only uses numbers from your files. Anything it has to assume (targets, rates) becomes an editable assumption.
      </p>

      {create.error && <p className="mb-3 text-sm text-red-600">{(create.error as Error).message}</p>}
      <div className="flex gap-2">
        <button type="submit" className="btn btn-primary" disabled={!canSubmit}>
          {create.isPending ? "Uploading…" : "Create dashboard"}
        </button>
        <Link to="/" className="btn">
          Cancel
        </Link>
      </div>
    </form>
  );
}
