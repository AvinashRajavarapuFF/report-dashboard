import type {
  ClaudeStatus,
  ConsoleLogin,
  GeminiStatus,
  ProviderId,
  ProvidersStatus,
  DashboardDetail,
  DashboardList,
  NarrativeBasis,
  OprSummary,
  PreviewItem,
  ReportSpec,
  StorageStatus,
  ValidationErr,
  VersionInfo,
} from "./types";
import type { ExportModel } from "../lib/exportModel";

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(ApiError.messageOf(status, body));
  }
  static messageOf(status: number, body: unknown): string {
    if (body && typeof body === "object" && "detail" in body) {
      const d = (body as { detail: unknown }).detail;
      if (typeof d === "string") return d;
    }
    return `Request failed (${status})`;
  }
  get validationErrors(): ValidationErr[] {
    const b = this.body as { errors?: ValidationErr[] } | null;
    return b?.errors ?? [];
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init.body instanceof FormData ? init.headers : { "Content-Type": "application/json", ...init.headers },
  });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, body);
  return body as T;
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

// Detail responses carry an ETag; keep the last body per id and revalidate with If-None-Match.
const detailCache = new Map<string, { etag: string; body: DashboardDetail }>();

export const api = {
  listDashboards: (q = "", cursor?: string) => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (cursor) p.set("cursor", cursor);
    p.set("limit", "100");
    return request<DashboardList>(`/api/dashboards?${p}`);
  },

  async getDashboard(id: string): Promise<DashboardDetail> {
    const cached = detailCache.get(id);
    const res = await fetch(`/api/dashboards/${id}`, {
      headers: cached ? { "If-None-Match": cached.etag } : undefined,
    });
    if (res.status === 304 && cached) return cached.body;
    const text = await res.text();
    const body = text ? JSON.parse(text) : null;
    if (!res.ok) throw new ApiError(res.status, body);
    const etag = res.headers.get("ETag");
    if (etag) detailCache.set(id, { etag, body });
    return body as DashboardDetail;
  },

  createDashboard: (title: string, requirement: string, files: File[]) => {
    const fd = new FormData();
    fd.set("title", title);
    fd.set("requirement", requirement);
    for (const f of files) fd.append("files", f, f.name);
    return request<{ id: string; status: string }>("/api/dashboards", { method: "POST", body: fd });
  },

  patchDashboard: (
    id: string,
    body: {
      version: number;
      title?: string;
      spec?: ReportSpec;
      narrative_basis?: NarrativeBasis;
      preview?: PreviewItem[];
    },
    keepalive = false,
  ) => {
    const payload = JSON.stringify(body);
    // keepalive requests are capped at 64 KB by browsers: only use it for small payloads
    return request<{ version: number; updated_at: string }>(`/api/dashboards/${id}`, {
      method: "PATCH",
      body: payload,
      keepalive: keepalive && payload.length < 60_000,
    });
  },

  deleteDashboard: (id: string) => {
    detailCache.delete(id);
    return request<void>(`/api/dashboards/${id}`, { method: "DELETE" });
  },
  regenerate: (id: string, extra_instruction?: string) =>
    request<{ id: string }>(`/api/dashboards/${id}/regenerate`, { method: "POST", ...json({ extra_instruction }) }),
  refreshNarrative: (id: string, version: number, values: Record<string, string>, basis: NarrativeBasis) =>
    request<{ version: number; spec: ReportSpec; narrative_basis: NarrativeBasis }>(
      `/api/dashboards/${id}/narrative`,
      { method: "POST", ...json({ version, values, basis }) },
    ),
  duplicate: (id: string) => request<{ id: string }>(`/api/dashboards/${id}/duplicate`, { method: "POST" }),
  versions: (id: string) => request<VersionInfo[]>(`/api/dashboards/${id}/versions`),
  restore: (id: string, v: number, version: number) =>
    request<{ version: number }>(`/api/dashboards/${id}/versions/${v}/restore`, { method: "POST", ...json({ version }) }),

  claudeStatus: (refresh = false) => request<ClaudeStatus>(`/api/claude/status${refresh ? "?refresh=true" : ""}`),
  connectClaude: (api_key: string) =>
    request<ClaudeStatus>("/api/claude/connect", { method: "POST", ...json({ api_key }) }),
  disconnectClaude: () => request<void>("/api/claude/connect", { method: "DELETE" }),
  providers: (refresh = false) => request<ProvidersStatus>(`/api/providers${refresh ? "?refresh=true" : ""}`),
  setActiveProvider: (provider: ProviderId) =>
    request<ProvidersStatus>("/api/providers/active", { method: "PUT", ...json({ provider }) }),
  connectGemini: (api_key: string) =>
    request<GeminiStatus>("/api/gemini/connect", { method: "POST", ...json({ api_key }) }),
  disconnectGemini: () => request<void>("/api/gemini/connect", { method: "DELETE" }),
  setGeminiModel: (model: string) => request<GeminiStatus>("/api/gemini/model", { method: "PUT", ...json({ model }) }),
  consoleLogin: () => request<ConsoleLogin>("/api/claude/login"),
  startConsoleLogin: () => request<ConsoleLogin>("/api/claude/login", { method: "POST" }),
  cancelConsoleLogin: () => request<ConsoleLogin>("/api/claude/login", { method: "DELETE" }),
  storage: () => request<StorageStatus>("/api/storage"),

  /** Save the Excel export to OneDrive/ReportDashboard/exports. */
  exportToOneDrive: (id: string, model: ExportModel) =>
    request<{ saved_to: string; filename: string; size_bytes: number }>(`/api/dashboards/${id}/export`, {
      method: "POST",
      ...json({ ...model, target: "onedrive" }),
    }),

  /** Build the Excel export and hand it to the browser as a download. */
  downloadExcel: (id: string, model: ExportModel) =>
    downloadPost(`/api/dashboards/${id}/export`, { ...model, target: "download" }),

  oprs: () => request<OprSummary[]>("/api/oprs"),
  downloadOprExcel: (date: string) => downloadPost(`/api/oprs/${date}/export`, { target: "download" }),
  exportOprToOneDrive: (date: string) =>
    request<{ saved_to: string; filename: string; size_bytes: number }>(`/api/oprs/${date}/export`, {
      method: "POST",
      ...json({ target: "onedrive" }),
    }),
};

/** POST, then save the response as a file named by its Content-Disposition. Returns the file name. */
async function downloadPost(path: string, body: unknown): Promise<string> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new ApiError(res.status, text ? JSON.parse(text) : null);
  }
  const cd = res.headers.get("Content-Disposition") ?? "";
  const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  const name = star ? decodeURIComponent(star[1]) : "dashboard.xlsx";
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return name;
}
