/**
 * Every scenario run, newest first, with what it cost.
 *
 * The list polls while anything is still `running`, and stops the moment nothing
 * is — a batch takes minutes, and an operator watching a spinner that never
 * updates assumes it broke.
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { DataTable, type Column } from "../../components/data-table";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatDateTime, formatNumber, formatVnd } from "../../lib/format";
import { queryKeys } from "../../lib/query-keys";
import type { Page, RunStatus, ScenarioRun } from "../../lib/types";
import { RunDetail } from "./run-detail";

const DISPLAY_TZ = "Asia/Ho_Chi_Minh";
const POLL_MS = 4000;

const STATUS_TONE: Record<RunStatus, "slate" | "green" | "amber" | "rose" | "sky"> = {
  running: "sky",
  passed: "green",
  failed: "rose",
  error: "rose",
  // Not a failure: the scenario simply did not finish inside its allowance.
  aborted_budget: "amber",
};

const STATUS_LABEL: Record<RunStatus, string> = {
  running: "đang chạy",
  passed: "đạt",
  failed: "trượt",
  error: "lỗi",
  aborted_budget: "dừng vì trần chi phí",
};

export function runStatusBadge(status: RunStatus | null) {
  if (!status) return <span className="text-slate-400">chưa chạy</span>;
  return <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>;
}

const COLUMNS: Column<ScenarioRun>[] = [
  { key: "scenario", header: "Kịch bản", render: (row) => row.scenario_name },
  { key: "status", header: "Kết quả", sortable: true, render: (row) => runStatusBadge(row.status) },
  {
    key: "assertions",
    header: "Đạt / trượt",
    align: "right",
    render: (row) => `${row.pass_count} / ${row.fail_count}`,
  },
  { key: "turns", header: "Lượt", align: "right", render: (row) => row.turns },
  {
    key: "tokens",
    header: "Token",
    align: "right",
    render: (row) => formatNumber(row.tokens_in + row.tokens_out),
  },
  { key: "cost_vnd", header: "Chi phí", align: "right", sortable: true, render: (row) => formatVnd(row.cost_vnd) },
  {
    key: "started_at",
    header: "Bắt đầu",
    sortable: true,
    render: (row) => formatDateTime(row.started_at, DISPLAY_TZ),
  },
];

export function RunsPanel() {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [sort, setSort] = useState("-started_at");
  const [openRun, setOpenRun] = useState<number | null>(null);

  const runs = useQuery({
    queryKey: queryKeys.scenarioRuns({ page, size, sort }),
    queryFn: () => api.get<Page<ScenarioRun>>(`/api/admin/training/runs${query({ page, size, sort })}`),
    // Poll only while something is actually in flight.
    refetchInterval: (result) =>
      result.state.data?.items.some((row) => row.status === "running") ? POLL_MS : false,
  });

  const spent = (runs.data?.items ?? []).reduce((total, row) => total + row.cost_vnd, 0);

  return (
    <div className="space-y-4">
      <Card
        title="Lần chạy"
        actions={
          <span className="text-sm text-slate-500">
            Trang này: {formatVnd(spent)} · {formatNumber(runs.data?.total ?? 0)} lần chạy
          </span>
        }
      >
        <DataTable
          columns={COLUMNS}
          rows={runs.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={sort}
          onSortChange={setSort}
          loading={runs.isLoading}
          onRowClick={(row) => setOpenRun(row.id)}
          emptyText="Chưa có lần chạy nào"
        />
        <PaginationBar
          page={page}
          size={size}
          total={runs.data?.total ?? 0}
          onPageChange={setPage}
          onSizeChange={setSize}
        />
      </Card>

      {openRun !== null && <RunDetail runId={openRun} onClose={() => setOpenRun(null)} />}
    </div>
  );
}
