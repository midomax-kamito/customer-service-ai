/**
 * Login. The only screen outside `AppShell`.
 *
 * The session lands in an httpOnly cookie set by the backend — this component
 * never sees a token and stores nothing, so there is no credential in
 * `localStorage` for a script on this page to read.
 */

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { Banner, Button, TextField } from "../../components/ui-primitives";
import { ApiError, api } from "../../lib/api-client";

export function LoginPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const login = useMutation({
    mutationFn: () => api.post("/api/admin/auth/login", { email, password }),
    onSuccess: () => navigate("/", { replace: true }),
  });

  const message =
    login.error instanceof ApiError
      ? login.error.status === 429
        ? "Thử lại quá nhiều lần, chờ một phút rồi đăng nhập lại."
        : login.error.message
      : null;

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
      <form
        className="w-full max-w-sm space-y-4 rounded-lg border border-slate-200 bg-white p-6"
        onSubmit={(event) => {
          event.preventDefault();
          login.mutate();
        }}
      >
        <h1 className="text-lg font-semibold text-slate-900">Đăng nhập quản trị</h1>

        {message && <Banner tone="error">{message}</Banner>}

        <TextField label="Email" type="email" value={email} onChange={setEmail} />
        <TextField label="Mật khẩu" type="password" value={password} onChange={setPassword} />

        <Button type="submit" variant="primary" disabled={login.isPending || !email || !password}>
          {login.isPending ? "Đang đăng nhập…" : "Đăng nhập"}
        </Button>
      </form>
    </div>
  );
}
