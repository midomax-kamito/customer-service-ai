/**
 * "Does the draft still pass the scenarios the live version passes?"
 *
 * This is the answer to the oldest problem with this bot: someone edits the
 * prompt, it reads better, and something that used to work quietly stops. The
 * card compares the latest run of each scenario on the draft against the latest
 * on the published version, and names anything that went from đạt to trượt.
 *
 * Deliberately advisory. Scenarios do not know everything, and blocking the
 * publish would eventually be routed around — so the warning is loud and the
 * decision stays with the person.
 */

import { useQuery } from "@tanstack/react-query";

import { Badge, Banner, Card } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { queryKeys } from "../../lib/query-keys";
import type { PublishCheck, RunStatus } from "../../lib/types";

const LABEL: Record<RunStatus, string> = {
  running: "đang chạy",
  passed: "đạt",
  failed: "trượt",
  error: "lỗi",
  aborted_budget: "dừng vì trần",
};

function statusCell(status: RunStatus | null) {
  if (!status) return <span className="text-slate-400">chưa chạy</span>;
  const tone = status === "passed" ? "green" : status === "failed" ? "rose" : "amber";
  return <Badge tone={tone}>{LABEL[status]}</Badge>;
}

export function usePublishCheck(draftId: number | null) {
  return useQuery({
    queryKey: queryKeys.publishCheck(draftId),
    queryFn: () =>
      api.get<PublishCheck>(`/api/admin/training/publish-check?draft_version_id=${draftId}`),
    enabled: draftId !== null,
  });
}

export function ScenarioCheckPanel({ check }: { check: PublishCheck | undefined }) {
  if (!check) return null;

  return (
    <Card
      title="Kịch bản: draft so với bản đang chạy"
      actions={
        <span className="text-sm text-slate-500">
          draft {check.draft_pass} đạt / {check.draft_fail} trượt · đang chạy{" "}
          {check.published_pass} đạt / {check.published_fail} trượt
        </span>
      }
    >
      {!check.draft_has_runs && (
        <Banner tone="warning">
          Draft này chưa được chạy kịch bản lần nào, nên không có gì để so sánh. Chạy bộ kịch bản ở
          màn Huấn luyện trước khi publish thay đổi lớn.
        </Banner>
      )}

      {check.regressions.length > 0 && (
        <div className="mb-3">
          <Banner tone="error">
            {check.regressions.length} kịch bản đang đạt trên bản chạy thật nhưng TRƯỢT trên draft:{" "}
            {check.regressions.map((row) => row.scenario_name).join(", ")}.
          </Banner>
        </div>
      )}

      {check.items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-left text-slate-600">
                <th className="px-3 py-2 font-medium">Kịch bản</th>
                <th className="px-3 py-2 font-medium">Bản đang chạy</th>
                <th className="px-3 py-2 font-medium">Draft</th>
              </tr>
            </thead>
            <tbody>
              {check.items.map((row) => (
                <tr
                  key={row.scenario_id}
                  className={`border-b border-slate-100 ${row.regressed ? "bg-rose-50" : ""}`}
                >
                  <td className="px-3 py-2">
                    {row.scenario_name}
                    {row.improved && (
                      <span className="ml-2">
                        <Badge tone="green">tốt lên</Badge>
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">{statusCell(row.published_status)}</td>
                  <td className="px-3 py-2">{statusCell(row.draft_status)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
