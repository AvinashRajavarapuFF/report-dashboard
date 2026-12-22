// Mirror of backend/app/models.py. Kept in sync by compute.test.ts, which loads shared/sample-spec.json.

export type Cell = number | string | boolean | null;

export interface Column {
  id: string;
  label: string;
  type: "number" | "string" | "date" | "boolean";
  unit: string | null;
  formula: string | null;
  editable: boolean;
}

export interface Dataset {
  id: string;
  label: string;
  source: string;
  columns: Column[];
  rows: Cell[][];
}

export interface Parameter {
  id: string;
  label: string;
  value: number;
  kind: "assumption" | "target" | "threshold";
  unit: string | null;
  control: "number" | "percent" | "slider";
  min: number | null;
  max: number | null;
  step: number | null;
  rationale: string;
}

export type MetricFormat = "number" | "integer" | "currency" | "percent";

export interface Metric {
  id: string;
  label: string;
  formula: string;
  format: MetricFormat;
  unit: string | null;
  decimals: number;
  description: string;
}

export type ChartType = "line" | "bar" | "stacked_bar" | "area" | "pie" | "scatter";
export type Aggregate = "none" | "sum" | "avg" | "min" | "max" | "count";

export interface Widget {
  id: string;
  type: "kpi" | "chart" | "table" | "text";
  title: string;
  span: number;
  metric_id: string | null;
  compare_metric_id: string | null;
  good_direction: "up" | "down" | null;
  chart_type: ChartType | null;
  dataset_id: string | null;
  x: string | null;
  y: string[] | null;
  group_by: string | null;
  aggregate: Aggregate | null;
  filter: string | null;
  columns: string[] | null;
  sort_by: string | null;
  sort_dir: "asc" | "desc" | null;
  limit: number | null;
  markdown: string | null;
}

export interface Section {
  id: string;
  title: string;
  description: string | null;
  widgets: Widget[];
}

export interface SourceNote {
  attachment: string;
  used_for: string;
}

export interface ReportSpec {
  schema_version: "1";
  title: string;
  summary: string;
  datasets: Dataset[];
  parameters: Parameter[];
  metrics: Metric[];
  sections: Section[];
  sources: SourceNote[];
  warnings: string[];
}

// ---- API DTOs

export type Status = "generating" | "ready" | "failed";

export interface PreviewItem {
  label: string;
  value: string;
}

export interface DashboardSummary {
  id: string;
  title: string;
  status: Status;
  summary: string | null;
  preview: PreviewItem[] | null;
  updated_at: string;
}

export interface DashboardList {
  items: DashboardSummary[];
  next_cursor: string | null;
}

export interface Attachment {
  id: string;
  filename: string;
  mime: string;
  size_bytes: number;
}

export type NarrativeBasis = Record<string, number | null>;

export interface DashboardDetail {
  id: string;
  title: string;
  requirement: string;
  status: Status;
  spec: ReportSpec | null;
  version: number;
  narrative_basis: NarrativeBasis | null;
  attachments: Attachment[];
  error: string | null;
  updated_at: string;
}

export interface VersionInfo {
  version: number;
  reason: "generated" | "edit" | "narrative" | "restore";
  created_at: string;
}

export interface ValidationErr {
  path: string;
  message: string;
}

export interface ClaudeStatus {
  connected: boolean;
  source: "server" | "api_key" | null;
  key_hint: string | null;
  checked_at?: string;
  error?: string;
}

export interface GeminiStatus {
  connected: boolean;
  key_hint: string | null;
  model: string | null;
  models: { id: string; label: string }[];
  checked_at?: string;
  error?: string;
}

export type ProviderId = "claude" | "gemini";

export interface ProvidersStatus {
  active: ProviderId;
  active_name: string;
  connected: boolean; // the active provider
  model: string | null;
  claude: ClaudeStatus;
  gemini: GeminiStatus;
}

/** Console sign-in run by the server (`ant auth login`). */
export interface ConsoleLogin {
  state: "idle" | "starting" | "waiting" | "done" | "failed" | "cancelled";
  url: string | null;
  error: string | null;
  available: boolean;
}

/** One Platts Oilgram Price Report dashboard (GET /api/oprs). */
export interface OprSummary {
  date: string; // issue date, YYYY-MM-DD
  date_label: string;
  volume: number;
  issue: number;
  index_lead: string[];
  updated_at: string;
}

/** Where dashboards are stored (GET /api/storage). */
export interface StorageStatus {
  enabled: boolean; // copied to OneDrive
  folder: string | null;
  startup: "restored" | "imported" | "local" | "new" | null;
  last_synced_at: string | null;
  error: string | null;
  local_db: string;
  uploads: string;
}
