/**
 * One transcript, oldest message first — the order it actually happened in.
 *
 * Rating and handoff both refetch this conversation AND invalidate the list,
 * because both change what the list shows (a rated turn, a new status). The
 * drawer never patches its own copy of the row: the server is the only thing
 * that knows what the row now says.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { DetailDrawer } from "../../components/detail-drawer";
import { Badge, Banner, Button } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { formatDateTime } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import { channelTypeLabel, conversationStatus } from "../../lib/status-labels";
import type { ConversationDetail as Detail } from "../../lib/types";
import { MessageBubble } from "./message-bubble";

type Props = { conversationId: string | null; timeZone: string; onClose: () => void };

export function ConversationDetail({ conversationId, timeZone, onClose }: Props) {
  const queryClient = useQueryClient();
  const [handoffReason, setHandoffReason] = useState("");
  const [handoffOpen, setHandoffOpen] = useState(false);

  const detail = useQuery({
    queryKey: queryKeys.conversation(conversationId),
    queryFn: () => api.get<Detail>(`/api/admin/conversations/${conversationId}`),
    enabled: conversationId !== null,
  });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.conversations });
  };

  const rate = useMutation({
    mutationFn: ({ messageId, rating, note }: { messageId: number; rating: 1 | -1; note: string }) =>
      api.post(`/api/admin/conversations/${conversationId}/messages/${messageId}/rating`, {
        rating,
        note: note || null,
      }),
    onSuccess: refresh,
  });

  // One request does the whole "thumbs down + here is the right answer" step,
  // and it also touches the training screens — hence the second invalidation.
  const correct = useMutation({
    mutationFn: ({
      messageId,
      corrected,
      note,
    }: {
      messageId: number;
      corrected: string;
      note: string;
    }) =>
      api.post(`/api/admin/messages/${messageId}/correction`, {
        corrected_content: corrected,
        note: note || null,
      }),
    onSuccess: () => {
      refresh();
      void queryClient.invalidateQueries({ queryKey: queryScopes.training });
    },
  });

  const handoff = useMutation({
    mutationFn: (reason: string) =>
      api.post(`/api/admin/conversations/${conversationId}/handoff`, { reason }),
    onSuccess: () => {
      setHandoffOpen(false);
      setHandoffReason("");
      refresh();
    },
  });

  // The other half of the handoff: `take_thread_control` on the provider, then
  // the conversation goes back to `active`. Deliberately a separate endpoint
  // rather than a status edit — reopening locally while the Page Inbox still
  // owns the thread would have the bot and a human replying at the same time.
  const resume = useMutation({
    mutationFn: () => api.post(`/api/admin/conversations/${conversationId}/resume`, {}),
    onSuccess: refresh,
  });

  const conversation = detail.data;
  const status = conversation ? conversationStatus(conversation.status) : null;
  const handedOver =
    conversation?.status === "handoff_pending" || conversation?.status === "handoff_human";

  return (
    <DetailDrawer
      open={conversationId !== null}
      title={conversation?.customer_name || "Hội thoại"}
      subtitle={
        conversation && (
          <span className="flex flex-wrap items-center gap-2">
            {status && <Badge tone={status.tone}>{status.label}</Badge>}
            <span>{conversation.channel_name || channelTypeLabel(conversation.channel_type)}</span>
            {conversation.customer_phone && <span>{conversation.customer_phone}</span>}
            <span>{formatDateTime(conversation.created_at, timeZone)}</span>
          </span>
        )
      }
      actions={
        conversation ? (
          handedOver ? (
            <Button disabled={resume.isPending} onClick={() => resume.mutate()}>
              Trả lại cho bot
            </Button>
          ) : (
            <Button onClick={() => setHandoffOpen((open) => !open)}>Chuyển người thật</Button>
          )
        ) : null
      }
      onClose={onClose}
    >
      {detail.isLoading && <p className="text-sm text-slate-500">Đang tải hội thoại…</p>}
      {detail.error && <Banner tone="error">{detail.error.message}</Banner>}
      {rate.error && <Banner tone="error">{rate.error.message}</Banner>}
      {correct.error && <Banner tone="error">{correct.error.message}</Banner>}
      {handoff.error && <Banner tone="error">{handoff.error.message}</Banner>}
      {resume.error && <Banner tone="error">{resume.error.message}</Banner>}

      {handoffOpen && (
        <div className="mb-4 space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3">
          <label className="block text-sm font-medium text-amber-900" htmlFor="handoff-reason">
            Lý do chuyển cho người thật
          </label>
          <input
            id="handoff-reason"
            value={handoffReason}
            maxLength={300}
            onChange={(event) => setHandoffReason(event.target.value)}
            placeholder="Khách hỏi chuyện bảo hành, bot không nắm"
            className="w-full rounded-md border border-amber-300 px-2 py-1 text-sm"
          />
          <div className="flex gap-2">
            <Button
              variant="primary"
              disabled={handoff.isPending || handoffReason.trim().length === 0}
              onClick={() => handoff.mutate(handoffReason.trim())}
            >
              Chuyển ngay
            </Button>
            <Button onClick={() => setHandoffOpen(false)}>Thôi</Button>
          </div>
        </div>
      )}

      {conversation?.handoff_reason && (
        <div className="mb-4">
          <Banner tone="warning">
            Đã chuyển người thật: {conversation.handoff_reason}
            {conversation.handoff_at && ` · ${formatDateTime(conversation.handoff_at, timeZone)}`}
          </Banner>
        </div>
      )}

      <div className="space-y-3">
        {conversation?.messages.map((message) => (
          <MessageBubble
            key={message.id}
            message={message}
            timeZone={timeZone}
            busy={rate.isPending || correct.isPending}
            onRate={async (rating, note) => {
              await rate.mutateAsync({ messageId: message.id, rating, note });
            }}
            onCorrect={async (corrected, note) => {
              await correct.mutateAsync({ messageId: message.id, corrected, note });
            }}
          />
        ))}
        {conversation?.messages.length === 0 && (
          <p className="text-sm text-slate-500">Hội thoại này chưa có tin nhắn nào.</p>
        )}
      </div>
    </DetailDrawer>
  );
}
