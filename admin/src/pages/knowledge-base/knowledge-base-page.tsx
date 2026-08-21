/**
 * Documents the bot may quote, plus the one button on this app that spends money.
 *
 * "Embed lại toàn bộ" asks the server what it would cost first
 * (`/reindex-estimate`) and puts that number in the confirmation dialog. A
 * confirmation that only says "bạn có chắc không?" teaches people to click
 * through; one that says "khoảng 42.000 token, ~1.900đ" is a decision.
 *
 * The table is server-paged like every other list here: search, sort and page
 * are query parameters, never a client-side filter.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DataTable } from "../../components/data-table";
import { PaginationBar } from "../../components/pagination-bar";
import { Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatNumber, formatVnd } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { KbDocumentDetail, KbDocumentSummary, Page, ReindexEstimate } from "../../lib/types";
import { documentColumns } from "./document-columns";
import { DocumentEditor } from "./document-editor";


export function KnowledgeBasePage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("-updated_at");
  const [editing, setEditing] = useState<KbDocumentDetail | null | undefined>(undefined);
  const [confirmReindex, setConfirmReindex] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<KbDocumentSummary | null>(null);

  const documents = useQuery({
    queryKey: queryKeys.kbDocuments(page, size, search, sort),
    queryFn: () =>
      api.get<Page<KbDocumentSummary>>(
        `/api/admin/kb/documents${query({ page, size, q: search, sort })}`,
      ),
  });

  const estimate = useQuery({
    queryKey: queryKeys.kbEstimate,
    queryFn: () => api.get<ReindexEstimate>("/api/admin/kb/reindex-estimate"),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.kb });
  };

  const reindexAll = useMutation({
    mutationFn: () => api.post("/api/admin/kb/reindex"),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/admin/kb/documents/${id}`),
    onSuccess: invalidate,
  });

  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api.upload<KbDocumentDetail>("/api/admin/kb/documents/upload", form);
    },
    onSuccess: invalidate,
  });

  async function openDocument(row: KbDocumentSummary) {
    setEditing(await api.get<KbDocumentDetail>(`/api/admin/kb/documents/${row.id}`));
  }

  const columns = documentColumns(setPendingDelete);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Kho kiến thức</h1>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <input
            type="search"
            placeholder="Tìm theo tiêu đề…"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(1);
            }}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />

          <label className="cursor-pointer rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm">
            Tải file văn bản
            <input
              type="file"
              accept=".txt,.md,.csv,text/plain,text/markdown,text/csv"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) upload.mutate(file);
                event.target.value = "";
              }}
            />
          </label>

          <Button onClick={() => setEditing(null)}>Tài liệu mới</Button>
          <Button variant="primary" onClick={() => setConfirmReindex(true)}>
            Embed lại toàn bộ
          </Button>
        </div>
      </div>

      {upload.error && <Banner tone="error">{upload.error.message}</Banner>}
      {remove.error && <Banner tone="error">{remove.error.message}</Banner>}
      {reindexAll.isSuccess && (
        <Banner tone="info">Đã xếp hàng embed lại. Số chunk cập nhật khi worker chạy xong.</Banner>
      )}

      {editing !== undefined && (
        <DocumentEditor document={editing} onClose={() => setEditing(undefined)} />
      )}

      <Card>
        <DataTable
          columns={columns}
          rows={documents.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={sort}
          onSortChange={setSort}
          loading={documents.isLoading}
          onRowClick={(row) => void openDocument(row)}
          emptyText="Chưa có tài liệu nào"
        />
        <PaginationBar
          page={page}
          size={size}
          total={documents.data?.total ?? 0}
          onPageChange={setPage}
          onSizeChange={setSize}
        />
      </Card>

      <ConfirmDialog
        open={confirmReindex}
        title="Embed lại toàn bộ kho kiến thức?"
        busy={reindexAll.isPending}
        confirmLabel="Embed lại"
        detail={
          estimate.data ? (
            <>
              {estimate.data.documents} tài liệu · {formatNumber(estimate.data.chunks)} chunk · ước
              tính <strong>{formatNumber(estimate.data.tokens)} token</strong> ≈{" "}
              <strong>{formatVnd(estimate.data.cost_vnd)}</strong> với model{" "}
              <code>{estimate.data.model}</code>. Đây là ước tính theo số ký tự, không phải hoá đơn.
            </>
          ) : (
            "Đang tính chi phí ước tính…"
          )
        }
        onCancel={() => setConfirmReindex(false)}
        onConfirm={async () => {
          await reindexAll.mutateAsync();
          setConfirmReindex(false);
        }}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        title={`Xoá “${pendingDelete?.title}”?`}
        destructive
        busy={remove.isPending}
        confirmLabel="Xoá"
        detail="Tài liệu và toàn bộ chunk đã embed sẽ bị xoá. Không khôi phục được."
        onCancel={() => setPendingDelete(null)}
        onConfirm={async () => {
          if (pendingDelete) await remove.mutateAsync(pendingDelete.id);
          setPendingDelete(null);
        }}
      />
    </div>
  );
}
