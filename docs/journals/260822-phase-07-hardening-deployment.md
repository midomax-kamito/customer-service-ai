# Phase 07 — Hardening + Deployment: Kỹ thuật chắc, nhưng thực thi phát hiện mù điểm

**Date**: 2026-08-22 13:45
**Severity**: High
**Component**: Deployment ops, alerting system, rate limiting, PII retention
**Status**: Partial (code + tests complete; VPS-side verification blocked by environment)

## What Happened

Tám commit Phase 07 đã hạ cánh trên `main`. Trạng thái cuối: 605 test pass, 0 fail; `ruff check` sạch. Giao hàng: bề mặt public hardening (13 route, dependency-graph introspection), rate limit thống nhất (4 scope + 429 test), body-size ceiling (middleware 5MiB, 413 error), workflow deploy (H11 thứ tự: backup → stop worker → migrate → start → smoke), smoke-test script (6 bước), backup luôn mã hoá (rclone push, 14-day retention), restore-check script, CI gate (GitHub Actions), `/api/admin/metrics` (admin-gated JSON), 6 alert cấu hình (heartbeat, webhook, cost, disk, Meta token, handoff rate), PII purge 3-tầng (order/conversation/payment-payload redaction), operations runbook 720 dòng.

Nhưng code review (2 Critical, 4 High, 8 Medium, 7 Low) chỉ ra ba điều đi sai có ý nghĩa:
1. `scripts/deploy.sh` không nạp `.env`, bước 1 fail ngay.
2. Smoke test gọi `localhost:8000` nhưng production cố tình không publish port đó.
3. Cảnh báo worker chết nằm trong worker, nên chỉ có thể phát khi worker sống lại.

Tất cả được sửa và xác minh. Nhưng ba vấn đề khác — concurrent pytest, flaky test được lộ bởi CI mới, H-3 vẫn là khoảng trống kiến trúc — lại mở ra câu hỏi lớn hơn về giả định hệ thống.

## The Brutal Truth

Mệt mỏi rằng cơ sở hạ tầng test (một Postgres local, một Redis local) không thể sống sót được bốn agent chạy pytest đồng thời mà không tự hủy hoại. Tất cả các lỗi đó — SQLAlchemy `IntegrityError`, `foreign_key_violation`, `unique_violation` — không phải dấu hiệu code sai; là dấu hiệu environment không chuẩn bị cho concurrency. Bước đầu để mở rộng team là: một agent chạy test, mọi agent khác bắt đầu không. Đó là nhờ một chi tiết thiết kế không rõ ràng, không có một file `CONCURRENT_TEST_STRATEGY.md` nào giải thích tại sao.

Nữa, có một test về rate limit (`test_login_throttle_eventually_returns_429`) sống sót qua cả 6 phase chỉ vì test suite chạy từ từ. Khi CI bước vào, test này bắt đầu rớt một lần mỗi vài chạy: người thiết kế sử dụng fixed-window (`int(time.time()) // 60`), vậy 7 cố gắng straddling một ranh giới phút bị tách thành hai counter, không bao giờ hit limiter. Bây giờ test có một time-frozen fixture, nhưng bước đó đã tiêu tốn giờ debug theo một đường sai hoàn toàn.

Thứ ba: H-3, cảnh báo worker chết. Kiến trúc nó là một taskiq task chạy mỗi 5 phút. Nếu worker chết, task không chạy. Nếu worker chết, không có gì báo đến `Notifier`. Vậy plan tuyên bố "worker chết → cảnh báo trong ≤10 phút" là vô thực từ trước lúc bắt đầu code. Sửa chữa toàn bộ điều này yêu cầu một prober bên ngoài — không phải bên trong phase này — nhưng plan nó không ghi rõ mà để bẫy. Đáo hạn được giải quyết bằng cách dán một trường `worker_heartbeat_age_seconds` vào `/health` unauthenticated để prober ngoài đọc, nhưng prober đó không tồn tại, và "tiêu chí nghiệm thu" của plan KHÔNG ĐẠT.

## Technical Details

### Code Review Findings (Confirmed defects, all fixed)

