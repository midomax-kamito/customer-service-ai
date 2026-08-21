/**
 * Presentation only. Not one business value lives in this file.
 *
 * Money in particular: the SPA never multiplies by an exchange rate, because it
 * has none. `pricing.usd_to_vnd` stays server side and every cost arrives
 * already converted (H12 snapshots the rate that was actually charged). This
 * module turns a number into Vietnamese digit grouping and stops there.
 *
 * Times arrive as UTC ISO strings and are rendered in the workspace's display
 * timezone, which the API states on every dashboard response (M23 — one global
 * zone, not the viewer's browser).
 */

const VND = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 0 });
const NUMBER = new Intl.NumberFormat("vi-VN");

/** Cost fields arrive as JSON strings so Decimal precision survives transit. */
export function toNumber(value: string | number | null | undefined): number {
  if (value === null || value === undefined) return 0;
  const parsed = typeof value === "number" ? value : Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

export function formatVnd(value: string | number | null | undefined): string {
  return `${VND.format(Math.round(toNumber(value)))}đ`;
}

export function formatNumber(value: number | null | undefined): string {
  return NUMBER.format(value ?? 0);
}

export function formatPercent(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

export function formatDateTime(iso: string | null | undefined, timeZone: string): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "—";
  return new Intl.DateTimeFormat("vi-VN", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone,
  }).format(parsed);
}

/** `2026-08-21` for an input[type=date], N days back from today. */
export function isoDaysAgo(days: number): string {
  const moment = new Date();
  moment.setDate(moment.getDate() - days);
  return moment.toISOString().slice(0, 10);
}

export function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}
