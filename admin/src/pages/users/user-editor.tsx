/**
 * Create a user, or edit the one already there.
 *
 * Email is editable on creation only. It is the login identity and the name
 * every rating and audit row reads back as "who did this"; changing it quietly
 * rewrites history, so a wrong email is a new account plus a deactivation.
 *
 * The refusals this form can hit — self-demotion, demoting the last active admin
 * — come back from the server as 409s and are shown as-is. Nothing here
 * pre-empts them: the server is the only thing that knows how many active
 * admins are left at the moment of the click.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Banner, Button, TextField } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { queryScopes } from "../../lib/query-keys";
import type { Role, UserSummary } from "../../lib/types";

type Props = { user: UserSummary | null; onClose: () => void };

export function UserEditor({ user, onClose }: Props) {
  const queryClient = useQueryClient();
  const isNew = user === null;
  const [email, setEmail] = useState(user?.email ?? "");
  const [fullName, setFullName] = useState(user?.full_name ?? "");
  const [role, setRole] = useState<Role>(user?.role ?? "editor");
  const [password, setPassword] = useState("");

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.users });
  };

  const create = useMutation({
    mutationFn: () =>
      api.post("/api/admin/users", {
        email: email.trim(),
        password,
        full_name: fullName.trim() || null,
        role,
      }),
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });

  const update = useMutation({
    mutationFn: () =>
      api.put(`/api/admin/users/${user?.id}`, { full_name: fullName.trim() || null, role }),
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });

  const resetPassword = useMutation({
    mutationFn: () => api.post(`/api/admin/users/${user?.id}/password`, { password }),
    onSuccess: () => setPassword(""),
  });

  const error = create.error ?? update.error ?? resetPassword.error;
  const busy = create.isPending || update.isPending || resetPassword.isPending;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
      <div
        role="dialog"
        aria-label={isNew ? "Thêm người dùng" : `Sửa ${user?.email}`}
        className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl"
      >
        <h2 className="text-base font-semibold text-slate-900">
          {isNew ? "Thêm người dùng" : user?.email}
        </h2>

        <div className="mt-4 space-y-3">
          {isNew && <TextField label="Email" type="email" value={email} onChange={setEmail} />}
          <TextField label="Họ tên" value={fullName} onChange={setFullName} />

          <label className="block">
            <span className="mb-1 block text-sm font-medium text-slate-700">Vai trò</span>
            <select
              value={role}
              onChange={(event) => setRole(event.target.value as Role)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
            >
              <option value="editor">Biên tập — xem và sửa nội dung</option>
              <option value="admin">Quản trị — thêm cả cấu hình nhạy cảm và người dùng</option>
            </select>
          </label>

          <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
            <TextField
              label={isNew ? "Mật khẩu" : "Đặt lại mật khẩu"}
              type="password"
              value={password}
              onChange={setPassword}
              hint={
                isNew
                  ? "Độ dài tối thiểu lấy theo Cấu hình → Giới hạn."
                  : "Đặt lại xong, mọi phiên đăng nhập của người này bị thu hồi ngay."
              }
            />
            {!isNew && (
              <div className="mt-2">
                <Button
                  disabled={busy || password.trim() === ""}
                  onClick={() => resetPassword.mutate()}
                >
                  Đặt lại mật khẩu
                </Button>
                {resetPassword.isSuccess && (
                  <span className="ml-2 text-xs text-emerald-700">Đã đặt lại.</span>
                )}
              </div>
            )}
          </div>
        </div>

        {error && (
          <div className="mt-3">
            <Banner tone="error">{error.message}</Banner>
          </div>
        )}

        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={onClose}>Đóng</Button>
          <Button
            variant="primary"
            disabled={busy || (isNew && (email.trim() === "" || password === ""))}
            onClick={() => (isNew ? create.mutate() : update.mutate())}
          >
            {isNew ? "Tạo tài khoản" : "Lưu"}
          </Button>
        </div>
      </div>
    </div>
  );
}
