/**
 * Vietnamese labels and badge tones for the enum values the API returns.
 *
 * Presentation only. Not one of these strings decides anything — the server owns
 * every status transition — and an unknown value falls through to itself rather
 * than to "Không rõ", so a status added server-side shows up as its raw code
 * instead of silently reading as a broken row.
 */

export type Tone = "slate" | "green" | "amber" | "rose" | "sky";

type Entry = { label: string; tone: Tone };

const CONVERSATION_STATUS: Record<string, Entry> = {
  active: { label: "Đang chat", tone: "sky" },
  handoff_pending: { label: "Chờ người tiếp", tone: "amber" },
  handoff_human: { label: "Người đang tiếp", tone: "amber" },
  closed: { label: "Đã đóng", tone: "slate" },
};

const ORDER_STATUS: Record<string, Entry> = {
  pending_payment: { label: "Chờ thanh toán", tone: "amber" },
  paid: { label: "Đã thanh toán", tone: "green" },
  cancelled: { label: "Đã huỷ", tone: "slate" },
  expired: { label: "Hết hạn", tone: "slate" },
};

const PUSH_STATUS: Record<string, Entry> = {
  pending: { label: "Chờ đẩy", tone: "amber" },
  pushed: { label: "Đã đẩy", tone: "green" },
  failed: { label: "Đẩy lỗi", tone: "rose" },
  skipped: { label: "Bỏ qua", tone: "slate" },
};

// Mirrors the CHECK constraint on `payment_transaction.status`.
const PAYMENT_STATUS: Record<string, Entry> = {
  matched: { label: "Khớp đơn", tone: "green" },
  partial: { label: "Thiếu tiền", tone: "amber" },
  unmatched: { label: "Chưa khớp", tone: "rose" },
  ignored: { label: "Bỏ qua", tone: "slate" },
};

const SYNC_STATUS: Record<string, Entry> = {
  running: { label: "Đang chạy", tone: "sky" },
  success: { label: "Thành công", tone: "green" },
  failed: { label: "Thất bại", tone: "rose" },
  skipped: { label: "Bỏ qua", tone: "slate" },
  aborted: { label: "Bị dừng", tone: "rose" },
};

const CHANNEL_TYPE: Record<string, string> = {
  web: "Web widget",
  messenger: "Messenger",
  instagram: "Instagram",
  zalo: "Zalo",
  tiktok: "TikTok",
  preview: "Xem trước",
  scenario: "Kịch bản",
};

function lookup(table: Record<string, Entry>, value: string): Entry {
  return table[value] ?? { label: value, tone: "slate" };
}

export const conversationStatus = (value: string) => lookup(CONVERSATION_STATUS, value);
export const orderStatus = (value: string) => lookup(ORDER_STATUS, value);
export const pushStatus = (value: string) => lookup(PUSH_STATUS, value);
export const paymentStatus = (value: string) => lookup(PAYMENT_STATUS, value);
export const syncStatus = (value: string) => lookup(SYNC_STATUS, value);
export const channelTypeLabel = (value: string) => CHANNEL_TYPE[value] ?? value;

/** Options for a `<select>`, built from the same tables so nothing drifts. */
export const CONVERSATION_STATUS_OPTIONS = Object.entries(CONVERSATION_STATUS).map(
  ([value, entry]) => ({ value, label: entry.label }),
);
export const ORDER_STATUS_OPTIONS = Object.entries(ORDER_STATUS).map(([value, entry]) => ({
  value,
  label: entry.label,
}));
export const PUSH_STATUS_OPTIONS = Object.entries(PUSH_STATUS).map(([value, entry]) => ({
  value,
  label: entry.label,
}));
export const PAYMENT_STATUS_OPTIONS = Object.entries(PAYMENT_STATUS).map(([value, entry]) => ({
  value,
  label: entry.label,
}));
export const CHANNEL_TYPE_OPTIONS = Object.entries(CHANNEL_TYPE).map(([value, label]) => ({
  value,
  label,
}));
