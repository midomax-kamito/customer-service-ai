/**
 * Columns for the payment transaction list.
 *
 * Sortable keys match the API whitelist: `id`, `created_at`, `transfer_amount`,
 * `status`. Nothing here shows `raw_payload` — the list response does not carry
 * it at all, by design.
 */

import type { Column } from "../../components/data-table";
import { Badge } from "../../components/ui-primitives";
import { formatDateTime, formatVnd } from "../../lib/format";
import { paymentStatus } from "../../lib/status-labels";
import type { PaymentTransaction } from "../../lib/types";

export function transactionColumns(timeZone: string): Column<PaymentTransaction>[] {
  return [
    {
      key: "status",
      header: "Trạng thái",
      sortable: true,
      render: (row) => {
        const { label, tone } = paymentStatus(row.status);
        return <Badge tone={tone}>{label}</Badge>;
      },
    },
    {
      key: "transfer_amount",
      header: "Số tiền",
      sortable: true,
      align: "right",
      render: (row) => formatVnd(row.transfer_amount),
    },
    {
      key: "matched_order_code",
      header: "Đơn khớp",
      render: (row) =>
        row.matched_order_code ? (
          <span className="font-mono text-sm">{row.matched_order_code}</span>
        ) : (
          <span className="text-slate-400">—</span>
        ),
    },
    {
      key: "content",
      header: "Nội dung",
      render: (row) => (
        <span className="line-clamp-2 max-w-md text-slate-700" title={row.content}>
          {row.content || "—"}
        </span>
      ),
    },
    {
      key: "source",
      header: "Nguồn",
      render: (row) => (
        <Badge tone={row.source === "manual" ? "amber" : "slate"}>{row.source}</Badge>
      ),
    },
    {
      key: "created_at",
      header: "Nhận lúc",
      sortable: true,
      render: (row) => formatDateTime(row.created_at, timeZone),
    },
  ];
}
