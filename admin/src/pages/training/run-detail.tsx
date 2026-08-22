/**
 * One run: what each assertion decided, then the transcript that produced it.
 *
 * Assertions first. The transcript is the evidence, but the verdict is what an
 * operator came here for — and a failing check with its `detail` line ("số tiền
 * không có trong kho: [990000]") usually answers the question without reading a
 * word of the conversation.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { DetailDrawer } from "../../components/detail-drawer";
import { Badge, Banner, Button, StatTile } from "../../components/ui-primitives";
import { api } from "../../lib/api-client";
import { formatNumber, formatVnd } from "../../lib/format";
import { queryKeys, queryScopes } from "../../lib/query-keys";
import type { AssertionResult, ScenarioRunDetail, TranscriptTurn } from "../../lib/types";
import { runStatusBadge } from "./runs-panel";

function AssertionRow({ result }: { result: AssertionResult }) {
  return (
    <li className="flex flex-wrap items-baseline gap-2 border-b border-slate-100 py-2 last:border-0">
      {result.passed ? <Badge tone="green">đạt</Badge> : <Badge tone="rose">trượt</Badge>}
      <code className="text-xs text-slate-700">{result.type}</code>
      {result.soft && <Badge tone="amber">chấm mềm</Badge>}
      <span className="text-sm text-slate-600">{result.detail}</span>
    </li>
  );
}

function TurnBubble({ turn }: { turn: TranscriptTurn }) {
  const isBot = turn.role === "bot";
  return (
    <div className={`flex ${isBot ? "justify-start" : "justify-end"}`}>
      <div
        className={`max-w-[85%] rounded-lg px-3 py-2 text-sm ${
          isBot ? "bg-slate-100 text-slate-800" : "bg-teal-700 text-white"
        }`}
      >
        <div className="whitespace-pre-wrap">{turn.text || "—"}</div>
        {turn.tool_calls.length > 0 && (
          <div className="mt-1 flex flex-wrap gap-1">
            {turn.tool_calls.map((call, index) => (
              <span
                key={index}
                className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[11px] text-slate-700"
              >
                {call.tool}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function RunDetail({ runId, onClose }: { runId: number; onClose: () => void }) {
  const queryClient = useQueryClient();

  const run = useQuery({
    queryKey: queryKeys.scenarioRun(runId),
    queryFn: () => api.get<ScenarioRunDetail>(`/api/admin/training/runs/${runId}`),
  });

  const rerun = useMutation({
    mutationFn: (scenarioId: number) =>
      api.post("/api/admin/training/runs", { scenario_ids: [scenarioId] }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryScopes.training });
      onClose();
    },
  });

  const data = run.data;

  return (
    <DetailDrawer
      open
      title={data?.scenario_name ?? "Lần chạy"}
      subtitle={data ? <>{runStatusBadge(data.status)}</> : "Đang tải…"}
      actions={
        data && (
          <Button
            variant="primary"
            disabled={rerun.isPending}
            onClick={() => rerun.mutate(data.scenario_id)}
          >
            Chạy lại
          </Button>
        )
      }
      onClose={onClose}
    >
      {data && (
        <div className="space-y-4 px-5 py-4">
          {rerun.error && <Banner tone="error">{rerun.error.message}</Banner>}
          {data.error_message && <Banner tone="warning">{data.error_message}</Banner>}

          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatTile label="Lượt" value={formatNumber(data.turns)} />
            <StatTile
              label="Token"
              value={formatNumber(data.tokens_in + data.tokens_out)}
              hint={`${formatNumber(data.tokens_in)} vào / ${formatNumber(data.tokens_out)} ra`}
            />
            <StatTile label="Chi phí" value={formatVnd(data.cost_vnd)} hint="theo sổ llm_usage" />
            <StatTile
              label="Assertion"
              value={`${data.pass_count} / ${data.pass_count + data.fail_count}`}
            />
          </div>

          <section>
            <h3 className="mb-1 text-sm font-semibold text-slate-800">Kết quả assertion</h3>
            {data.assertion_results.length === 0 ? (
              <Banner tone="warning">
                Kịch bản này không có assertion nào — nó không kiểm tra được điều gì.
              </Banner>
            ) : (
              <ul>
                {data.assertion_results.map((result, index) => (
                  <AssertionRow key={index} result={result} />
                ))}
              </ul>
            )}
          </section>

          <section className="space-y-2">
            <h3 className="text-sm font-semibold text-slate-800">Hội thoại giả lập</h3>
            {data.transcript.map((turn, index) => (
              <TurnBubble key={index} turn={turn} />
            ))}
          </section>
        </div>
      )}
    </DetailDrawer>
  );
}
