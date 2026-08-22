/**
 * Route table. Everything under `/admin` except the login screen sits inside
 * `AppShell`, which is also what loads `/me` — so a route only renders once we
 * know who is looking at it.
 *
 * `basename` matches the mount point (`/admin`), so `SpaFiles` in
 * `src/admin_static.py` can hand any deep link back to `index.html` and the
 * router resolves it.
 *
 * Every path INSIDE the router is relative to that basename — `/config`, not
 * `/admin/config`. Writing the mount point again produces `/admin/admin/config`,
 * which falls through to the catch-all and renders a blank page under a working
 * sidebar. Found in the browser on 2026-08-21; the only place `/admin/...` is
 * spelled in full is `api-client.ts`, which does a full-page `location.assign`
 * and therefore needs the real URL.
 */

import { createBrowserRouter, Navigate } from "react-router-dom";

import { AppShell } from "./components/app-shell";
import { CatalogPage } from "./pages/catalog/catalog-page";
import { ChannelsPage } from "./pages/channels/channels-page";
import { ConfigPage } from "./pages/config/config-page";
import { ConversationsPage } from "./pages/conversations/conversations-page";
import { DashboardPage } from "./pages/dashboard/dashboard-page";
import { KnowledgeBasePage } from "./pages/knowledge-base/knowledge-base-page";
import { LoginPage } from "./pages/login/login-page";
import { OrdersPage } from "./pages/orders/orders-page";
import { PaymentsPage } from "./pages/payments/payments-page";
import { PreviewPage } from "./pages/preview/preview-page";
import { TrainingPage } from "./pages/training/training-page";
import { UsersPage } from "./pages/users/users-page";

export const router = createBrowserRouter(
  [
    { path: "/login", element: <LoginPage /> },
    {
      path: "/",
      element: <AppShell />,
      children: [
        { index: true, element: <DashboardPage /> },
        { path: "config", element: <ConfigPage /> },
        { path: "preview", element: <PreviewPage /> },
        { path: "training", element: <TrainingPage /> },
        { path: "knowledge-base", element: <KnowledgeBasePage /> },
        { path: "conversations", element: <ConversationsPage /> },
        { path: "orders", element: <OrdersPage /> },
        { path: "payments", element: <PaymentsPage /> },
        { path: "catalog", element: <CatalogPage /> },
        { path: "channels", element: <ChannelsPage /> },
        { path: "users", element: <UsersPage /> },
        { path: "*", element: <Navigate to="/" replace /> },
      ],
    },
  ],
  { basename: "/admin" },
);
