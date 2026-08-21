/**
 * The last few sync runs.
 *
 * Sync and re-embed are both fire-and-forget: the API returns 202 and a task id,
 * and THIS panel is where the outcome shows up. So it polls while a run is still
 * `running` — otherwise the operator clicks "Đồng bộ ngay", sees nothing change,
 * and clicks again.
 */

import { useQuery } from "@tanstack/react-query";

import { Badge, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime, formatNumber } from "../../lib/format";
import { queryKeys } from "../../lib/query-keys";
import { syncStatus } from "../../lib/status-labels";
import type { Page, SyncLog } from "../../lib/types";

const POLL_MS = 5000;
const RECENT = 10;

export function SyncLogPanel({ timeZone }: { timeZone: string }) {
  const logs = useQuery({
    queryKey: queryKeys.syncLogs(1, RECENT),
    queryFn: () => api.get<Page<SyncLog>>(`/api/admin/catalog/sync-logs${query({ page: 1, size: RECENT })}`),
    refetchInterval: (q) =>
      q.state.data?.items.some((log) => log.status === "running") ? POLL_MS : false,
  });

  return (
    <Card title="Lần đồng bộ gần đây">
      {logs.isLoading && <p className="text-sm text-slate-500">Đang tải…</p>}
      {!logs.isLoading && (logs.data?.items.length ?? 0) === 0 && (
        <p className="text-sm text-slate-500">Chưa có lần đồng bộ nào.</p>
      )}

      <ul className="space-y-2">
        {logs.data?.items.map((log) => {
          const { label, tone } = syncStatus(log.status);
          return (
            <li key={log.id} className="rounded-md border border-slate-200 px-3 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={tone}>{label}</Badge>
                <span className="font-medium">{log.mode}</span>
                <span className="text-slate-500">{log.triggered_by}</span>
                <span className="ml-auto text-slate-500">
                  {formatDateTime(log.started_at, timeZone)}
                </span>
              </div>
              <div className="mt-1 text-xs text-slate-600">
                {formatNumber(log.product_count)} sản phẩm · {formatNumber(log.variant_count)} phiên
                bản · {formatNumber(log.deactivated_count)} ngừng bán ·{" "}
                {formatNumber(log.api_call_count)} lượt gọi API
                {log.error_count > 0 && ` · ${formatNumber(log.error_count)} lỗi`}
              </div>
              {log.error_message && (
                <p className="mt-1 text-xs text-rose-700">{log.error_message}</p>
              )}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
