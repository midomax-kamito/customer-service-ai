/**
 * Shapes for the operational screens: conversations, orders, payments, catalog,
 * channels and users. Mirrors the Pydantic models, nothing more.
 *
 * Split out of `types.ts` only for file size; `types.ts` re-exports everything
 * here, so every screen keeps importing from one place.
 */

import type { Role } from "./types";

/* ---------- Conversations ---------- */

export type ConversationSummary = {
  id: string;
  channel_type: string;
  channel_name: string | null;
  status: string;
  customer_name: string | null;
  customer_phone: string | null;
  handoff_reason: string | null;
  bot_reply_count: number;
  message_count: number;
  is_sandbox: boolean;
  last_message_at: string | null;
  created_at: string;
};

export type MessageOut = {
  id: number;
  role: string;
  content: string | null;
  tool_calls: unknown[] | Record<string, unknown> | null;
  model: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  latency_ms: number | null;
  /** -1, 1 or null. Never 0 — "not rated" is the absence of a value. */
  rating: number | null;
  rating_note: string | null;
  rated_at: string | null;
  /** What a reviewer says the bot should have said (Phase 06). */
  corrected_content: string | null;
  created_at: string;
};

export type ConversationDetail = ConversationSummary & {
  config_version_id: number | null;
  handoff_at: string | null;
  summary_text: string | null;
  messages: MessageOut[];
};

/* ---------- Orders and reconciliation ---------- */

export type OrderSummary = {
  id: number;
  order_code: string;
  status: string;
  total_amount: number;
  customer_name: string | null;
  customer_phone: string | null;
  haravan_push_status: string;
  haravan_push_attempts: number;
  haravan_order_id: string | null;
  is_test: boolean;
  paid_at: string | null;
  created_at: string;
  /** Computed server-side from `orders.pending_payment_alert_hours` (H9). */
  is_overdue: boolean;
};

export type OrderItem = {
  variant_id: number | null;
  sku: string | null;
  title: string;
  quantity: number;
  unit_price: number;
  line_total: number;
};

export type OrderDetail = OrderSummary & {
  address: string | null;
  note: string | null;
  haravan_last_error: string | null;
  conversation_id: string | null;
  items: OrderItem[];
};

export type PaymentTransaction = {
  id: number;
  sepay_transaction_id: number;
  gateway: string;
  transaction_date: string;
  transfer_amount: number;
  content: string;
  reference_code: string;
  status: string;
  source: string;
  matched_order_code: string | null;
  created_at: string;
  /** Holds the payer's own account number: admin-only, never in a list. */
  raw_payload: Record<string, unknown> | null;
};

/* ---------- Catalog ---------- */

export type ProductSummary = {
  id: number;
  haravan_id: number;
  title: string;
  vendor: string;
  product_type: string;
  tags: string;
  handle: string;
  image_url: string | null;
  is_active: boolean;
  synced_at: string | null;
  variant_count: number;
  has_embedding: boolean;
};

export type ProductVariant = {
  id: number;
  haravan_variant_id: number;
  sku: string;
  title: string;
  price: number;
  inventory_quantity: number;
  committed_quantity: number;
  /** Derived, not stored: what a customer can still buy (C1). */
  available_quantity: number;
  option1: string | null;
  option2: string | null;
  option3: string | null;
  is_active: boolean;
};

export type ProductDetail = ProductSummary & { variants: ProductVariant[] | null };

export type SyncLog = {
  id: number;
  mode: string;
  status: string;
  triggered_by: string;
  started_at: string;
  finished_at: string | null;
  product_count: number;
  variant_count: number;
  deactivated_count: number;
  error_count: number;
  api_call_count: number;
  error_message: string | null;
};

export type TaskAccepted = { task_id: string; message: string };

/* ---------- Channels ---------- */

export type ChannelOut = {
  id: number;
  type: string;
  name: string;
  external_id: string | null;
  is_enabled: boolean;
  settings_json: Record<string, unknown> | null;
  daily_token_budget_override: number | null;
  key_version: number;
  created_at: string;
  updated_at: string;
  has_credentials: boolean;
  /** Masked tail only — the API never returns a secret. */
  credentials_hint: string;
  /** Phase 05 operational state; null until the channel is wired to Meta. */
  webhook_subscribed_at: string | null;
  token_expires_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
  /** Server-evaluated against `channels.token_expiry_warning_days`. */
  token_expiring_soon: boolean;
};

export type ConnectionCheck = {
  ok: boolean;
  page_id: string;
  page_name: string;
  error: string;
};

export type SubscribeResult = {
  ok: boolean;
  fields: string[];
  error: string;
};

export type SecondaryReceiver = {
  id: string;
  name: string;
};

/* ---------- Users ---------- */

export type UserSummary = {
  id: number;
  email: string;
  full_name: string | null;
  role: Role;
  is_active: boolean;
  last_login_at: string | null;
};
