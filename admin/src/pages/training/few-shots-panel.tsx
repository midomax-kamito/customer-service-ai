/**
 * Examples the bot has been taught, and the switch that arms them.
 *
 * Everything here arrives OFF. The list is the gate between "someone typed a
 * better answer" and "the bot says that from now on", so the toggle is the
 * primary control on the row and the warning about what an armed example does
 * sits above the table rather than in a tooltip nobody opens.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DataTable, type Column } from "../../components/data-table";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { FewShotExample, Page } from "../../lib/types";

const DISPLAY_TZ = "Asia/Ho_Chi_Minh";

export function FewShotsPanel() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [sort, setSort] = useState("-created_at");
  const [search, setSearch] = useState("");
  const [pendingDelete, setPendingDelete] = useState<FewShotExample | null>(null);
  const [promoting, setPromoting] = useState<FewShotExample | null>(null);
  const [title, setTitle] = useState("");

  const examples = useQuery({
    queryKey: queryKeys.fewShots({ page, size, sort, search }),
    queryFn: () =>
      api.get<Page<FewShotExample>>(
        `/api/admin/training/few-shots${query({ page, size, sort, q: search })}`,
      ),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.training });
  };

  const toggle = useMutation({
    mutationFn: (row: FewShotExample) =>
      api.put<FewShotExample>(`/api/admin/training/few-shots/${row.id}`, {
        is_active: !row.is_active,
      }),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/admin/training/few-shots/${id}`),
    onSuccess: invalidate,
  });

  const promote = useMutation({
    mutationFn: (row: FewShotExample) =>
      api.post(`/api/admin/training/few-shots/${row.id}/promote-kb`, { title }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryScopes.kb });
      setPromoting(null);
    },
  });

  const columns: Column<FewShotExample>[] = [
    {
      key: "user_text",
      header: "Khách hỏi",
      render: (row) => <span className="text-slate-700">{row.user_text}</span>,
    },
    { key: "reply_text", header: "Trả lời đúng", render: (row) => row.reply_text },
    {
      key: "is_active",
      header: "Trạng thái",
      sortable: true,
      render: (row) =>
        row.is_active ? <Badge tone="green">đang dạy</Badge> : <Badge>chưa bật</Badge>,
    },
    {
      key: "created_at",
      header: "Tạo lúc",
      sortable: true,
      render: (row) => formatDateTime(row.created_at, DISPLAY_TZ),
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button
            variant={row.is_active ? "secondary" : "primary"}
            onClick={() => toggle.mutate(row)}
          >
            {row.is_active ? "Tắt" : "Bật"}
          </Button>
          <Button
            onClick={() => {
              setPromoting(row);
              setTitle(row.user_text.slice(0, 80));
            }}
          >
            Đưa vào kho kiến thức
          </Button>
          <Button variant="danger" onClick={() => setPendingDelete(row)}>
            Xoá
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-4">
      <Banner tone="warning">
        Ví dụ đã bật sẽ được chèn vào prompt của mọi lượt chat có nội dung tương tự. Đừng bật ví dụ
        hứa giảm giá, hứa thời gian giao hàng, hay có thông tin cá nhân của khách.
      </Banner>

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          placeholder="Tìm trong câu hỏi hoặc câu trả lời…"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setPage(1);
          }}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
      </div>

      {toggle.error && <Banner tone="error">{toggle.error.message}</Banner>}
      {promote.error && <Banner tone="error">{promote.error.message}</Banner>}

      <Card>
        <DataTable
          columns={columns}
          rows={examples.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={sort}
          onSortChange={setSort}
          loading={examples.isLoading}
          emptyText="Chưa có ví dụ nào. Chấm 👎 và nhập câu đúng ở màn Hội thoại để tạo."
        />
        <PaginationBar
          page={page}
          size={size}
          total={examples.data?.total ?? 0}
          onPageChange={setPage}
          onSizeChange={setSize}
        />
      </Card>

      <ConfirmDialog
        open={promoting !== null}
        title="Đưa ví dụ này vào kho kiến thức?"
        busy={promote.isPending}
        confirmLabel="Tạo tài liệu"
        detail={
          <div className="space-y-2">
            <p>
              Ví dụ dạy bot <em>cách</em> trả lời; tài liệu cho bot một <em>dữ kiện</em> để trả lời.
              Giữ cả hai là bình thường.
            </p>
            <input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Tiêu đề tài liệu"
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
        }
        onCancel={() => setPromoting(null)}
        onConfirm={async () => {
          if (promoting) await promote.mutateAsync(promoting);
        }}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        title="Xoá ví dụ này?"
        destructive
        busy={remove.isPending}
        confirmLabel="Xoá"
        detail="Câu trả lời đã sửa vẫn còn trên tin nhắn gốc; chỉ ví dụ dùng để dạy bot bị xoá."
        onCancel={() => setPendingDelete(null)}
        onConfirm={async () => {
          if (pendingDelete) await remove.mutateAsync(pendingDelete.id);
          setPendingDelete(null);
        }}
      />
    </div>
  );
}
