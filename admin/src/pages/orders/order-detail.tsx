/**
 * One order, its line items, and the retry button.
 *
 * The retry button is shown ONLY for `failed` and `pending`. `pushed` means the
 * order already exists in Haravan and pushing again creates a second one for the
 * shop to discover later; `skipped` is a decision (sandbox order, or
 * `push_to_haravan` turned off), not a failure to retry. The server enforces the
 * same rule — this is the explanation, not the guard.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DetailDrawer } from "../../components/detail-drawer";
import { Badge, Banner, Button } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { formatDateTime, formatNumber, formatVnd } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import { orderStatus, pushStatus } from "../../lib/status-labels";
import type { OrderDetail as Detail } from "../../lib/types";

const RETRYABLE = ["failed", "pending"];

type Props = {
  orderCode: string | null;
  timeZone: string;
  confirmRetry: boolean;
  onConfirmRetry: (open: boolean) => void;
  onClose: () => void;
};

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="text-sm text-slate-800">{children}</dd>
    </div>
  );
}

export function OrderDetail({
  orderCode,
  timeZone,
  confirmRetry,
  onConfirmRetry,
  onClose,
}: Props) {
  const queryClient = useQueryClient();

  const detail = useQuery({
    queryKey: queryKeys.order(orderCode),
    queryFn: () => api.get<Detail>(`/api/admin/orders/${orderCode}`),
    enabled: orderCode !== null,
  });

  const retry = useMutation({
    mutationFn: () => api.post(`/api/admin/orders/${orderCode}/push`),
    onSuccess: () => {
      onConfirmRetry(false);
      void queryClient.invalidateQueries({ queryKey: queryScopes.orders });
    },
  });

  const order = detail.data;
  const status = order ? orderStatus(order.status) : null;
  const push = order ? pushStatus(order.haravan_push_status) : null;
  const canRetry = order ? RETRYABLE.includes(order.haravan_push_status) : false;

  return (
    <DetailDrawer
      open={orderCode !== null}
      title={orderCode ?? ""}
      subtitle={
        order && (
          <span className="flex flex-wrap items-center gap-2">
            {status && <Badge tone={status.tone}>{status.label}</Badge>}
            {push && <Badge tone={push.tone}>Haravan: {push.label}</Badge>}
            {order.is_overdue && <Badge tone="rose">quá hạn thanh toán</Badge>}
            {order.is_test && <Badge tone="sky">đơn thử</Badge>}
          </span>
        )
      }
      actions={
        canRetry ? (
          <Button variant="primary" onClick={() => onConfirmRetry(true)}>
            Đẩy lại Haravan
          </Button>
        ) : null
      }
      onClose={onClose}
    >
      {detail.isLoading && <p className="text-sm text-slate-500">Đang tải đơn hàng…</p>}
      {detail.error && <Banner tone="error">{detail.error.message}</Banner>}
      {retry.error && <Banner tone="error">{retry.error.message}</Banner>}
      {retry.isSuccess && (
        <div className="mb-3">
          <Banner tone="info">Đã xếp hàng đẩy lại. Trạng thái cập nhật khi worker chạy xong.</Banner>
        </div>
      )}

      {order && (
        <div className="space-y-4">
          {order.haravan_last_error && (
            <Banner tone="error">Lỗi đẩy gần nhất: {order.haravan_last_error}</Banner>
          )}

          <dl className="grid grid-cols-2 gap-3">
            <Field label="Khách">{order.customer_name || "—"}</Field>
            <Field label="Điện thoại">{order.customer_phone || "—"}</Field>
            <Field label="Địa chỉ">{order.address || "—"}</Field>
            <Field label="Ghi chú">{order.note || "—"}</Field>
            <Field label="Tạo lúc">{formatDateTime(order.created_at, timeZone)}</Field>
            <Field label="Thanh toán lúc">{formatDateTime(order.paid_at, timeZone)}</Field>
            <Field label="Mã đơn Haravan">{order.haravan_order_id || "—"}</Field>
            <Field label="Số lần đẩy">{formatNumber(order.haravan_push_attempts)}</Field>
          </dl>

          <div className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-slate-600">
                <tr>
                  <th className="px-3 py-2 font-medium">Sản phẩm</th>
                  <th className="px-3 py-2 font-medium">SKU</th>
                  <th className="px-3 py-2 text-right font-medium">SL</th>
                  <th className="px-3 py-2 text-right font-medium">Đơn giá</th>
                  <th className="px-3 py-2 text-right font-medium">Thành tiền</th>
                </tr>
              </thead>
              <tbody>
                {order.items.map((item, index) => (
                  <tr key={`${item.sku ?? item.title}-${index}`} className="border-t border-slate-100">
                    <td className="px-3 py-2">{item.title}</td>
                    <td className="px-3 py-2 font-mono text-xs">{item.sku || "—"}</td>
                    <td className="px-3 py-2 text-right">{item.quantity}</td>
                    {/* The price frozen at purchase time, not today's catalogue price. */}
                    <td className="px-3 py-2 text-right">{formatVnd(item.unit_price)}</td>
                    <td className="px-3 py-2 text-right">{formatVnd(item.line_total)}</td>
                  </tr>
                ))}
                <tr className="border-t border-slate-200 font-medium">
                  <td className="px-3 py-2" colSpan={4}>
                    Tổng cộng
                  </td>
                  <td className="px-3 py-2 text-right">{formatVnd(order.total_amount)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={confirmRetry}
        title={`Đẩy lại đơn ${orderCode} sang Haravan?`}
        busy={retry.isPending}
        confirmLabel="Đẩy lại"
        detail="Chỉ đẩy lại đơn đang ở trạng thái lỗi hoặc chờ. Đơn đã đẩy thành công mà đẩy lần nữa sẽ tạo đơn trùng bên Haravan."
        onCancel={() => onConfirmRetry(false)}
        onConfirm={() => retry.mutate()}
      />
    </DetailDrawer>
  );
}
