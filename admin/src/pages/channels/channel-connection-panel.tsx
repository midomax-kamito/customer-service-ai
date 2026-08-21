/**
 * The "is this channel actually working?" panel.
 *
 * A Meta channel can be configured perfectly and still be silent, because the
 * app was never installed on the Page. That failure has no symptom — no error,
 * no log line, just a bot that never answers — so the two buttons here exist to
 * turn it into something visible before a customer finds it.
 *
 * The third button answers a question the code cannot: which app id actually
 * receives a handed-over thread. `handoff.messenger_takeover_app_id` ships with
 * the value the community uses, but Meta's own reference does not document it,
 * so this reads the live Page and shows what is really there.
 */

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Banner, Button } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { formatDateTime } from "../../lib/format";
import type { ChannelOut, ConnectionCheck, SecondaryReceiver, SubscribeResult } from "../../lib/types";

/** Channels that talk to Meta. Others have nothing to check. */
const META_TYPES = new Set(["messenger", "instagram"]);

function daysUntil(iso: string | null): number | null {
  if (!iso) return null;
  return Math.floor((new Date(iso).getTime() - Date.now()) / 86_400_000);
}

export function ChannelConnectionPanel({
  channel,
  timeZone,
}: {
  channel: ChannelOut;
  timeZone: string;
}) {
  const [receivers, setReceivers] = useState<SecondaryReceiver[] | null>(null);

  const test = useMutation({
    mutationFn: () =>
      api.post<ConnectionCheck>(`/api/admin/channels/${channel.id}/test-connection`, {}),
  });
  const subscribe = useMutation({
    mutationFn: () =>
      api.post<SubscribeResult>(`/api/admin/channels/${channel.id}/subscribe`, {}),
  });
  const loadReceivers = useMutation({
    mutationFn: () =>
      api.get<SecondaryReceiver[]>(`/api/admin/channels/${channel.id}/secondary-receivers`),
    onSuccess: setReceivers,
  });

  if (!META_TYPES.has(channel.type)) return null;

  const expiresIn = daysUntil(channel.token_expires_at);
  const busy = test.isPending || subscribe.isPending || loadReceivers.isPending;

  return (
    <div className="space-y-3 border-t border-slate-200 pt-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={busy} onClick={() => test.mutate()}>
          Kiểm tra kết nối
        </Button>
        <Button disabled={busy} onClick={() => subscribe.mutate()}>
          Đăng ký webhook
        </Button>
        <Button disabled={busy} onClick={() => loadReceivers.mutate()}>
          Xem app nhận hội thoại
        </Button>
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-slate-600">
        <dt>Đăng ký webhook lúc</dt>
        <dd>
          {channel.webhook_subscribed_at ? (
            formatDateTime(channel.webhook_subscribed_at, timeZone)
          ) : (
            <Badge tone="amber">chưa đăng ký</Badge>
          )}
        </dd>
        <dt>Token hết hạn</dt>
        <dd>
          {channel.token_expires_at
            ? formatDateTime(channel.token_expires_at, timeZone)
            : "không rõ"}
        </dd>
      </dl>

      {/* The threshold is `channels.token_expiry_warning_days`, evaluated on
          the server — the shop can change it by publishing config, without a
          rebuild of this bundle. */}
      {channel.token_expiring_soon && expiresIn !== null && (
        <Banner tone={expiresIn <= 0 ? "error" : "warning"}>
          {expiresIn <= 0
            ? "Token đã hết hạn — bot không gửi được tin cho tới khi cấp token mới."
            : `Token còn ${expiresIn} ngày là hết hạn. Cấp token mới trước khi kênh ngừng hoạt động.`}
        </Banner>
      )}

      {/* The last provider error, kept on the row so it is visible on arrival
          rather than only to whoever happened to click the button. */}
      {channel.last_error && (
        <Banner tone="error">
          Lỗi gần nhất
          {channel.last_error_at ? ` (${formatDateTime(channel.last_error_at, timeZone)})` : ""}:{" "}
          {channel.last_error}
        </Banner>
      )}

      {test.data &&
        (test.data.ok ? (
          <Banner tone="info">
            Kết nối tốt — {test.data.page_name || "(không tên)"} ({test.data.page_id})
          </Banner>
        ) : (
          <Banner tone="error">Không kết nối được: {test.data.error}</Banner>
        ))}

      {subscribe.data &&
        (subscribe.data.ok ? (
          <Banner tone="info">
            Đã đăng ký các trường: {subscribe.data.fields.join(", ")}
          </Banner>
        ) : (
          <Banner tone="error">Đăng ký thất bại: {subscribe.data.error}</Banner>
        ))}

      {receivers && (
        <div className="text-xs text-slate-600">
          <div className="mb-1 font-medium">App có thể nhận hội thoại:</div>
          {receivers.length === 0 ? (
            <Badge tone="amber">chưa có app nào — bàn giao sẽ không chuyển được quyền</Badge>
          ) : (
            <ul className="space-y-0.5">
              {receivers.map((receiver) => (
                <li key={receiver.id} className="font-mono">
                  {receiver.id} — {receiver.name || "(không tên)"}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {(test.error || subscribe.error || loadReceivers.error) && (
        <Banner tone="error">
          {(test.error ?? subscribe.error ?? loadReceivers.error)?.message}
        </Banner>
      )}
    </div>
  );
}
