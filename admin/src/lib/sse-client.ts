/**
 * SSE reader for `/api/internal/chat`.
 *
 * `EventSource` cannot POST and cannot carry a body, and the chat endpoint needs
 * both (the conversation id, the text, and the draft `config_version_id` that
 * makes preview show the DRAFT's behaviour). So the stream is read from `fetch`
 * and framed by hand — the same dozen lines the widget uses, kept separate
 * because the two bundles must not share a build.
 *
 * The event contract is the backend's, unchanged: token | tool | done | error.
 */


/**
 * Server-sent events arrive with CRLF line endings (`sse-starlette` writes
 * carriage-return + line-feed), so frames are separated by a CRLF pair and NOT
 * by two bare line feeds.
 *
 * Splitting on a bare "\n\n" matches nothing against a real response: every
 * frame stays in the buffer, no event is ever dispatched, and the chat renders
 * an empty bubble forever. That is exactly what shipped until `demo.html` was
 * opened in a real browser on 2026-08-21 — the unit tests parsed the stream
 * with Python's `splitlines()`, which is CRLF-aware, so they exercised a
 * different parser than the one that actually ran.
 *
 * Both patterns accept either ending, because the SSE spec allows both.
 */
const FRAME_SEPARATOR = /\r?\n\r?\n/;
const LINE_SEPARATOR = /\r?\n/;

export type ChatDone = {
  message_id?: number;
  latency_ms?: number;
  order_code?: string | null;
  handoff?: boolean;
  payment_qr?: { order_code: string; qr_image_url: string; amount: number } | null;
  // Admin-only fields: the widget route strips these before a customer sees them.
  tokens_in?: number;
  tokens_out?: number;
  cost_vnd?: number;
};

export type ChatHandlers = {
  onToken: (delta: string) => void;
  onTool: (tool: string) => void;
  onDone: (data: ChatDone) => void;
  onError: (message: string) => void;
};

export type ChatRequest = {
  conversation_id: string;
  text: string;
  config_version_id?: number | null;
};

export async function streamChat(
  body: ChatRequest,
  handlers: ChatHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch("/api/internal/chat", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok || !response.body) {
    handlers.onError(`Không mở được stream (${response.status})`);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // Frames are separated by a blank line; a trailing partial frame waits for
    // the next chunk rather than being parsed half-formed.
    const frames = buffer.split(FRAME_SEPARATOR);
    buffer = frames.pop() ?? "";
    for (const frame of frames) dispatch(frame, handlers);
  }
}

function dispatch(frame: string, handlers: ChatHandlers): void {
  let event = "message";
  const data: string[] = [];

  for (const line of frame.split(LINE_SEPARATOR)) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (!data.length) return;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(data.join("\n"));
  } catch {
    return;
  }

  if (event === "token") handlers.onToken(String(payload.delta ?? ""));
  else if (event === "tool") handlers.onTool(String(payload.tool ?? ""));
  else if (event === "done") handlers.onDone(payload as ChatDone);
  else if (event === "error") handlers.onError(String(payload.message ?? "Có lỗi xảy ra"));
}
