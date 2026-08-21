/**
 * The preview chat. Streams from `/api/internal/chat` against a draft version.
 *
 * What it shows beyond the reply: which tools the turn called, and what the turn
 * cost in tokens and VND. Both come from the backend's `done` event — the panel
 * computes neither. That is the whole point of putting cost on the event: an
 * operator tuning a prompt can watch the price of a turn change as they edit,
 * instead of finding out at the end of the month.
 */

import { useRef, useState } from "react";

import { formatNumber, formatVnd } from "../lib/format";
import { streamChat, type ChatDone } from "../lib/sse-client";
import { Badge, Button } from "./ui-primitives";

type Turn = {
  role: "user" | "bot";
  text: string;
  tools?: string[];
  meta?: ChatDone;
};

type Props = {
  conversationId: string | null;
  configVersionId: number | null;
  disabledReason?: string;
};

export function ChatPanel({ conversationId, configVersionId, disabledReason }: Props) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);

  const scrollDown = () => {
    requestAnimationFrame(() => {
      if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
    });
  };

  async function send() {
    const text = draft.trim();
    if (!text || busy || !conversationId) return;

    setDraft("");
    setBusy(true);
    setTurns((previous) => [...previous, { role: "user", text }, { role: "bot", text: "", tools: [] }]);
    scrollDown();

    const patchLast = (patch: (turn: Turn) => Turn) =>
      setTurns((previous) => {
        const copy = [...previous];
        copy[copy.length - 1] = patch(copy[copy.length - 1]);
        return copy;
      });

    try {
      await streamChat(
        { conversation_id: conversationId, text, config_version_id: configVersionId },
        {
          onToken: (delta) => {
            patchLast((turn) => ({ ...turn, text: turn.text + delta }));
            scrollDown();
          },
          onTool: (tool) => patchLast((turn) => ({ ...turn, tools: [...(turn.tools ?? []), tool] })),
          onDone: (data) => patchLast((turn) => ({ ...turn, meta: data })),
          onError: (message) =>
            patchLast((turn) => ({ ...turn, text: turn.text || `⚠ ${message}` })),
        },
      );
    } finally {
      setBusy(false);
      scrollDown();
    }
  }

  return (
    <div className="flex h-full flex-col rounded-lg border border-slate-200 bg-white">
      <div ref={logRef} className="flex-1 space-y-3 overflow-y-auto p-4">
        {turns.length === 0 && (
          <p className="text-sm text-slate-500">
            Nhắn thử một câu để xem bot phản hồi theo draft đang mở. Hội thoại này là sandbox: không
            giữ tồn thật, không đẩy đơn sang Haravan, không tính vào dashboard.
          </p>
        )}

        {turns.map((turn, index) => (
          <div key={index} className={turn.role === "user" ? "text-right" : ""}>
            <div
              className={`inline-block max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${
                turn.role === "user" ? "bg-teal-700 text-white" : "bg-slate-100 text-slate-800"
              }`}
            >
              {turn.text || (busy && index === turns.length - 1 ? "…" : "")}
            </div>

            {turn.tools && turn.tools.length > 0 && (
              <div className="mt-1 flex flex-wrap gap-1">
                {turn.tools.map((tool, position) => (
                  <Badge key={`${tool}-${position}`}>⚙ {tool}</Badge>
                ))}
              </div>
            )}

            {turn.meta && (
              <div className="mt-1 text-xs text-slate-500">
                {formatNumber(turn.meta.tokens_in)} in / {formatNumber(turn.meta.tokens_out)} out ·{" "}
                {formatVnd(turn.meta.cost_vnd ?? 0)} · {formatNumber(turn.meta.latency_ms)} ms
                {turn.meta.order_code ? ` · đơn ${turn.meta.order_code}` : ""}
                {turn.meta.handoff ? " · đã chuyển người thật" : ""}
              </div>
            )}
          </div>
        ))}
      </div>

      <form
        className="flex gap-2 border-t border-slate-200 p-3"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <input
          className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm"
          placeholder={disabledReason ?? "Nhắn thử với bot…"}
          value={draft}
          disabled={!conversationId || busy}
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button type="submit" variant="primary" disabled={!conversationId || busy || !draft.trim()}>
          {busy ? "Đang trả lời…" : "Gửi"}
        </Button>
      </form>
    </div>
  );
}
