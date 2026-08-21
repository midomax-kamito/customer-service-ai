/**
 * What the bot is allowed to sell, and the two buttons that refill it.
 *
 * "Embed lại toàn bộ" spends real money on the embedding API, so it goes through
 * a confirmation that says so. `force` is deliberately NOT offered as a casual
 * toggle: the default pass skips products whose text has not changed, which is
 * the cheap and correct behaviour almost every time.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DataTable } from "../../components/data-table";
import { FilterSelect, SearchBox } from "../../components/filter-controls";
import { PaginationBar } from "../../components/pagination-bar";
import { Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { Page, ProductSummary, TaskAccepted } from "../../lib/types";
import { useListState } from "../../lib/use-list-state";
import { useIsAdmin, useTimezone } from "../../lib/use-session";
import { productColumns } from "./product-columns";
import { SyncLogPanel } from "./sync-log-panel";

const ACTIVE_OPTIONS = [
  { value: "true", label: "Đang bán" },
  { value: "false", label: "Ngừng bán" },
];

export function CatalogPage() {
  const timeZone = useTimezone();
  const isAdmin = useIsAdmin();
  const queryClient = useQueryClient();
  const list = useListState("-synced_at");
  const [activeFilter, setActiveFilter] = useState("");
  const [pending, setPending] = useState<"sync" | "embed" | null>(null);

  const params = {
    page: list.page,
    size: list.size,
    sort: list.sort,
    q: list.search,
    is_active: activeFilter,
  };

  const products = useQuery({
    queryKey: queryKeys.products(params),
    queryFn: () => api.get<Page<ProductSummary>>(`/api/admin/catalog/products${query(params)}`),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.catalog });
  };

  const sync = useMutation({
    mutationFn: () =>
      api.post<TaskAccepted>("/api/admin/catalog/sync", { mode: "incremental" }),
    onSuccess: invalidate,
  });

  const reEmbed = useMutation({
    mutationFn: () =>
      api.post<TaskAccepted>("/api/admin/catalog/re-embed", { product_ids: [], force: false }),
    onSuccess: invalidate,
  });

  const running = sync.isPending || reEmbed.isPending;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Sản phẩm</h1>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <SearchBox
            value={list.search}
            onChange={list.setSearch}
            placeholder="Tên sản phẩm hoặc SKU…"
          />
          {isAdmin && (
            <>
              <Button onClick={() => setPending("sync")}>Đồng bộ ngay</Button>
              <Button variant="primary" onClick={() => setPending("embed")}>
                Embed sản phẩm mới
              </Button>
            </>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <FilterSelect
          label="Tình trạng"
          value={activeFilter}
          options={ACTIVE_OPTIONS}
          onChange={(value) => {
            setActiveFilter(value);
            list.setPage(1);
          }}
        />
      </div>

      {products.error && <Banner tone="error">{products.error.message}</Banner>}
      {sync.error && <Banner tone="error">{sync.error.message}</Banner>}
      {reEmbed.error && <Banner tone="error">{reEmbed.error.message}</Banner>}
      {sync.data && <Banner tone="info">{sync.data.message}</Banner>}
      {reEmbed.data && <Banner tone="info">{reEmbed.data.message}</Banner>}

      <Card>
        <DataTable
          columns={productColumns(timeZone)}
          rows={products.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={list.sort}
          onSortChange={list.setSort}
          loading={products.isLoading}
          emptyText="Chưa có sản phẩm nào. Bấm “Đồng bộ ngay” để kéo từ Haravan về."
        />
        <PaginationBar
          page={list.page}
          size={list.size}
          total={products.data?.total ?? 0}
          onPageChange={list.setPage}
          onSizeChange={list.setSize}
        />
      </Card>

      <SyncLogPanel timeZone={timeZone} />

      <ConfirmDialog
        open={pending === "sync"}
        title="Đồng bộ sản phẩm từ Haravan?"
        busy={running}
        confirmLabel="Đồng bộ"
        detail="Chạy kiểu incremental: chỉ kéo về sản phẩm đổi từ lần đồng bộ trước. Kết quả hiện ở bảng “Lần đồng bộ gần đây”."
        onCancel={() => setPending(null)}
        onConfirm={async () => {
          await sync.mutateAsync();
          setPending(null);
        }}
      />

      <ConfirmDialog
        open={pending === "embed"}
        title="Embed các sản phẩm chưa có vector?"
        busy={running}
        confirmLabel="Embed"
        detail="Chỉ embed sản phẩm có nội dung thay đổi hoặc chưa từng embed. Việc này gọi API embedding và tốn tiền thật."
        onCancel={() => setPending(null)}
        onConfirm={async () => {
          await reEmbed.mutateAsync();
          setPending(null);
        }}
      />
    </div>
  );
}
