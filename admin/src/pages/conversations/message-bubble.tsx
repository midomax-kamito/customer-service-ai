/**
 * One turn of a transcript, plus the rating control Phase 06 is waiting for.
 *
 * Rating is deliberately three-state and NOT a toggle through neutral: the API
 * accepts only -1 or 1, and "chưa chấm" is the absence of a value. A control
 * that could send 0 would make "reviewed and fine" indistinguishable from "never
 * looked at", which is exactly the distinction the training loop needs.
 *
 * Only assistant messages get the control, because only they can be rated.
 *
 * "Sửa câu trả lời" (Phase 06) is the other half: typing what the bot SHOULD
 * have said rates the message down AND creates a few-shot example, in one
 * request. The example arrives switched OFF — arming it is a separate decision
 * made on the training screen, because an armed example shapes every future
 * reply on that topic.
 */

import { useState } from "react";

import { Badge, Button } from "../../components/ui-primitives";
import { formatDateTime, formatNumber } from "../../lib/format";
import type { MessageOut } from "../../lib/types";

const ROLE_STYLE: Record<string, { label: string; bubble: string }> = {
  user: { label: "Khách", bubble: "bg-white border-slate-200" },
  assistant: { label: "Bot", bubble: "bg-teal-50 border-teal-200" },
  tool: { label: "Công cụ", bubble: "bg-slate-50 border-slate-200" },
  system: { label: "Hệ thống", bubble: "bg-slate-50 border-slate-200" },
  note: { label: "Ghi chú", bubble: "bg-amber-50 border-amber-200" },
};

type Props = {
  message: MessageOut;
  timeZone: string;
  busy: boolean;
  onRate: (rating: 1 | -1, note: string) => Promise<void>;
  onCorrect: (corrected: string, note: string) => Promise<void>;
};

export function MessageBubble({ message, timeZone, busy, onRate, onCorrect }: Props) {
  const [noteOpen, setNoteOpen] = useState(false);
  const [note, setNote] = useState(message.rating_note ?? "");
  const [correctOpen, setCorrectOpen] = useState(false);
  const [corrected, setCorrected] = useState(message.corrected_content ?? "");
  const style = ROLE_STYLE[message.role] ?? ROLE_STYLE.system;
  const rateable = message.role === "assistant";

  async function rate(value: 1 | -1) {
    await onRate(value, note.trim());
    setNoteOpen(false);
  }

  async function correct() {
    await onCorrect(corrected.trim(), note.trim());
    setCorrectOpen(false);
  }

  return (
    <article className={`rounded-lg border px-3 py-2 ${style.bubble}`}>
      <header className="mb-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span className="font-medium text-slate-700">{style.label}</span>
        <span>{formatDateTime(message.created_at, timeZone)}</span>
        {message.model && <span className="font-mono">{message.model}</span>}
        {message.tokens_in !== null && (
          <span>
            {formatNumber(message.tokens_in)} vào / {formatNumber(message.tokens_out)} ra
          </span>
        )}
        {message.latency_ms !== null && <span>{formatNumber(message.latency_ms)}ms</span>}
      </header>

      <div className="whitespace-pre-wrap text-sm text-slate-800">{message.content || "—"}</div>

      {message.tool_calls != null && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-slate-500">Công cụ đã gọi</summary>
          <pre className="mt-1 overflow-x-auto rounded bg-slate-900/90 p-2 text-slate-100">
            {JSON.stringify(message.tool_calls, null, 2)}
          </pre>
        </details>
      )}

      {rateable && (
        <footer className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-200/70 pt-2">
          <Button
            variant={message.rating === 1 ? "primary" : "secondary"}
            disabled={busy}
            onClick={() => void rate(1)}
            title="Câu trả lời này tốt"
          >
            👍
          </Button>
          <Button
            variant={message.rating === -1 ? "danger" : "secondary"}
            disabled={busy}
            onClick={() => void rate(-1)}
            title="Câu trả lời này chưa đạt"
          >
            👎
          </Button>
          <Button disabled={busy} onClick={() => setNoteOpen((open) => !open)}>
            {noteOpen ? "Ẩn ghi chú" : "Ghi chú"}
          </Button>
          <Button disabled={busy} onClick={() => setCorrectOpen((open) => !open)}>
            {correctOpen ? "Thôi sửa" : "Sửa câu trả lời"}
          </Button>

          {message.rated_at && (
            <span className="text-xs text-slate-500">
              Đã chấm {formatDateTime(message.rated_at, timeZone)}
            </span>
          )}
          {message.rating_note && !noteOpen && (
            <Badge tone="amber">{message.rating_note}</Badge>
          )}

          {message.corrected_content && !correctOpen && (
            <p className="w-full text-sm text-emerald-800">
              <span className="font-medium">Câu đúng đã dạy:</span> {message.corrected_content}
            </p>
          )}

          {noteOpen && (
            <textarea
              value={note}
              maxLength={2000}
              rows={2}
              placeholder="Sai ở đâu, đúng ra phải trả lời sao…"
              onChange={(event) => setNote(event.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1 text-sm"
            />
          )}

          {correctOpen && (
            <div className="mt-1 w-full space-y-2">
              <textarea
                value={corrected}
                maxLength={2000}
                rows={3}
                placeholder="Câu bot đáng lẽ phải trả lời…"
                onChange={(event) => setCorrected(event.target.value)}
                className="w-full rounded-md border border-emerald-300 px-2 py-1 text-sm"
              />
              <p className="text-xs text-slate-500">
                Lưu sẽ chấm 👎 cho câu này và tạo một ví dụ dạy bot. Ví dụ ở trạng thái TẮT cho tới
                khi được bật ở màn Huấn luyện. Đừng dán thông tin cá nhân của khách vào đây.
              </p>
              <Button
                variant="primary"
                disabled={busy || corrected.trim().length === 0}
                onClick={() => void correct()}
              >
                Lưu câu đúng
              </Button>
            </div>
          )}
        </footer>
      )}
    </article>
  );
}
