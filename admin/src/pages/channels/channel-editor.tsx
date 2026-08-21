/**
 * Edit one channel, and set its credential.
 *
 * The credential is write-only across the API boundary: the server returns
 * whether one is set and a masked tail, never the secret. So this form starts
 * EMPTY rather than pre-filled, and an empty box means "leave it alone" — a form
 * that showed dots and saved them would overwrite a live page token with the
 * literal string of dots.
 *
 * Baseline for the editable fields is held in component state, not read back out
 * of the query cache (P4a lesson): a cache-derived baseline shows the old value
 * after a successful save and the operator edits it twice.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Banner, Button, TextField } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { queryScopes } from "../../lib/query-keys";
import { channelTypeLabel } from "../../lib/status-labels";
import type { ChannelOut } from "../../lib/types";
import { ChannelConnectionPanel } from "./channel-connection-panel";

type Props = {
  channel: ChannelOut;
  canEditCredentials: boolean;
  timeZone: string;
  onClose: () => void;
};

export function ChannelEditor({ channel, canEditCredentials, timeZone, onClose }: Props) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(channel.name);
  const [externalId, setExternalId] = useState(channel.external_id ?? "");
  const [secret, setSecret] = useState("");
  // Meta reports a page token's lifetime once, at issue time. Nothing can read
  // it back later, so the expiry is whatever the person who pasted the token
  // records here — and it is what drives the warning before the channel dies.
  const [tokenExpiresAt, setTokenExpiresAt] = useState(
    channel.token_expires_at ? channel.token_expires_at.slice(0, 10) : "",
  );

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.channels });
  };

  const save = useMutation({
    mutationFn: () =>
      api.put<ChannelOut>(`/api/admin/channels/${channel.id}`, {
        name: name.trim(),
        external_id: externalId.trim() || null,
        token_expires_at: tokenExpiresAt ? `${tokenExpiresAt}T00:00:00Z` : null,
      }),
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });

  const setCredentials = useMutation({
    mutationFn: () =>
      api.put<ChannelOut>(`/api/admin/channels/${channel.id}/credentials`, {
        credentials: secret,
      }),
    onSuccess: () => {
      setSecret("");
      invalidate();
    },
  });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
      <div
        role="dialog"
        aria-label={`Sửa kênh ${channel.name}`}
        className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl"
      >
        <h2 className="text-base font-semibold text-slate-900">
          {channelTypeLabel(channel.type)} · {channel.name}
        </h2>

        <div className="mt-4 space-y-3">
          <TextField label="Tên hiển thị" value={name} onChange={setName} />
          <TextField
            label="ID bên nhà cung cấp"
            value={externalId}
            onChange={setExternalId}
            hint="Page ID, OA ID… tuỳ nền tảng. Để trống nếu không có."
          />

          {canEditCredentials && (
            <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
              <TextField
                label="Khoá bí mật"
                type="password"
                value={secret}
                onChange={setSecret}
                placeholder={
                  channel.has_credentials
                    ? `Đang đặt: ${channel.credentials_hint}`
                    : "Chưa đặt khoá nào"
                }
                hint="Để trống thì giữ nguyên khoá cũ. Hệ thống không bao giờ hiển thị lại khoá đã lưu."
              />
              <div className="mt-2">
                <Button
                  disabled={setCredentials.isPending || secret.trim() === ""}
                  onClick={() => setCredentials.mutate()}
                >
                  Lưu khoá
                </Button>
                {setCredentials.isSuccess && (
                  <span className="ml-2 text-xs text-emerald-700">Đã lưu khoá mới.</span>
                )}
              </div>
              <div className="mt-3">
                <TextField
                  label="Token hết hạn ngày"
                  type="date"
                  value={tokenExpiresAt}
                  onChange={setTokenExpiresAt}
                  hint="Ghi lại lúc cấp token. Hệ thống sẽ cảnh báo trước khi hết hạn."
                />
              </div>
            </div>
          )}

          {canEditCredentials && (
            <ChannelConnectionPanel channel={channel} timeZone={timeZone} />
          )}
        </div>

        {save.error && (
          <div className="mt-3">
            <Banner tone="error">{save.error.message}</Banner>
          </div>
        )}
        {setCredentials.error && (
          <div className="mt-3">
            <Banner tone="error">{setCredentials.error.message}</Banner>
          </div>
        )}

        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={onClose}>Đóng</Button>
          <Button
            variant="primary"
            disabled={save.isPending || name.trim() === ""}
            onClick={() => save.mutate()}
          >
            Lưu
          </Button>
        </div>
      </div>
    </div>
  );
}
