/**
 * Columns for the order list.
 *
 * `is_overdue` is rendered, never computed. The server derives it from
 * `orders.pending_payment_alert_hours` (H9) so the list and the detail view can
 * never disagree about which orders have been waiting too long.
 */

import type { Column } from "../../components/data-table";
import { Badge } from "../../components/ui-primitives";
import { formatDateTime, formatVnd } from "../../lib/format";
import { orderStatus, pushStatus } from "../../lib/status-labels";
import type { OrderSummary } from "../../lib/types";

export function orderColumns(timeZone: string): Column<OrderSummary>[] {
  return [
    {
      key: "order_code",
      header: "Mã đơn",
      render: (row) => (
        <div className="flex flex-col gap-1">
          <span className="font-mono text-sm font-medium text-slate-800">{row.order_code}</span>
          {row.is_test && <span><Badge tone="sky">đơn thử</Badge></span>}
        </div>
      ),
    },
    {
      key: "customer",
      header: "Khách",
      render: (row) => (
        <div className="min-w-0">
          <div className="truncate">{row.customer_name || "—"}</div>
          <div className="text-xs text-slate-500">{row.customer_phone || "—"}</div>
        </div>
      ),
    },
    {
      key: "status",
      header: "Trạng thái",
      sortable: true,
      render: (row) => {
        const { label, tone } = orderStatus(row.status);
        return (
          <div className="flex flex-wrap items-center gap-1">
            <Badge tone={tone}>{label}</Badge>
            {row.is_overdue && <Badge tone="rose">quá hạn</Badge>}
          </div>
        );
      },
    },
    {
      key: "haravan_push_status",
      header: "Đẩy Haravan",
      render: (row) => {
        const { label, tone } = pushStatus(row.haravan_push_status);
        return (
          <span title={`${row.haravan_push_attempts} lần thử`}>
            <Badge tone={tone}>{label}</Badge>
          </span>
        );
      },
    },
    {
      key: "total_amount",
      header: "Tổng tiền",
      sortable: true,
      align: "right",
      render: (row) => formatVnd(row.total_amount),
    },
    {
      key: "created_at",
      header: "Tạo lúc",
      sortable: true,
      render: (row) => formatDateTime(row.created_at, timeZone),
    },
    {
      key: "paid_at",
      header: "Thanh toán",
      sortable: true,
      render: (row) => formatDateTime(row.paid_at, timeZone),
    },
  ];
}