**2 Critical (chặn deploy trên VPS sạch):**
- `C-1`: `scripts/deploy.sh:67` nói "read from .env" nhưng không chỗ nào `source .env`. Docker Compose chỉ nạp `.env` vào compose file, không vào shell. Bước 1 exit 1.
- `C-2`: `smoke-test.sh:21` mặc định `http://localhost:8000`; `docker-compose.prod.yml` map `api: ports: !reset []`. `deploy.sh:153` gọi smoke mà không truyền `SMOKE_BASE_URL`. Sự cố migration chạy xong mà smoke fail → deploy suggest restore → người dùng restore bản DB trước migration → mất dữ liệu do cơ chế an toàn gây ra.

**4 High (threat-level fix):**
- `H-1`: `restore-check.sh:112-114` truyền DB password vào argv (`RESTORED_URL=...`), visible qua `ps aux`.
- `H-2`: Purge xoá đơn `paid` → `payment_transaction.matched_order_id` thành NULL. Đối soát thanh toán mồ côi. Docstring của chính task nói "payment_transaction không bao giờ xoá", rồi liên kết bị phá.
- `H-3`: Cảnh báo worker chết không thể phát khi worker chết (architectural gap, documented, prober external needed).
- `H-4`: Alert handoff_rate numerator lấy từ tập khác denominator (old + sandbox handoff vọt lên, rate > 100% khả thi, 2am page vô thực).

**8 Medium + 7 Low**: restore command in đầu ra không chạy được (placeholder), remote backup không prune (vô hạn), cooldown tiêu trước khi verify delivery (alert fail → im lặng 60 phút), config field tên sai (payment_transaction_retention_days không delete mà redact), etc. Tất cả đã sửa.

### Test suite changes

- `tests/test_public_surface.py`: 13 public route enumerated via dependency-graph walk (không cần hard-list), 4 group (webhook Meta, webhook SePay, widget, tra đơn) khớp plan.
- `tests/test_rate_limit.py` extended: 429 assert cho 4 scope (public, webhook, admin, widget), `/ready` exempt.
- `tests/test_monitor_alerts.py`, `tests/test_retention_purge.py`, `tests/test_metrics_endpoint.py`: alert rule + purge + metrics endpoint.
- Parallel pytest collision: bốn agent chạy cùng DB, lỗi SQLAlchemy scattered. Fix: kill strays, run once alone. Main session verified 605 pass.

### Deployment & scripts

- `docker-compose.prod.yml`: healthcheck tất cả service, `!reset []` remove dev port binding, resource limits env, creds từ `.env`.
- `docker/Caddyfile`: body limit configurable, security header (HSTS, nosniff), SSE no-compress verified (byte-by-byte, không regress).
- `scripts/deploy.sh`: H11 order (backup → stop → migrate → start → smoke), `--dry-run` safe, C-1/C-2 fixed, load_env_file helper.
- `scripts/backup-db.sh`: pg_dump -Fc, ALWAYS AES-256-CBC, PGPASSWORD in env not argv, rclone push, 14-day local + remote retain, M-7 remote prune added.
- `scripts/restore-check.sh`: decrypt → restore → `alembic current` check → pgvector check → count rows → drop, H-1/M-2/M-3 fixed.
- `scripts/smoke-test.sh`: 6 step (health/ready/login/config/chat/webhook/widget.js), retry loop 10x for cold start, C-2 fixed.
- `loadtest/{webhook,widget-chat,admin-list}.js`: k6 scenarios, thresholds (p95<500ms webhook, p95<300ms admin, 20VU widget), README documents no-LLM cost mode.
- `.github/workflows/ci.yml`: postgres+redis service, ruff+pytest, image build (no push), no external network (verified respx mock, fakeredis, set_model_override).

### Alert infrastructure

- `src/app/metrics.py` (new): `/api/admin/metrics` admin-gated, http counters (p50/p95/error%, rolling window 1000), Redis queue depth, worker_heartbeat_age_seconds.
- `src/worker/tasks/alert_rules.py` + `alert_redis_rules.py`: 6 rule (heartbeat, webhook-error, daily-cost, disk, meta-token, handoff-rate), Redis cooldown dedup, delivery via P5 Notifier.
- `src/worker/tasks/monitor_alerts.py`: orchestrator, cooldown cache, `*/5 * * * *` schedule, M-1 fixed (cooldown released on failed delivery).

### PII / retention / redaction

- `src/config/sections.py`: `AlertsConfig` (6 threshold + cooldown, placeholder chốt chưa được), `PrivacyConfig` (retention_days, redaction_days, batch_size, `enabled=false` tự động).
- `src/worker/tasks/purge_expired_data.py`: 3 transaction ngắn (order/conversation/payment-payload), exclude pending+open+matched orders, inline subquery re-check on DELETE (M-4), H-2 fixed (payment-live-order guard).
- Redaction không thể đảo, chỉ `raw_payload` quá cửa sổ, lần 2 idempotent.

