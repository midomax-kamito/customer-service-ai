// k6 load test — scenario (a): Meta webhook at 50 req/s for 2 minutes.
//
// Run:
//   k6 run -e BASE_URL=https://your-domain -e META_APP_SECRET=... loadtest/webhook.js
//
// See loadtest/README.md for how to keep this off real LLM spend and real Meta
// traffic (it never touches Meta — it POSTs directly at our own endpoint).
//
// Every knob is an env var so nothing about the target rate or duration is
// hardcoded into the file itself; the numbers below are only the DEFAULTS the
// phase spec asks for.
import http from "k6/http";
import { check } from "k6";
import crypto from "k6/crypto";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const META_APP_SECRET = __ENV.META_APP_SECRET;
const TARGET_RATE = Number(__ENV.WEBHOOK_TARGET_RATE || 50); // req/s
const DURATION = __ENV.WEBHOOK_DURATION || "2m";
const P95_THRESHOLD_MS = Number(__ENV.WEBHOOK_P95_MS || 500);

if (!META_APP_SECRET) {
  throw new Error("META_APP_SECRET env var is required (same value as the deployed api's .env)");
}

export const options = {
  scenarios: {
    meta_webhook: {
      executor: "constant-arrival-rate",
      rate: TARGET_RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(20, TARGET_RATE),
      maxVUs: TARGET_RATE * 3,
    },
  },
  thresholds: {
    // Success criteria (plan phase-07): webhook 50 req/s, 0 errors, p95 < 500ms.
    http_req_duration: [`p(95)<${P95_THRESHOLD_MS}`],
    http_req_failed: ["rate==0"],
    checks: ["rate==1"],
  },
};

function signedMessengerPayload(senderId) {
  // A minimally realistic Messenger "message" webhook event — enough for
  // src/channels/meta/parser.py to recognise it as ACTIONABLE and exercise the
  // real ingest path (not just the signature check).
  const body = JSON.stringify({
    object: "page",
    entry: [
      {
        id: "loadtest-page-id",
        time: Date.now(),
        messaging: [
          {
            sender: { id: senderId },
            recipient: { id: "loadtest-page-id" },
            timestamp: Date.now(),
            message: {
              mid: `loadtest-mid-${senderId}-${Date.now()}`,
              text: "k6 load test message",
            },
          },
        ],
      },
    ],
  });
  const signature = "sha256=" + crypto.hmac("sha256", META_APP_SECRET, body, "hex");
  return { body, signature };
}

export default function () {
  const senderId = `${__VU}-${__ITER}`;
  const { body, signature } = signedMessengerPayload(senderId);

  const res = http.post(`${BASE_URL}/api/webhooks/meta`, body, {
    headers: {
      "Content-Type": "application/json",
      "X-Hub-Signature-256": signature,
    },
  });

  // The handler ALWAYS answers 200 (even on an internal error — see the module
  // docstring), so a non-200 here means either a bad signature (misconfigured
  // META_APP_SECRET) or the process genuinely being down.
  check(res, {
    "status is 200": (r) => r.status === 200,
  });
}
