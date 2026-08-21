/**
 * H9: record a transfer the bank webhook never delivered.
 *
 * Admin-only, and the server writes a real `payment_transaction` row with
 * `source='manual'` and the admin's email — so an order never becomes paid by
 * magic with nothing in the audit trail to explain it. That is why this dialog
 * asks for a reference code and a note rather than just flipping a status.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Banner, Button, TextField } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { formatVnd } from "../../lib/format";
import { queryScopes } from "../../lib/query-keys";

type Props = { open: boolean; onClose: () => void };

export function ManualRecordDialog({ open, onClose }: Props) {
  const queryClient = useQueryClient();
  const [orderCode, setOrderCode] = useState("");
  const [amount, setAmount] = useState("");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");

  const parsedAmount = Number.parseInt(amount.replace(/\D/g, ""), 10);
  const amountValid = Number.isFinite(parsedAmount) && parsedAmount > 0;

  const record = useMutation({
    mutationFn: () =>
      api.post("/api/admin/payments/manual-record", {
        order_code: orderCode.trim(),
        transfer_amount: parsedAmount,
        reference_code: reference.trim(),
        note: note.trim(),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryScopes.payments });
      void queryClient.invalidateQueries({ queryKey: queryScopes.orders });
      setOrderCode("");
      setAmount("");
      setReference("");
      setNote("");
      onClose();
    },
  });

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
      <div role="dialog" aria-label="Ghi nhận thanh toán tay" className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl">
        <h2 className="text-base font-semibold text-slate-900">Ghi nhận thanh toán tay</h2>
        <p className="mt-1 text-sm text-slate-600">
          Dùng khi tiền đã về tài khoản nhưng cổng thanh toán không báo. Hệ thống ghi một giao dịch
          có nguồn <code>manual</code> kèm email người ghi.
        </p>

        <div className="mt-4 space-y-3">
          <TextField
            label="Mã đơn"
            value={orderCode}
            onChange={setOrderCode}
            placeholder="DH-XXXXXXXX"
          />
          <TextField
            label="Số tiền đã nhận"
            value={amount}
            onChange={setAmount}
            placeholder="250000"
            hint={amountValid ? formatVnd(parsedAmount) : "Chỉ nhập số, đơn vị đồng"}
            error={amount !== "" && !amountValid ? "Số tiền phải lớn hơn 0" : undefined}
          />
          <TextField
            label="Mã tham chiếu"
            value={reference}
            onChange={setReference}
            placeholder="Mã giao dịch trên sao kê ngân hàng"
          />
          <TextField
            label="Ghi chú"
            value={note}
            onChange={setNote}
            placeholder="Vì sao phải ghi tay"
          />
        </div>

        {record.error && (
          <div className="mt-3">
            <Banner tone="error">{record.error.message}</Banner>
          </div>
        )}

        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={onClose}>Thôi</Button>
          <Button
            variant="primary"
            disabled={record.isPending || !amountValid || orderCode.trim() === ""}
            onClick={() => record.mutate()}
          >
            Ghi nhận
          </Button>
        </div>
      </div>
    </div>
  );
}
