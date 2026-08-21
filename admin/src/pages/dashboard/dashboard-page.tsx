/**
 * Tokens, cost and outcomes for a date range.
 *
 * Every number on this page is computed by Postgres and arrives ready to
 * display — including the handoff rate and the VND conversion. The SPA holds no
 * exchange rate and no thresholds, which is the rule this screen is most
 * tempted to break.
 *
 * C2: preview and scenario traffic is excluded by the query itself, so "chi phí"
 * here means what real customers cost. The note under the tiles says so, because
 * a number whose scope is invisible gets misread.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Banner, Card, StatTile } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatNumber, formatPercent, formatVnd, isoDaysAgo, todayIso } from "../../lib/format";
import { queryKeys } from "../../lib/query-keys";
import type { DashboardSummary, UsageResponse } from "../../lib/types";
import { UsageChart } from "./usage-chart";

const GROUPINGS = [
  { key: "day", label: "Theo ngày" },
  { key: "channel", label: "Theo kênh" },
  { key: "purpose", label: "Theo mục đích" },
] as const;

export function DashboardPage() {
  const [from, setFrom] = useState(isoDaysAgo(6));
  const [to, setTo] = useState(todayIso());
  const [groupBy, setGroupBy] = useState<string>("day");

  const usage = useQuery({
    queryKey: queryKeys.dashboardUsage(from, to, groupBy),
    queryFn: () =>
      api.get<UsageResponse>(`/api/admin/dashboard/usage${query({ from, to, group_by: groupBy })}`),
  });

  const summary = useQuery({
    queryKey: queryKeys.dashboardSummary(from, to),
    queryFn: () => api.get<DashboardSummary>(`/api/admin/dashboard/summary${query({ from, to })}`),
  });

  const error = usage.error ?? summary.error;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">Từ ngày</span>
          <input
            type="date"
            value={from}
            max={to}
            onChange={(event) => setFrom(event.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5"
          />
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">Đến ngày</span>
          <input
            type="date"
            value={to}
            min={from}
            onChange={(event) => setTo(event.target.value)}
            className="rounded-md border border-slate-300 px-3 py-1.5"
          />
        </label>

        <div className="flex gap-1 rounded-md border border-slate-300 p-1">
          {GROUPINGS.map((option) => (
            <button
              key={option.key}
              type="button"
              onClick={() => setGroupBy(option.key)}
              className={`rounded px-3 py-1 text-sm ${
                groupBy === option.key ? "bg-teal-700 text-white" : "text-slate-700"
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      {error && <Banner tone="error">{error.message}</Banner>}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Chi phí LLM"
          value={formatVnd(usage.data?.total_cost_vnd ?? 0)}
          hint={`${formatNumber(usage.data?.total_tokens_in)} token vào / ${formatNumber(
            usage.data?.total_tokens_out,
          )} ra`}
        />
        <StatTile
          label="Hội thoại"
          value={formatNumber(summary.data?.conversations)}
          hint={`Chuyển người thật ${formatPercent(summary.data?.handoff_rate ?? 0)}`}
        />
        <StatTile
          label="Đơn hàng"
          value={formatNumber(summary.data?.orders)}
          hint={`${formatNumber(summary.data?.paid_orders)} đơn đã thanh toán`}
        />
        <StatTile
          label="Doanh số đã thu"
          value={formatVnd(summary.data?.revenue_vnd ?? 0)}
          hint={summary.data ? `Múi giờ ${summary.data.timezone}` : undefined}
        />
      </div>

      <Banner tone="info">
        Số liệu chỉ tính khách thật. Hội thoại preview/scenario và đơn thử nghiệm đã bị loại ngay từ
        truy vấn, nên chi phí ở đây là chi phí phục vụ khách.
      </Banner>

      <Card title="Chi phí theo khoảng đã chọn">
        {usage.isLoading ? (
          <p className="text-sm text-slate-500">Đang tải…</p>
        ) : (
          <UsageChart items={usage.data?.items ?? []} />
        )}
      </Card>

      <Card title="Chi tiết">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-slate-600">
                <th className="px-3 py-2 font-medium">Nhóm</th>
                <th className="px-3 py-2 text-right font-medium">Token vào</th>
                <th className="px-3 py-2 text-right font-medium">Token ra</th>
                <th className="px-3 py-2 text-right font-medium">Lượt gọi</th>
                <th className="px-3 py-2 text-right font-medium">Chi phí</th>
              </tr>
            </thead>
            <tbody>
              {(usage.data?.items ?? []).map((bucket) => (
                <tr key={bucket.label} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2">{bucket.label}</td>
                  <td className="px-3 py-2 text-right">{formatNumber(bucket.tokens_in)}</td>
                  <td className="px-3 py-2 text-right">{formatNumber(bucket.tokens_out)}</td>
                  <td className="px-3 py-2 text-right">{formatNumber(bucket.calls)}</td>
                  <td className="px-3 py-2 text-right">{formatVnd(bucket.cost_vnd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
