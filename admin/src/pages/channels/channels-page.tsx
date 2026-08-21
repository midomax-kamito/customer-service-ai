/**
 * Which surfaces the bot answers on.
 *
 * The enable switch is the fastest lever the shop has when something is going
 * wrong on one channel — so it is one click, and it is the only thing an
 * `editor` can do here. Naming, ids and credentials are `admin` work: a page
 * access token can send messages as the shop, which puts it at the same trust
 * level as the protected config paths (C4).
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { DataTable } from "../../components/data-table";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import { channelTypeLabel } from "../../lib/status-labels";
import type { ChannelOut, Page } from "../../lib/types";
import { useIsAdmin, useTimezone } from "../../lib/use-session";
import { ChannelEditor } from "./channel-editor";

export function ChannelsPage() {
  const timeZone = useTimezone();
  const isAdmin = useIsAdmin();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [sort, setSort] = useState("id");
  const [editing, setEditing] = useState<ChannelOut | null>(null);

  const channels = useQuery({
    queryKey: queryKeys.channels(page, size),
    queryFn: () => api.get<Page<ChannelOut>>(`/api/admin/channels${query({ page, size, sort })}`),
  });

  const toggle = useMutation({
    mutationFn: (channel: ChannelOut) =>
      api.put<ChannelOut>(`/api/admin/channels/${channel.id}`, {
        is_enabled: !channel.is_enabled,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryScopes.channels });
    },
  });

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Kênh</h1>

      {channels.error && <Banner tone="error">{channels.error.message}</Banner>}
      {toggle.error && <Banner tone="error">{toggle.error.message}</Banner>}

      <Card>
        <DataTable
          columns={[
            {
              key: "name",
              header: "Kênh",
              sortable: true,
              render: (row) => (
                <div>
                  <div className="font-medium text-slate-800">{row.name}</div>
                  <div className="text-xs text-slate-500">{channelTypeLabel(row.type)}</div>
                </div>
              ),
            },
            {
              key: "external_id",
              header: "ID nhà cung cấp",
              render: (row) => (
                <span className="font-mono text-xs">{row.external_id || "—"}</span>
              ),
            },
            {
              key: "credentials",
              header: "Khoá bí mật",
              render: (row) =>
                row.has_credentials ? (
                  <span className="font-mono text-xs" title="Chỉ hiện 4 ký tự cuối">
                    {row.credentials_hint}
                  </span>
                ) : (
                  <Badge tone="amber">chưa đặt</Badge>
                ),
            },
            {
              key: "is_enabled",
              header: "Trạng thái",
              render: (row) => (
                <Badge tone={row.is_enabled ? "green" : "slate"}>
                  {row.is_enabled ? "Đang bật" : "Đang tắt"}
                </Badge>
              ),
            },
            {
              key: "created_at",
              header: "Tạo lúc",
              sortable: true,
              render: (row) => formatDateTime(row.created_at, timeZone),
            },
            {
              key: "actions",
              header: "",
              align: "right",
              render: (row) => (
                <div className="flex justify-end gap-2">
                  <Button disabled={toggle.isPending} onClick={() => toggle.mutate(row)}>
                    {row.is_enabled ? "Tắt" : "Bật"}
                  </Button>
                  {isAdmin && <Button onClick={() => setEditing(row)}>Sửa</Button>}
                </div>
              ),
            },
          ]}
          rows={channels.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={sort}
          onSortChange={setSort}
          loading={channels.isLoading}
          emptyText="Chưa có kênh nào"
        />
        <PaginationBar
          page={page}
          size={size}
          total={channels.data?.total ?? 0}
          onPageChange={setPage}
          onSizeChange={setSize}
        />
      </Card>

      {editing && (
        <ChannelEditor
          channel={editing}
          canEditCredentials={isAdmin}
          timeZone={timeZone}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
