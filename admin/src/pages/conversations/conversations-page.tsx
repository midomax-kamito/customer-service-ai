/**
 * Every customer chat, and the screen Phase 06 collects its training signal from.
 *
 * Sandbox chats are hidden until asked for (C2). The toggle sends
 * `is_sandbox=true`, which SWAPS the list rather than adding to it — the API
 * filters on one value, so "chỉ chat thử" is the honest label for what it does.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DataTable } from "../../components/data-table";
import { DateRange, FilterSelect, FilterToggle, SearchBox } from "../../components/filter-controls";
import { PaginationBar } from "../../components/pagination-bar";
import { Banner, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { queryKeys } from "../../lib/query-keys";
import {
  CHANNEL_TYPE_OPTIONS,
  CONVERSATION_STATUS_OPTIONS,
} from "../../lib/status-labels";
import type { ConversationSummary, Page } from "../../lib/types";
import { useTimezone } from "../../lib/use-session";
import { useListState } from "../../lib/use-list-state";
import { conversationColumns } from "./conversation-columns";
import { ConversationDetail } from "./conversation-detail";

export function ConversationsPage() {
  const timeZone = useTimezone();
  const list = useListState("-last_message_at");
  const [channelType, setChannelType] = useState("");
  const [status, setStatus] = useState("");
  const [sandbox, setSandbox] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);

  const params = {
    page: list.page,
    size: list.size,
    sort: list.sort,
    q: list.search,
    channel_type: channelType,
    status,
    is_sandbox: sandbox,
    from,
    to,
  };

  const conversations = useQuery({
    queryKey: queryKeys.conversations(params),
    queryFn: () => api.get<Page<ConversationSummary>>(`/api/admin/conversations${query(params)}`),
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Hội thoại</h1>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <SearchBox
            value={list.search}
            onChange={list.setSearch}
            placeholder="Tìm theo tên hoặc số điện thoại…"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <FilterSelect
          label="Kênh"
          value={channelType}
          options={CHANNEL_TYPE_OPTIONS}
          onChange={(value) => {
            setChannelType(value);
            list.setPage(1);
          }}
        />
        <FilterSelect
          label="Trạng thái"
          value={status}
          options={CONVERSATION_STATUS_OPTIONS}
          onChange={(value) => {
            setStatus(value);
            list.setPage(1);
          }}
        />
        <DateRange
          from={from}
          to={to}
          onFrom={(value) => {
            setFrom(value);
            list.setPage(1);
          }}
          onTo={(value) => {
            setTo(value);
            list.setPage(1);
          }}
        />
        <FilterToggle
          label="Chỉ chat thử"
          checked={sandbox}
          hint="Chat từ trang Xem trước và kịch bản, mặc định ẩn khỏi danh sách khách thật"
          onChange={(value) => {
            setSandbox(value);
            list.setPage(1);
          }}
        />
      </div>

      {conversations.error && <Banner tone="error">{conversations.error.message}</Banner>}

      <Card>
        <DataTable
          columns={conversationColumns(timeZone)}
          rows={conversations.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={list.sort}
          onSortChange={list.setSort}
          loading={conversations.isLoading}
          onRowClick={(row) => setOpenId(row.id)}
          emptyText="Chưa có hội thoại nào khớp bộ lọc"
        />
        <PaginationBar
          page={list.page}
          size={list.size}
          total={conversations.data?.total ?? 0}
          onPageChange={list.setPage}
          onSizeChange={list.setSize}
        />
      </Card>

      <ConversationDetail
        conversationId={openId}
        timeZone={timeZone}
        onClose={() => setOpenId(null)}
      />
    </div>
  );
}
