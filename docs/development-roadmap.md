# Lộ trình phát triển

Tổng quan các giai đoạn phát triển, tiến độ, và mục tiêu đạt được.

## Tóm tắt

Nền tảng AI bán hàng tích hợp Messenger/Instagram/Telegram, với agent hội thoại, quản lý đơn hàng, đối soát thanh toán, và giao diện quản trị.

| Giai đoạn | Tên gọi | Ngày hoàn thành | Tiến độ | Trạng thái |
|-----------|---------|-----------------|--------|-----------|
| P1 | Nền móng — auth, config engine, worker | 2026-08-20 | 100% | ✅ Hoàn thành |
| P2 | Đồng bộ catalog + RAG | 2026-08-20 | 100% | ✅ Hoàn thành |
| P3 | Agent + đơn hàng + thanh toán | 2026-08-21 | 100% | ✅ Hoàn thành |
| P4A | Admin portal + web widget | 2026-08-21 | 100% | ✅ Hoàn thành |
| P4B | Admin: hội thoại, đơn hàng, người dùng | 2026-08-21 | 100% | ✅ Hoàn thành |
| P5 | Messenger/Instagram + bàn giao CSKH | 2026-08-21 | 100% | ✅ Hoàn thành |
| P6 | Đánh giá, hiệu chỉnh, webhook Haravan | 2026-08-22 | 100% | ✅ Hoàn thành |

## Chi tiết giai đoạn

### Phase 01 — Nền móng (Hoàn thành 2026-08-20)

**Mục tiêu:** Dựng skeleton FastAPI, schema database, auth, config engine, worker.

**Đạt được:**
- Config engine: draft → publish → rollback → audit log
- Auth admin: session cookie HttpOnly, Argon2id
- Schema: 10 bảng nền (workspace, user, channel, conversation, message, inbound_event, llm_usage, ...)
- Rate limit đọc từ config
- Worker Taskiq + scheduler
- Docker Compose dev/prod

**Test:** 371 test pass (P1 riêng)

---

### Phase 02 — Đồng bộ catalog + RAG (Hoàn thành 2026-08-20)

**Mục tiêu:** Kéo sản phẩm/tồn từ Haravan, sinh embedding, mở API tìm kiếm cho agent.

**Đạt được:**
- Sync catalog full/incremental idempotent (2,6s cho 74 sản phẩm, 0 token lần 2)
- Schema: 6 bảng (product, variant, sync_log, embedding, kb_document, kb_chunk)
- RAG với đường tắt exact-match SKU trước vector
- Admin API: sync, re-embed, phân trang
- Webhook Haravan (verify + dedup)
- 34 truy vấn vàng đo RAG quality (94,4% / 90%)

**Test:** 42 test riêng P2

---

### Phase 03 — Agent + đơn hàng + thanh toán (Hoàn thành 2026-08-21)

**Mục tiêu:** Từ tin khách tới đơn đã thanh toán: guard → RAG → agent 6 công cụ → VietQR → đối soát webhook.

**Đạt được:**
- Orchestrator hội thoại (stream SSE, event token/tool/done/error)
- Guard: bàn giao → từ khoá → template → hết hạn budget
- 6 công cụ nghiệp vụ (tìm sản phẩm, check tồn, giữ hàng, tạo đơn, VietQR, bàn giao)
- Schema: order, order_item, reservation, payment_transaction, handoff_event
- Giữ hàng: `FOR UPDATE` + reservation TTL + tồn khả dụng trừ committed
- Đối soát SePay: webhook verify HMAC, idempotency, audit log
- Cron: hết hạn reservation, hết hạn đơn, retry Haravan, đối chiếu usage
- Chi phí: snapshot đơn giá per-call, fail-fast nếu thiếu giá

**Nguyên nhân trễ:** TTFT trung vị 10,3s (phía Google 503 + prompt 7.200 token + 1 vòng embedding). Token tư duy ẩn 469/538 đầu ra.

**Test:** 60 test riêng P3

---

### Phase 04A — Admin portal + web widget (Hoàn thành 2026-08-21)

**Mục tiêu:** Config đổi được bằng UI, preview bằng chat thật, kênh khách đầu tiên lên sóng.

**Đạt được:**
- Admin SPA (React 19 + Vite + TypeScript, 116 KB gzip)
- Config form sinh động từ payload (không viết cứng field)
- Preview chạy pipeline production (hội thoại sandbox, config draft)
- Dashboard chi phí (gom nhóm ngày/kênh/mục đích bằng SQL)
- Kho kiến thức CRUD + upload + estimate token
- Web widget 4,2 KB gzip (IIFE, không framework, `textContent` only)
- Widget token HMAC + TTL verify
- CORS theo config (origin whitelist)
- Cron dọn preview conversation

**Lỗi phát hiện lúc run trình duyệt:**
- SSE frame separator (CRLF vs LF)
- Handoff qua event `error` bị widget bỏ qua
- NavLink nhân đôi basename

**Test:** 43 test riêng P4A

---

### Phase 04B — Admin mở rộng (Hoàn thành 2026-08-21)

**Mục tiêu:** Hội thoại, đơn hàng, đối soát, kênh, người dùng trên giao diện.

