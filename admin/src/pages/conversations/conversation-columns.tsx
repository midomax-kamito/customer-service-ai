/**
 * Columns for the conversation list.
 *
 * Only `created_at`, `last_message_at`, `status` and `bot_reply_count` are
 * marked sortable — the same four the API whitelists. A header that sorts by a
 * column the server ignores looks like it worked and silently does nothing.
 */

import type { Column } from "../../components/data-table";
import { Badge } from "../../components/ui-primitives";
import { formatDateTime, formatNumber } from "../../lib/format";
import { channelTypeLabel, conversationStatus } from "../../lib/status-labels";
import type { ConversationSummary } from "../../lib/types";

export function conversationColumns(timeZone: string): Column<ConversationSummary>[] {
  return [
    {
      key: "customer",
      header: "Khách",
      render: (row) => (
        <div className="min-w-0">
          <div className="truncate font-medium text-slate-800">
            {row.customer_name || "Chưa rõ tên"}
          </div>
          <div className="text-xs text-slate-500">{row.customer_phone || "—"}</div>
        </div>
      ),
    },
    {
      key: "channel",
      header: "Kênh",
      render: (row) => (
        <div className="flex items-center gap-1.5">
          <span>{row.channel_name || channelTypeLabel(row.channel_type)}</span>
          {/* Sandbox rows only appear when explicitly asked for, so when one is
              on screen the operator needs to see WHY it is there. */}
          {row.is_sandbox && <Badge tone="sky">thử</Badge>}
        </div>
      ),
    },
    {
      key: "status",
      header: "Trạng thái",
      sortable: true,
      render: (row) => {
        const { label, tone } = conversationStatus(row.status);
        return (
          <div className="flex flex-col gap-1">
            <span>
              <Badge tone={tone}>{label}</Badge>
            </span>
            {row.handoff_reason && (
              <span className="text-xs text-slate-500">{row.handoff_reason}</span>
            )}
          </div>
        );
      },
    },
    {
      key: "bot_reply_count",
      header: "Bot trả lời",
      sortable: true,
      align: "right",
      render: (row) => (
        <span title={`${row.message_count} tin nhắn tất cả`}>
          {formatNumber(row.bot_reply_count)}
        </span>
      ),
    },
    {
      key: "last_message_at",
      header: "Tin cuối",
      sortable: true,
      render: (row) => formatDateTime(row.last_message_at, timeZone),
    },
    {
      key: "created_at",
      header: "Bắt đầu",
      sortable: true,
      render: (row) => formatDateTime(row.created_at, timeZone),
    },
  ];
}
