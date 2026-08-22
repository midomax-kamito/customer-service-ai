// k6 load test — scenario (b): 20 concurrent widget conversations.
//
// Run:
//   k6 run -e BASE_URL=https://your-domain loadtest/widget-chat.js
//
// See loadtest/README.md for running this against the LLM in fake mode (or,
// more precisely, the practical stand-in this project currently supports —
// there is no live env-toggle to force `set_model_override`, only the
// pytest/scenario-runner processes can do that; the README explains the
// no-real-spend workaround for a deployed process).
//
// Each VU opens ONE widget session (like one customer opening the chat) and
// then sends messages at a paced interval, not as fast as possible — a real
// customer does not type instantly, and `limits.widget_chat_per_minute`
// (default 12/min, per IP AND per conversation) would 429 a VU that tries to.
// The pacing here is intentionally UNDER that default so a stock deployment
// does not need its rate limits raised just to run this scenario.
import http from "k6/http";
import { check, sleep } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const VUS = Number(__ENV.WIDGET_CONCURRENT_CONVERSATIONS || 20);
const DURATION = __ENV.WIDGET_DURATION || "2m";
// Default: one message every 8s per VU (7.5/min), under the 12/min default
// `limits.widget_chat_per_minute` ceiling with headroom for jitter.
const MESSAGE_INTERVAL_S = Number(__ENV.WIDGET_MESSAGE_INTERVAL_S || 8);

export const options = {
  scenarios: {
    widget_conversations: {
      executor: "constant-vus",
      vus: VUS,
      duration: DURATION,
    },
  },
  thresholds: {
    // No hard p95 here on purpose: turn latency is dominated by the LLM
    // provider, which this scenario is not trying to benchmark (see README).
    // The load-bearing assertion is that the session/rate-limit/DB path holds
    // up under 20 concurrent conversations without errors.
    http_req_failed: ["rate<0.05"],
    checks: ["rate>0.95"],
  },
};

export default function () {
  // 1. Open a session (like the widget loading on a shop's page).
  const sessionRes = http.post(`${BASE_URL}/api/widget/session`, JSON.stringify({}), {
    headers: { "Content-Type": "application/json" },
  });
  const sessionOk = check(sessionRes, {
    "session: status 200": (r) => r.status === 200,
    "session: has session_token": (r) => {
      try {
        return !!JSON.parse(r.body).session_token;
      } catch (e) {
        return false;
      }
    },
  });
  if (!sessionOk) {
    return;
  }
  const session = JSON.parse(sessionRes.body);
  const widgetSessionHeader = session.session_token;

  const deadline = Date.now() + parseDurationMs(DURATION);
  while (Date.now() < deadline) {
    const chatRes = http.post(
      `${BASE_URL}/api/widget/chat`,
      JSON.stringify({ text: "k6 load test: cho hỏi còn hàng không ạ" }),
      {
        headers: {
          "Content-Type": "application/json",
          "X-Widget-Session": widgetSessionHeader,
        },
        timeout: "60s",
      }
    );
    check(chatRes, {
      "chat: status 200": (r) => r.status === 200,
      "chat: got an SSE event": (r) => typeof r.body === "string" && r.body.includes("event:"),
    });
    sleep(MESSAGE_INTERVAL_S);
  }
}

function parseDurationMs(duration) {
  const match = /^(\d+)(s|m|h)$/.exec(duration);
  if (!match) return 120000;
  const value = Number(match[1]);
  const unit = match[2];
  const factor = unit === "h" ? 3600000 : unit === "m" ? 60000 : 1000;
  return value * factor;
}