**Đạt được:**
- API Hội thoại: list + lọc + tìm kiếm + transcript + 👍/👎 + chuyển người thật
- API Đối soát: tính `is_overdue` server-side, lọc `unmatched`/`partial`, đẩy lại Haravan
- API Người dùng: CRUD (không xoá), mật khẩu min length config
- Tự đổi mật khẩu: bắt buộc nhập cũ, thu hồi phiên ngay
- `/api/admin/auth/me` trả timezone (SPA định dạng thời gian chung)
- 6 trang admin (Hội thoại, Đơn hàng, Đối soát, Sản phẩm, Kênh, Người dùng)
- Xoá `GET /api/orders` (list cũ, api không chuẩn)

**Test:** 42 test riêng P4B

---

### Phase 05 — Messenger/Instagram + bàn giao CSKH (Hoàn thành 2026-08-21)

**Mục tiêu:** Bot trả lời Messenger/Instagram, một pipeline chung, bàn giao Telegram.

**Đạt được:**
- Channel adapter layer (base contract + registry + Meta adapter)
- Meta adapter: HMAC verify, parser, messaging_window (cửa sổ 24h)
- Messenger: handoff qua `pass_thread_control` → Page Inbox
- Instagram: hai bậc (A: Conversation Routing nếu có scope; B: notify_only mặc định) — rớt B nếu API lỗi
- Inbound service: MỘT transaction (dedup → conversation → message) → commit → enqueue
- Notifier layer: contract + Telegram adapter
- Admin endpoints: test-connection, subscribe, secondary-receivers, resume
- Cron: retry_unanswered (H10), retry_handoff_notify (H8)
- Migration 0005: channel (webhook_subscribed_at, token_expires_at, last_error, last_error_at), inbound_event (message_id)
- Config: channels.* (meta_api_version v25.0, allowed_message_tags rỗng, graph_base), handoff.* (instagram_mechanism, notify_targets)

**Phát hiện làm lệch plan:**
- Meta deprecated `POST_PURCHASE_UPDATE` (error 100, 2026-04-27). Chỉ còn `HUMAN_AGENT` (7 ngày, người thật).
- `channels.allowed_message_tags` mặc định rỗng (ngoài cửa sổ 24h không gửi).
- Instagram Handover Protocol bỏ cho app mới (dùng Conversation Routing, one-way).

**Test:** 60 test riêng P5 (485/485 toàn bộ suite pass)

---

### Phase 06 — Đánh giá, hiệu chỉnh, webhook Haravan (Hoàn thành 2026-08-22)

**Mục tiêu:** Feedback loop — người quản trị đánh giá hội thoại, hiệu chỉnh prompt qua few-shot examples, và webhook Haravan tự động cập nhật sản phẩm.

**Đạt được:**
- Scenario runner: mô phỏng khách bằng mô hình rẻ, bot thật trả lời
- 10 assertion functions: tool_called, order_created, reply_contains, handoff_triggered, etc.
- Few-shot examples: admin chỉnh sửa reply → embed → inject vào prompt DYNAMIC (phase 07)
- Correction UI: `POST /api/admin/messages/{id}/correction` trên transcript
- Scenario service: CRUD, draft vs. published comparison, pre-publish config check
- Training config: `budget.sandbox_daily_token_budget` 3M, `training.scenario_budget_tokens` 50k/run
- Bug fix: `RequestValidationError` handler không còn chứa `ctx` exception object không encode được → 422 không trở thành 500
- Migration 0006: `scenario`, `scenario_run`, `few_shot_example` tables + HNSW index, `message.corrected_content` column
- Admin "Huấn luyện" tab: scenarios, runs, few-shot examples
- Scenario regression warning + acknowledgement tick on config publish

**Test:** Full suite 560 passing; `ruff check src/ tests/` clean; `npm run build` admin succeeds.

---

## Còn nợ

**Webhook Haravan push:** Chưa triển khai trong P6; ghi nợ P07+.

---

## Ghi chú kỹ thuật

### Cơ chế chống lỗi

| Cron | Mục đích | Tần suất |
|------|---------|---------|
| H8 — `retry_handoff_notify` | Notify CSKH có trạng thái, retry sau 5 phút | 5 phút, bỏ cuộc sau 24h |
| H10 — `retry_unanswered` | Inbound_event chưa link message (giao dịch bất hoàn) | Hằng ngày |
| Webhook luôn 200 | Meta unsubscribe nếu 5xx trong 1 giờ | Per-request |

### Model LLM

| Mục đích | Model | Ghi chú |
|---------|-------|--------|
| Chat | `gemini-3.7-flash` | Thay từ 3.6-flash (503 high demand 2/3 lượt) |
| Summary | `gemini-3.1-flash-lite` | Rẻ 3× input, 2,5× output |

### Metadata config

- `channels.meta_api_version`: `v25.0` (mặc định, ổn định tới 2028-07-29)
- `channels.allowed_message_tags`: `[]` (rỗng — ngoài cửa sổ 24h không gửi)
- `handoff.instagram_mechanism`: `notify_only` (mặc định) / `conversation_routing`
