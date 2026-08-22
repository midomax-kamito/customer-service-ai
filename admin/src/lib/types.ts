/** Shapes the API returns. Mirrors the Pydantic models, nothing more. */

export type Role = "editor" | "admin";

export type CurrentUser = {
  id: number;
  email: string;
  full_name: string | null;
  role: Role;
  is_active: boolean;
  last_login_at: string | null;
  /** Workspace display timezone (M23). Every screen formats times with this,
   * never with the viewer's browser zone. */
  timezone: string;
};

export type Page<T> = { items: T[]; total: number; page: number; size: number };

export type ConfigVersionSummary = {
  id: number;
  version_no: number;
  status: "draft" | "published" | "archived";
  name: string | null;
  note: string | null;
  published_at: string | null;
  created_at: string;
  updated_at: string;
};

export type ConfigVersionDetail = ConfigVersionSummary & {
  payload: Record<string, unknown>;
};

export type DiffEntry = { path: string; old: unknown; new: unknown };

export type DiffResponse = {
  from_version_id: number;
  to_version_id: number;
  changes: DiffEntry[];
  /** Paths whose change requires admin approval to publish (C4). */
  protected_paths: string[];
};

export type UsageBucket = {
  label: string;
  tokens_in: number;
  tokens_out: number;
  /** Decimal over the wire: a JSON string, parsed with `toNumber`. */
  cost_vnd: string;
  calls: number;
};

export type UsageResponse = {
  group_by: string;
  from_date: string;
  to_date: string;
  timezone: string;
  items: UsageBucket[];
  total_tokens_in: number;
  total_tokens_out: number;
  total_cost_vnd: string;
};

export type DashboardSummary = {
  from_date: string;
  to_date: string;
  timezone: string;
  conversations: number;
  handoffs: number;
  handoff_rate: number;
  orders: number;
  paid_orders: number;
  revenue_vnd: number;
  cost_vnd: string;
};

export type KbDocumentSummary = {
  id: number;
  title: string;
  source_type: "text" | "file";
  file_name: string | null;
  is_active: boolean;
  chars: number;
  chunk_count: number;
  updated_at: string;
};

export type KbDocumentDetail = Omit<KbDocumentSummary, "chars"> & {
  raw_text: string;
  created_at: string;
};

export type ReindexEstimate = {
  documents: number;
  chunks: number;
  tokens: number;
  cost_vnd: string;
  model: string;
};

export type PreviewConversation = {
  conversation_id: string;
  channel_id: number;
  config_version_id: number | null;
};

// Operational screens (conversations, orders, payments, catalog, channels,
// users) live in their own module for file size; re-exported so callers keep
// importing everything from `lib/types`.
export type * from "./types-operations";
// Same reason, for the Phase 06 training screens.
export type * from "./types-training";