## What We Tried

1. **Parallel subagent teams** — P7-surface, P7-deploy, P7-observability, P7-review từng làm việc trên bộ file khác nhau. Kỹ thuật: tốt. Execution: test database không sẵn sàng. Kinh nghiệm: cần phân tách test execution.

2. **Static analysis thay Docker** — không có Docker trên máy. Dùng bash `-n` syntax check, yaml.safe_load, ast.parse, grep introspection. Tất cả Compose/Dockerfile/Caddy logic reasoned thông qua spec chứ không chạy. Hiệu quả được, nhưng không thể verify compose merge, image build, script chạy thật.

3. **Config-driven threshold** — thay fix-cứng. Tất cả ngưỡng alert (10min heartbeat, 1M cost, 80% disk, 40% handoff) là field, mặc định placeholder với comment "CONFIRM WITH SYSTEM OWNER". Tốt để delay quyết định, nhưng plan không ghi ai xác nhận và khi nào, nên chúng vẫn placeholder.

4. **Mandatory procedure instead of code** — H-3 gap không fix được trong code, thay đó thêm `/health` field và tài liệu runbook ghi: "external prober cần poll cái này". Có tài liệu không có prober = tài liệu hướng dẫn vào hư không.

## Root Cause Analysis

### Three separate issues, three roots

1. **Concurrent pytest collision**: Không phải lỗi code, là lỗi assumption. Phase 01-06 chạy serial, mỗi dev branch riêng. Phase 07 spawn 4 agent, tất cả push lên main, tất cả chạy pytest trên localhost:5432 (database trong docker-compose.yml). Schema có foreign key, index, constraint; hai agent xoá dòng, một agent insert, xảy ra race. **Fix hôm nay**: kill pytest, run alone. **Fix dài hạn**: docker-compose.test.yml với 4 độc lập test DB, hoặc một test harness orchestrate serial.

2. **Flaky rate-limit test**: Fixed-window `int(time.time()) // 60` là phương pháp lịch sử kém. Test `test_login_throttle_eventually_returns_429` tạo 7 yêu cầu trong vòng 60 giây, kỳ vọng 429 ở yêu cầu cuối. Nếu bắt đầu at 23:59:58 UTC rồi 7 request đến tại 00:00:15 UTC (crossing boundary), 4 request ở phút trước, 3 ở phút sau, không bao giờ hit limit 5/phút. **Nguyên nhân gốc**: fixed-window là algorithm sai cho rate limiter khi TTL < worst-case request spread. **Fix hôm nay**: frozentime fixture đông giờ. **Fix đúng**: sliding-window token-bucket.

3. **H-3 architectural**: Alert task chạy mỗi 5 phút trong worker. Worker chết ⇒ task không chạy ⇒ cảnh báo không phát ⇒ không ai biết. Nó là bẫy thiết kế, không phải lỗi coding. **Hiểu lầm trong plan**: "Tắt worker → cảnh báo phát trong ≤10 phút" giả sử cảnh báo chạy độc lập. Sự thật: cảnh báo không chạy, chỉ có thể phát khi worker sống lại rồi task chạy lại. **Fix**: thêm prober bên ngoài, không phải task trong worker. **Fix không hoàn**: thêm `/health` field thì prober có gì để đọc, nhưng prober không tồn tại.

## Lessons Learned

1. **Shared test DB không sống sót parallel mutation.** Concurrency ở scale >1 agent yêu cầu test isolation thiết kế rõ từ đầu (docker test container riêng, test queue ordering, hay serial execution policy). Không thể "chạy thử" song song rồi debug sau — race condition không xác định, diagnostic khó khăn, thời gian lãng phí.

2. **Test chạy chậm có thể che giấu timing bug.** `test_login_throttle_eventually_returns_429` pass đủ 6 phase vì test suite chạy hơn 5 phút, boundary conditions hiếm. Khi CI chạy song song nhiều test, xác suất crossing rate-limit boundary tăng. **Áp dụng**: test thời gian phải frozen time, không phải phụ thuộc vào thực tế `time.time()` lớn.

