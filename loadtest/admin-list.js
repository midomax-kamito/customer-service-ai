// k6 load test — scenario (c): 200 req/s on an admin list endpoint
// (`GET /api/admin/conversations`).
//
// Run:
//   k6 run -e BASE_URL=https://your-domain \
//          -e ADMIN_EMAIL=admin@shop.vn -e ADMIN_PASSWORD=... \
//          loadtest/admin-list.js
//
// IMPORTANT — read before running: this endpoint sits behind the blanket
// per-IP admin rate limit (`limits.rate_limit_admin_per_minute`, default
// 300/min = 5 req/s). A single k6 load generator is one IP, so hitting 200
// req/s against a stock deployment will measure the RATE LIMITER, not the
// endpoint. Before running this scenario, publish a config change raising
// `limits.rate_limit_admin_per_minute` (e.g. to 20000) for the duration of
// the test, then publish it back down afterwards — see loadtest/README.md.
// This script deliberately does NOT try to route around the limiter itself
// (e.g. by spoofing X-Forwarded-For): that would test something this
// deployment can never see in production.
//
// Auth: logging in once per VU-iteration at 200 req/s would make login (which
// has its own strict 5/min-per-IP throttle) the bottleneck instead of the
// list endpoint. So this script logs in ONCE in setup() and hands every VU
// the resulting session cookie value to send manually as a header — it does
// not rely on k6's per-VU cookie jar, which would each try to log in
// separately.
import http from "k6/http";
import { check } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const ADMIN_EMAIL = __ENV.ADMIN_EMAIL;
const ADMIN_PASSWORD = __ENV.ADMIN_PASSWORD;
const TARGET_RATE = Number(__ENV.ADMIN_LIST_TARGET_RATE || 200); // req/s
const DURATION = __ENV.ADMIN_LIST_DURATION || "1m";
const P95_THRESHOLD_MS = Number(__ENV.ADMIN_LIST_P95_MS || 300);
const SESSION_COOKIE_NAME = "sid"; // src/core/security.py:SESSION_COOKIE_NAME

export const options = {
  scenarios: {
    admin_list: {
      executor: "constant-arrival-rate",
      rate: TARGET_RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(20, Math.ceil(TARGET_RATE / 2)),
      maxVUs: TARGET_RATE * 2,
    },
  },
  thresholds: {
    // Success criteria (plan phase-07): API list p95 < 300ms.
    http_req_duration: [`p(95)<${P95_THRESHOLD_MS}`],
    checks: ["rate>0.99"],
  },
};

export function setup() {
  if (!ADMIN_EMAIL || !ADMIN_PASSWORD) {
    throw new Error("ADMIN_EMAIL and ADMIN_PASSWORD env vars are required");
  }
  const res = http.post(
    `${BASE_URL}/api/admin/auth/login`,
    JSON.stringify({ email: ADMIN_EMAIL, password: ADMIN_PASSWORD }),
    { headers: { "Content-Type": "application/json" } }
  );
  if (res.status !== 200) {
    throw new Error(`setup login failed: ${res.status} ${res.body}`);
  }
  const cookies = res.cookies[SESSION_COOKIE_NAME];
  if (!cookies || cookies.length === 0) {
    throw new Error(`login succeeded but no '${SESSION_COOKIE_NAME}' cookie was set`);
  }
  return { sessionCookie: cookies[0].value };
}

export default function (data) {
  const res = http.get(`${BASE_URL}/api/admin/conversations?page=1&size=20`, {
    headers: { Cookie: `${SESSION_COOKIE_NAME}=${data.sessionCookie}` },
  });
  check(res, {
    "status is 200": (r) => r.status === 200,
    "not rate limited (429)": (r) => r.status !== 429,
  });
}
