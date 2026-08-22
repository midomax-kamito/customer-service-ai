/**
 * Sidebar, header, and the "who am I" query every screen depends on.
 *
 * The menu hides items an `editor` cannot use. That is a courtesy, NOT a
 * control: every admin-only endpoint checks the role again in Python
 * (`RequireAdmin`), because a hidden link is one devtools inspection away from
 * being visible.
 */

import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, useNavigate } from "react-router-dom";

import { api } from "../lib/api-client";
import { queryKeys } from "../lib/query-keys";
import type { CurrentUser } from "../lib/types";
import { Button } from "./ui-primitives";

type NavItem = { to: string; label: string; adminOnly?: boolean };

// Paths are relative to the router basename (`/admin`), never absolute URLs.
const NAV: NavItem[] = [
  { to: "/", label: "Tổng quan" },
  { to: "/conversations", label: "Hội thoại" },
  { to: "/orders", label: "Đơn hàng" },
  { to: "/payments", label: "Đối soát" },
  { to: "/catalog", label: "Sản phẩm" },
  { to: "/knowledge-base", label: "Kho kiến thức" },
  { to: "/config", label: "Cấu hình" },
  { to: "/preview", label: "Xem trước" },
  { to: "/training", label: "Huấn luyện" },
  { to: "/channels", label: "Kênh" },
  { to: "/users", label: "Người dùng", adminOnly: true },
];

export function AppShell() {
  const navigate = useNavigate();
  const { data: user, isLoading } = useQuery({
    queryKey: queryKeys.me,
    queryFn: () => api.get<CurrentUser>("/api/admin/auth/me"),
    // Losing the session is handled by the api client's 401 redirect; retrying
    // here would just fire three more doomed requests before that happens.
    retry: false,
  });

  async function logout() {
    await api.post("/api/admin/auth/logout");
    navigate("/login", { replace: true });
  }

  if (isLoading) {
    return <div className="p-8 text-slate-500">Đang tải…</div>;
  }

  // Hiding an admin-only item is a courtesy, not a control — `RequireAdmin` in
  // Python is what actually refuses the request.
  const visibleNav = NAV.filter((item) => !item.adminOnly || user?.role === "admin");

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <aside className="hidden w-56 shrink-0 border-r border-slate-200 bg-white p-4 md:block">
        <div className="mb-6 text-sm font-semibold uppercase tracking-wide text-slate-500">
          AI Sales Agent
        </div>
        <nav className="space-y-1">
          {visibleNav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `block rounded-md px-3 py-2 text-sm ${
                  isActive ? "bg-teal-50 font-medium text-teal-800" : "text-slate-700 hover:bg-slate-100"
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-5 py-3">
          <div className="flex gap-3 md:hidden">
            {visibleNav.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.to === "/"} className="text-sm">
                {item.label}
              </NavLink>
            ))}
          </div>
          <div className="ml-auto flex items-center gap-3 text-sm text-slate-600">
            <span>
              {user?.full_name || user?.email} · {user?.role}
            </span>
            <Button onClick={() => void logout()}>Đăng xuất</Button>
          </div>
        </header>

        <main className="min-w-0 flex-1 p-5">
          <Outlet context={user} />
        </main>
      </div>
    </div>
  );
}
