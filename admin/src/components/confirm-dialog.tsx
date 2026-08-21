/**
 * A blocking confirmation for actions that cost money or change what customers
 * see: publishing a config, re-embedding the knowledge base, deleting a document.
 *
 * `detail` is where the caller puts the consequence in numbers — "khoảng 4.200
 * token, ~1.900đ" — because a dialog that only says "bạn có chắc không?" trains
 * people to click through it.
 */

import type { ReactNode } from "react";

import { Button } from "./ui-primitives";

type Props = {
  open: boolean;
  title: string;
  detail?: ReactNode;
  confirmLabel?: string;
  destructive?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
};

export function ConfirmDialog({
  open,
  title,
  detail,
  confirmLabel = "Xác nhận",
  destructive = false,
  busy = false,
  onConfirm,
  onCancel,
}: Props) {
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl">
        <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
        {detail && <div className="mt-3 text-sm text-slate-600">{detail}</div>}

        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={onCancel} disabled={busy}>
            Huỷ
          </Button>
          <Button
            variant={destructive ? "danger" : "primary"}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? "Đang xử lý…" : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
