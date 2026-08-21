/**
 * Orders, with the two filters an operator actually opens this screen for:
 * "which pushes failed" and "who has not paid yet" (H9).
 *
 * Test orders are hidden by default for the same reason sandbox chats are —
 * they are the shop's own experiments and they distort every count on screen.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DataTable } from "../../components/data-table";
import { FilterSelect, FilterToggle, SearchBox } from "../../components/filter-controls";
import { PaginationBar } from "../../components/pagination-bar";
import { Banner, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { queryKeys } from "../../lib/query-keys";
import { ORDER_STATUS_OPTIONS, PUSH_STATUS_OPTIONS } from "../../lib/status-labels";
import type { OrderSummary, Page } from "../../lib/types";
import { useListState } from "../../lib/use-list-state";
import { useTimezone } from "../../lib/use-session";
import { orderColumns } from "./order-columns";
import { OrderDetail } from "./order-detail";

export function OrdersPage() {
  const timeZone = useTimezone();
  const list = useListState("-created_at");
  const [statusFilter, setStatusFilter] = useState("");
  const [pushFilter, setPushFilter] = useState("");
  const [includeTest, setIncludeTest] = useState(false);
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [openCode, setOpenCode] = useState<string | null>(null);
  const [confirmRetry, setConfirmRetry] = useState(false);

  const params = {
    page: list.page,
    size: list.size,
    sort: list.sort,
    q: list.search,
    status_filter: statusFilter,
    push_status: pushFilter,
    include_test: includeTest,
    overdue_only: overdueOnly,
  };

  const orders = useQuery({
    queryKey: queryKeys.orders(params),
    queryFn: () => api.get<Page<OrderSummary>>(`/api/admin/orders${query(params)}`),
  });

  const reset = () => list.setPage(1);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Đơn hàng</h1>
        <div className="ml-auto">
          <SearchBox
            value={list.search}
            onChange={list.setSearch}
            placeholder="Mã đơn, tên hoặc số điện thoại…"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <FilterSelect
          label="Trạng thái"
          value={statusFilter}
          options={ORDER_STATUS_OPTIONS}
          onChange={(value) => {
            setStatusFilter(value);
            reset();
          }}
        />
        <FilterSelect
          label="Đẩy Haravan"
          value={pushFilter}
          options={PUSH_STATUS_OPTIONS}
          onChange={(value) => {
            setPushFilter(value);
            reset();
          }}
        />
        <FilterToggle
          label="Chỉ đơn quá hạn"
          checked={overdueOnly}
          hint="Đơn chờ thanh toán quá số giờ đặt trong Cấu hình → Đơn hàng"
          onChange={(value) => {
            setOverdueOnly(value);
            reset();
          }}
        />
        <FilterToggle
          label="Kèm đơn thử"
          checked={includeTest}
          hint="Đơn tạo từ trang Xem trước hoặc kịch bản"
          onChange={(value) => {
            setIncludeTest(value);
            reset();
          }}
        />
      </div>

      {orders.error && <Banner tone="error">{orders.error.message}</Banner>}

      <Card>
        <DataTable
          columns={orderColumns(timeZone)}
          rows={orders.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={list.sort}
          onSortChange={list.setSort}
          loading={orders.isLoading}
          onRowClick={(row) => setOpenCode(row.order_code)}
          emptyText="Chưa có đơn nào khớp bộ lọc"
        />
        <PaginationBar
          page={list.page}
          size={list.size}
          total={orders.data?.total ?? 0}
          onPageChange={list.setPage}
          onSizeChange={list.setSize}
        />
      </Card>

      <OrderDetail
        orderCode={openCode}
        timeZone={timeZone}
        confirmRetry={confirmRetry}
        onConfirmRetry={setConfirmRetry}
        onClose={() => {
          setOpenCode(null);
          setConfirmRetry(false);
        }}
      />
    </div>
  );
}
