/**
 * Talking to `/api/widget`. Nothing here holds business values.
 *
 * The SSE endpoint is a POST with an auth header, so `EventSource` is unusable
 * (it is GET-only and cannot set headers). The stream is read from `fetch` and
 * parsed by hand instead — which is a dozen lines and avoids putting the session
 * token in a query string where proxies and access logs would keep it.
 */

export type SessionInfo = {
  session_token: string;
  conversation_id: string;
  status: string;
  handoff: boolean;
  ask_phone: boolean;
  max_message_chars: number;
  /** Hosts the server vouches for; the widget renders a QR from these only. */
  qr_image_hosts: string[];
  history: { role: string; content: string; created_at: string }[];
};

export type PaymentQr = {
  order_code: string;
  qr_image_url: string;
  amount: number;
  transfer_content: string;
};

export type DoneData = {
  message_id?: number;
  order_code?: string | null;
  payment_qr?: PaymentQr | null;
  handoff?: boolean;
};

/**
 * The `error` event is not only a message.
 *
 * When the provider fails, the server has already spoken to the customer (an
 * apology arrives as a `token`) and has already handed the conversation to a
 * human, and it says so with `handoff: true` and no `message` at all. A handler
 * that reads only the text loses the handoff and leaves the widget looking like
 * nothing happened.
 */
export type ErrorData = {
  message?: string;
  message_id?: number;
  handoff?: boolean;
};

export type StreamHandlers = {
  onToken: (delta: string) => void;
  onTool: (tool: string) => void;
  onDone: (data: DoneData) => void;
  onError: (data: ErrorData) => void;
};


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

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function readError(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json();
    return body?.error?.message || fallback;
  } catch {
    return fallback;
  }
}

export class WidgetApi {
  constructor(private readonly baseUrl: string) {}

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/$/, "")}${path}`;
  }

  async openSession(previousToken: string | null): Promise<SessionInfo> {
    const response = await fetch(this.url("/api/widget/session"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_token: previousToken }),
    });
    if (!response.ok) {
      throw new ApiError(await readError(response, "Không mở được khung chat"), response.status);
    }
    return response.json();
  }

  async submitContact(token: string, phone: string, name?: string) {
    const response = await fetch(this.url("/api/widget/contact"), {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Widget-Session": token },
      body: JSON.stringify({ phone, name: name || null }),
    });
    if (!response.ok) {
      throw new ApiError(await readError(response, "Chưa gửi được số"), response.status);
    }
    return response.json() as Promise<{ ok: boolean; message: string }>;
  }

  /**
   * Stream one turn. Resolves when the server closes the stream.
   *
   * `signal` lets the caller abandon a turn (the customer closed the widget).
   * The server records usage in a `finally`, so an abandoned stream still costs
   * what it cost and still shows up on the dashboard — walking away does not
   * make tokens free.
   */
  async chat(
    token: string,
    text: string,
    handlers: StreamHandlers,
    signal?: AbortSignal,
  ): Promise<void> {
    const response = await fetch(this.url("/api/widget/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Widget-Session": token },
      body: JSON.stringify({ text }),
      signal,
    });

    if (!response.ok || !response.body) {
      throw new ApiError(await readError(response, "Gửi tin nhắn thất bại"), response.status);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by a blank line. Anything after the last one is
      // a partial frame and stays in the buffer until the rest arrives.
      const frames = buffer.split(FRAME_SEPARATOR);
      buffer = frames.pop() ?? "";
      for (const frame of frames) dispatch(frame, handlers);
    }
  }
}

function dispatch(frame: string, handlers: StreamHandlers): void {
  let event = "message";
  const dataLines: string[] = [];

  for (const line of frame.split(LINE_SEPARATOR)) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(dataLines.join("\n"));
  } catch {
    return;
  }

  if (event === "token") handlers.onToken(String(payload.delta ?? ""));
  else if (event === "tool") handlers.onTool(String(payload.tool ?? ""));
  else if (event === "done") handlers.onDone(payload as DoneData);
  else if (event === "error") handlers.onError(payload as ErrorData);
}
