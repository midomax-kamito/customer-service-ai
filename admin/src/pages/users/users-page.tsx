/**
 * Who can get into this portal. `admin` only, on the server as well as here.
 *
 * There is no delete button, on purpose. Ratings and audit rows point at these
 * accounts; deactivating stops every login and revokes every live session, which
 * is the whole security effect of a delete without detaching the history.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DataTable } from "../../components/data-table";
import { SearchBox } from "../../components/filter-controls";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { Page, UserSummary } from "../../lib/types";
import { useListState } from "../../lib/use-list-state";
import { useIsAdmin, useSession, useTimezone } from "../../lib/use-session";
import { UserEditor } from "./user-editor";

export function UsersPage() {
  const timeZone = useTimezone();
  const me = useSession();
  const isAdmin = useIsAdmin();
  const queryClient = useQueryClient();
  const list = useListState("id");
  const [editing, setEditing] = useState<UserSummary | null | undefined>(undefined);
  const [pendingToggle, setPendingToggle] = useState<UserSummary | null>(null);

  const params = { page: list.page, size: list.size, sort: list.sort, q: list.search };

  const users = useQuery({
    queryKey: queryKeys.users(params),
    queryFn: () => api.get<Page<UserSummary>>(`/api/admin/users${query(params)}`),
  });

  const setActive = useMutation({
    mutationFn: (user: UserSummary) =>
      api.put(`/api/admin/users/${user.id}`, { is_active: !user.is_active }),
    onSuccess: () => {
      setPendingToggle(null);
      void queryClient.invalidateQueries({ queryKey: queryScopes.users });
    },
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Người dùng</h1>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <SearchBox
            value={list.search}
            onChange={list.setSearch}
            placeholder="Email hoặc họ tên…"
          />
          {/* An editor who types this URL gets a 403 banner from the API. The
              button is hidden so the page does not also offer them an action
              that can only fail. */}
          {isAdmin && (
            <Button variant="primary" onClick={() => setEditing(null)}>
              Thêm người dùng
            </Button>
          )}
        </div>
      </div>

      {users.error && <Banner tone="error">{users.error.message}</Banner>}
      {setActive.error && <Banner tone="error">{setActive.error.message}</Banner>}

      <Card>
        <DataTable
          columns={[
            {
              key: "email",
              header: "Tài khoản",
              sortable: true,
              render: (row) => (
                <div>
                  <div className="font-medium text-slate-800">{row.full_name || "—"}</div>
                  <div className="text-xs text-slate-500">{row.email}</div>
                </div>
              ),
            },
            {
              key: "role",
              header: "Vai trò",
              sortable: true,
              render: (row) => (
                <Badge tone={row.role === "admin" ? "sky" : "slate"}>
                  {row.role === "admin" ? "Quản trị" : "Biên tập"}
                </Badge>
              ),
            },
            {
              key: "is_active",
              header: "Trạng thái",
              sortable: true,
              render: (row) => (
                <Badge tone={row.is_active ? "green" : "rose"}>
                  {row.is_active ? "Đang dùng" : "Đã khoá"}
                </Badge>
              ),
            },
            {
              key: "last_login_at",
              header: "Đăng nhập cuối",
              sortable: true,
              render: (row) => formatDateTime(row.last_login_at, timeZone),
            },
            {
              key: "actions",
              header: "",
              align: "right",
              render: (row) => (
                <div className="flex justify-end gap-2">
                  <Button onClick={() => setEditing(row)}>Sửa</Button>
                  {/* Hidden for your own row: the server refuses self-lockout
                      anyway, and offering a button that always 409s is noise. */}
                  {row.id !== me?.id && (
                    <Button
                      variant={row.is_active ? "danger" : "secondary"}
                      onClick={() => setPendingToggle(row)}
                    >
                      {row.is_active ? "Khoá" : "Mở khoá"}
                    </Button>
                  )}
                </div>
              ),
            },
          ]}
          rows={users.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={list.sort}
          onSortChange={list.setSort}
          loading={users.isLoading}
          emptyText="Chưa có người dùng nào khớp"
        />
        <PaginationBar
          page={list.page}
          size={list.size}
          total={users.data?.total ?? 0}
          onPageChange={list.setPage}
          onSizeChange={list.setSize}
        />
      </Card>

      {editing !== undefined && (
        <UserEditor user={editing} onClose={() => setEditing(undefined)} />
      )}

      <ConfirmDialog
        open={pendingToggle !== null}
        title={
          pendingToggle?.is_active
            ? `Khoá tài khoản ${pendingToggle?.email}?`
            : `Mở khoá ${pendingToggle?.email}?`
        }
        destructive={pendingToggle?.is_active}
        busy={setActive.isPending}
        confirmLabel={pendingToggle?.is_active ? "Khoá" : "Mở khoá"}
        detail={
          pendingToggle?.is_active
            ? "Người này sẽ bị đăng xuất khỏi mọi thiết bị ngay và không đăng nhập lại được. Đánh giá và lịch sử thao tác vẫn giữ nguyên."
            : "Người này đăng nhập lại được bằng mật khẩu cũ."
        }
        onCancel={() => setPendingToggle(null)}
        onConfirm={() => {
          if (pendingToggle) setActive.mutate(pendingToggle);
        }}
      />
    </div>
  );
}
