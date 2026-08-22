/**
 * The scenario list, and the button that spends money.
 *
 * "Chạy" opens a confirmation that states the ceiling the run will obey, in
 * tokens and in VND, because those are the numbers that decide whether pressing
 * it is reasonable. A dialog that only asks "bạn có chắc không?" teaches people
 * to click through.
 *
 * The ceiling is read from the PUBLISHED config, not from the response of a
 * previous run — otherwise the first and riskiest press of the button is the one
 * that shows "0 token / 0đ". And it is a PER-SCENARIO ceiling, so the dialog
 * multiplies by the number of scenarios about to run: that product is the number
 * the operator is actually authorising.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "../../components/confirm-dialog";
import { DataTable, type Column } from "../../components/data-table";
import { PaginationBar } from "../../components/pagination-bar";
import { Badge, Banner, Button, Card } from "../../components/ui-primitives";
import { api, query } from "../../lib/api-client";
import { formatNumber, formatVnd } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { AssertionTypeInfo, Page, RunAccepted, Scenario } from "../../lib/types";
import { ScenarioEditor } from "./scenario-editor";

/** Only the slice of `AgentConfig` this screen reads; the payload is much larger. */
type TrainingBudget = {
  training: { scenario_budget_tokens: number; scenario_budget_vnd: number };
};

function columns(onDelete: (row: Scenario) => void): Column<Scenario>[] {
  return [
    { key: "name", header: "Kịch bản", sortable: true, render: (row) => row.name },
    {
      key: "description",
      header: "Bắt lỗi gì",
      render: (row) => <span className="text-slate-600">{row.description || "—"}</span>,
    },
    {
      key: "assertions",
      header: "Assertion",
      align: "right",
      render: (row) =>
        row.assertions.length === 0 ? (
          <Badge tone="amber">không kiểm gì</Badge>
        ) : (
          formatNumber(row.assertions.length)
        ),
    },
    { key: "max_turns", header: "Lượt", align: "right", render: (row) => row.max_turns },
    {
      key: "is_active",
      header: "Trạng thái",
      sortable: true,
      render: (row) =>
        row.is_active ? <Badge tone="green">đang dùng</Badge> : <Badge>tạm tắt</Badge>,
    },
    {
      key: "actions",
      header: "",
      align: "right",
      render: (row) => (
        <Button variant="danger" onClick={() => onDelete(row)}>
          Xoá
        </Button>
      ),
    },
  ];
}

export function ScenariosPanel() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [sort, setSort] = useState("id");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Scenario | null | undefined>(undefined);
  const [pendingDelete, setPendingDelete] = useState<Scenario | null>(null);
  const [confirmRun, setConfirmRun] = useState(false);

  const scenarios = useQuery({
    queryKey: queryKeys.scenarios({ page, size, sort, search }),
    queryFn: () =>
      api.get<Page<Scenario>>(
        `/api/admin/training/scenarios${query({ page, size, sort, q: search })}`,
      ),
  });

  // Only the active scenarios are queued when nothing is selected, so this is
  // the count the estimate multiplies by.
  const activeCount = useQuery({
    queryKey: queryKeys.scenarios({ activeOnly: true }),
    queryFn: () =>
      api.get<Page<Scenario>>(`/api/admin/training/scenarios${query({ size: 1, is_active: true })}`),
  });

  const activeConfig = useQuery({
    queryKey: queryKeys.configActive,
    queryFn: () => api.get<TrainingBudget>("/api/admin/config/active"),
  });

  const types = useQuery({
    queryKey: queryKeys.assertionTypes,
    queryFn: () => api.get<AssertionTypeInfo[]>("/api/admin/training/assertion-types"),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryScopes.training });
  };

  const seed = useMutation({
    mutationFn: () => api.post<{ added: number }>("/api/admin/training/scenarios/seed"),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/admin/training/scenarios/${id}`),
    onSuccess: invalidate,
  });

  const startRun = useMutation({
    mutationFn: () =>
      api.post<RunAccepted>("/api/admin/training/runs", { scenario_ids: [] }),
    onSuccess: invalidate,
  });

  const scenarioCount = activeCount.data?.total ?? 0;
  const budgetTokens = activeConfig.data?.training.scenario_budget_tokens ?? 0;
  const budgetVnd = activeConfig.data?.training.scenario_budget_vnd ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          placeholder="Tìm theo tên…"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setPage(1);
          }}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button onClick={() => seed.mutate()} disabled={seed.isPending}>
            Nạp kịch bản mẫu
          </Button>
          <Button onClick={() => setEditing(null)}>Kịch bản mới</Button>
          <Button variant="primary" onClick={() => setConfirmRun(true)}>
            Chạy toàn bộ
          </Button>
        </div>
      </div>

      {remove.error && <Banner tone="error">{remove.error.message}</Banner>}
      {startRun.error && <Banner tone="error">{startRun.error.message}</Banner>}
      {seed.isSuccess && (
        <Banner tone="info">
          Đã thêm {seed.data.added} kịch bản mẫu. Kịch bản trùng tên được giữ nguyên.
        </Banner>
      )}
      {startRun.isSuccess && (
        <Banner tone="info">
          Đã xếp hàng {startRun.data.scenario_count} kịch bản. Mở tab “Lần chạy” để theo dõi.
        </Banner>
      )}

      {editing !== undefined && (
        <ScenarioEditor
          scenario={editing}
          types={types.data ?? []}
          onClose={() => setEditing(undefined)}
        />
      )}

      <Card>
        <DataTable
          columns={columns(setPendingDelete)}
          rows={scenarios.data?.items ?? []}
          rowKey={(row) => row.id}
          sort={sort}
          onSortChange={setSort}
          loading={scenarios.isLoading}
          onRowClick={(row) => setEditing(row)}
          emptyText="Chưa có kịch bản nào"
        />
        <PaginationBar
          page={page}
          size={size}
          total={scenarios.data?.total ?? 0}
          onPageChange={setPage}
          onSizeChange={setSize}
        />
      </Card>

      <ConfirmDialog
        open={confirmRun}
        title="Chạy toàn bộ kịch bản đang bật?"
        busy={startRun.isPending}
        confirmLabel="Chạy"
        detail={
          <>
            Sắp chạy <strong>{formatNumber(scenarioCount)} kịch bản</strong> đang bật. Mỗi lượt tốn
            hai lần gọi model thật.
            <br />
            Mỗi kịch bản dừng khi chạm trần <strong>{formatNumber(budgetTokens)} token</strong> hoặc{" "}
            <strong>{formatVnd(budgetVnd)}</strong>, nên tối đa cả đợt là{" "}
            <strong>{formatNumber(budgetTokens * scenarioCount)} token</strong> ≈{" "}
            <strong>{formatVnd(budgetVnd * scenarioCount)}</strong>. Đây là TRẦN, không phải dự
            báo — đổi ở mục <code>training</code> trong màn Cấu hình.
          </>
        }
        onCancel={() => setConfirmRun(false)}
        onConfirm={async () => {
          await startRun.mutateAsync();
          setConfirmRun(false);
        }}
      />

      <ConfirmDialog
        open={pendingDelete !== null}
        title={`Xoá kịch bản “${pendingDelete?.name}”?`}
        destructive
        busy={remove.isPending}
        confirmLabel="Xoá"
        detail="Toàn bộ lịch sử chạy của kịch bản này cũng bị xoá theo."
        onCancel={() => setPendingDelete(null)}
        onConfirm={async () => {
          if (pendingDelete) await remove.mutateAsync(pendingDelete.id);
          setPendingDelete(null);
        }}
      />
    </div>
  );
}