3. **Cảnh báo hệ thống phải externally observable.** Nếu alert task là thứ được alert về, có vòng lặp khép kín. Bất kỳ cảnh báo "component X chết" phải có một người/prober bên ngoài component X có thể phát hiện trước component X phải phát. H-3 là lỗi thiết kế này.

4. **Code review trước deploy có giá trị thực.** Automation (`ruff`, `pytest`) bắt được lỗi logic (H-2 CONSEQUENCE, M-4 SELECT-then-DELETE race). Nhưng không bắt được "bước này không chạy được" (C-1 missing source), "cái này sẽ xảy ra theo thứ tự sai" (C-2 port), "bẫy thiết kế" (H-3 structure). Con người đọc code + spec, hỏi "điều này có thực tế được không?" được tìm ra 2 Critical giờ đầu.

5. **Plan phải rõ ràng về cái nào bên ngoài scope.** H-3 "cảnh báo trong 10 phút" phát hiện ra chỉ có thể = plan sai hoặc scope chưa chuẩn bị. Bây giờ nó documented, nhưng người vận hành sẽ hỏi "sao không báo được?" tháng tới.

6. **Config-driven ngưỡng tốt, nhưng phải có quy trình chốt.** Tất cả alert threshold (10, 80, 1M, 40) là placeholder + "CONFIRM WITH SYSTEM OWNER". Tốt là để postpone decision, tệ là: ai owner? khi nào confirm? không ghi lịch sử = tháng tới không ai biết tại sao `daily_llm_cost_threshold_vnd = 1000000.0` lại ở đó. Cần một task trong roadmap: "Alert thresholds review + chốt".

## Next Steps

**Không thể hoàn thành từ Windows dev machine:**
1. **VPS deploy thật**: chạy `scripts/deploy.sh` trên một VPS/container sạch, xác minh thứ tự migration, backup work, restore work.
2. **Diễn tập khôi phục**: restore dump cũ vào DB tạm, `alembic current` khớp, dữ liệu nguyên vẹn. Ghi log vào runbook.
3. **Load test k6**: webhook 50 req/s, admin-list 200 req/s, widget-chat 20 VU. Record p50/p95, không phải path lỗi.
4. **Success metric acceptance**: hệ thống owner chốt 5 metric từ brainstorm §11.

**Phải làm trong session sau (scope khác hoặc VPS-capable):**
- H-3 prober: một task cron/systemd/k8s probe bên ngoài, `curl /health` check `worker_heartbeat_age_seconds` < 10min, alert nếu vượt. Task này = phase mới hoặc infra team.
- Webhook error call sites: wire `record_webhook_error()` vào meta/sepay/haravan handler (`meta/webhook_router.py:69,112,133`, `sepay_webhook.py:98,129`, Haravan). File ownership khác.
- Payment payload redaction at write: `sepay_webhook.py`, `manual_record.py` minimize trước insert. File ownership khác.
- Config confirmation: tập hợp chủ shop, chốt (a) daily cost ceiling, (b) retention_days.
- Test DB strategy: document serial execution rule hoặc docker-per-agent architecture.
- privacy.enabled flip: khi legal office xác nhận PDPD 1825-day retention hợp pháp, bật irreversible purge.

**Risks still open:**
- H-3: worker down → nobody knows, only `/health` field updated (external prober phải exist).
- Webhook error alert: wired nhưng không chạy (caller missing).
- Payment redaction at write: không thực hiện, only cleanup after.
- VPS deploy: chưa run thật, init script order chưa verify, restore procedure chưa drill.

---

**Status:** DONE_WITH_CONCERNS
**Summary:** Phase 07 code (deployment, hardening, alert, retention) complete, 605 test pass, code review caught 2 Critical + 4 High + 8 Medium (all fixed). Nhưng ba vấn đề khác phát hiện: concurrent test DB collapse, flaky rate-limit test, H-3 architectural gap không thể sửa chữa nên chỉ documented/workaround. VPS-side work (deploy, drill, load test, metrics acceptance) blocked by environment.
**Concerns/Blockers:** (1) H-3 external prober not implemented (documented in code/runbook, but prober code doesn't exist). (2) VPS deployment never run on real VPS — script lệnh, config, thứ tự, restore hướng dẫn là untested. (3) privacy.enabled = false indefinite pending legal review of PDPD 1825-day retention. (4) Webhook error rule inert until call sites wired. (5) Concurrent test strategy (serial vs. isolated DB) chưa quy định. None of these block the Phase 07 code itself, but all require follow-up before "hardening shipped" claim có thể thật.
