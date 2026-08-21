/**
 * Bank callbacks, and the screen where money that did not land is chased.
 *
 * `raw_payload` is admin-only and NEVER part of a list response — it holds the
 * payer's own account number, which is a third party's data. The drawer shows it
 * only when the server chose to send it; an editor sees `null` and no panel,
 * with no client-side check pretending to be the control.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DataTable } from "../../components/data-table";
import { DetailDrawer } from "../../components/detail-drawer";
import { FilterSelect, SearchBox } from "../../components/filter-controls";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime, formatVnd } from "../../lib/format";
import { queryKeys } from "../../lib/query-keys";
import { PAYMENT_STATUS_OPTIONS, paymentStatus } from "../../lib/status-labels";
import type { Page, PaymentTransaction } from "../../lib/types";
import { useListState } from "../../lib/use-list-state";
import { useIsAdmin, useTimezone } from "../../lib/use-session";
import { ManualRecordDialog } from "./manual-record-dialog";
import { transactionColumns } from "./transaction-columns";

export function PaymentsPage() {
  const timeZone = useTimezone();
  const isAdmin = useIsAdmin();
  const list = useListState("-created_at");
  const [statusFilter, setStatusFilter] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const [manualOpen, setManualOpen] = useState(false);

  const params = {
    page: list.page,
    size: list.size,
    sort: list.sort,
    q: list.search,
    status_filter: statusFilter,
  };

  const transactions = useQuery({
    queryKey: queryKeys.transactions(params),
    queryFn: () =>
      api.get<Page<PaymentTransaction>>(`/api/admin/payments/transactions${query(params)}`),
  });

  const detail = useQuery({
    queryKey: queryKeys.transaction(openId),
    queryFn: () => api.get<PaymentTransaction>(`/api/admin/payments/transactions/${openId}`),
    enabled: openId !== null,
  });

  const current = detail.data;
  const status = current ? paymentStatus(current.status) : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Đối soát thanh toán</h1>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <SearchBox
            value={list.search}
            onChange={list.setSearch}
            placeholder="Nội dung chuyển khoản hoặc mã tham chiếu…"
          />
          {isAdmin && (
            <Button variant="primary" onClick={() => setManualOpen(true)}>
              Ghi nhận thanh toán tay
            </Button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <FilterSelect
          label="Trạng thái"
          value={statusFilter}
          options={PAYMENT_STATUS_OPTIONS}
          onChange={(value) => {
            setStatusFilter(value);
            list.setPage(1);
          }}
        />
        <span className="text-xs text-slate-500">
          Lọc <strong>Chưa khớp</strong> và <strong>Thiếu tiền</strong> để tìm tiền chưa vào đơn.
        </span>
      </div>

      {transactions.error && <Banner tone="error">{transactions.error.message}</Banner>}

      <Card>
        <DataTable
          columns={transactionColumns(timeZone)}
          rows={transactions.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={list.sort}
          onSortChange={list.setSort}
          loading={transactions.isLoading}
          onRowClick={(row) => setOpenId(row.id)}
          emptyText="Chưa có giao dịch nào khớp bộ lọc"
        />
        <PaginationBar
          page={list.page}
          size={list.size}
          total={transactions.data?.total ?? 0}
          onPageChange={list.setPage}
          onSizeChange={list.setSize}
        />
      </Card>

      <DetailDrawer
        open={openId !== null}
        title={current ? `Giao dịch #${current.sepay_transaction_id}` : "Giao dịch"}
        subtitle={
          current && (
            <span className="flex flex-wrap items-center gap-2">
              {status && <Badge tone={status.tone}>{status.label}</Badge>}
              <span>{formatVnd(current.transfer_amount)}</span>
              <span>{current.gateway}</span>
            </span>
          )
        }
        onClose={() => setOpenId(null)}
      >
        {detail.isLoading && <p className="text-sm text-slate-500">Đang tải giao dịch…</p>}
        {detail.error && <Banner tone="error">{detail.error.message}</Banner>}

        {current && (
          <div className="space-y-4 text-sm">
            <dl className="grid grid-cols-2 gap-3">
              <div>
                <dt className="text-xs text-slate-500">Đơn đã khớp</dt>
                <dd className="font-mono">{current.matched_order_code || "Chưa khớp đơn nào"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Mã tham chiếu</dt>
                <dd className="font-mono">{current.reference_code || "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Nguồn</dt>
                <dd>{current.source}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Ngày giao dịch</dt>
                <dd>{current.transaction_date}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Nhận lúc</dt>
                <dd>{formatDateTime(current.created_at, timeZone)}</dd>
              </div>
            </dl>

            <div>
              <div className="text-xs text-slate-500">Nội dung chuyển khoản</div>
              <p className="mt-1 whitespace-pre-wrap rounded-md bg-slate-50 p-2">
                {current.content || "—"}
              </p>
            </div>

            {current.raw_payload && (
              <details>
                <summary className="cursor-pointer text-slate-600">
                  Dữ liệu gốc từ cổng thanh toán (chỉ admin xem được)
                </summary>
                <pre className="mt-1 overflow-x-auto rounded bg-slate-900/90 p-2 text-xs text-slate-100">
                  {JSON.stringify(current.raw_payload, null, 2)}
                </pre>
              </details>
            )}
          </div>
        )}
      </DetailDrawer>

      <ManualRecordDialog open={manualOpen} onClose={() => setManualOpen(false)} />
    </div>
  );
}
