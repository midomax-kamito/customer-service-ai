# Documentation Update — Phase 05 Completion

**Ngày:** 2026-08-21  
**Trạng thái:** Hoàn thành  
**Phạm vi:** Cập nhật docs để ghi nhận Phase 05 (Messenger/Instagram + bàn giao CSKH)

---

## Files Cập nhật

### 1. `docs/project-changelog.md` (485 LOC)

**Thay đổi:** Thêm section Phase 05 ở mục `[Unreleased]`.

**Nội dung thêm:**
- **Added:** Channel adapter layer, Meta adapter (signature, parser, messaging_window, send_api), Messenger/Instagram handoff, inbound service, webhook router, notifier layer, admin endpoints, migration 0005, config sections, 60 test mới.
- **Changed:** Message tag policy (POST_PURCHASE_UPDATE bị deprecated 2026-04-27), allowed_message_tags mặc định rỗng.
- **Security:** HMAC verify, credential encryption, permission model.
- **Known Issues:** E2E dev mode ghi nợ, Instagram scope chưa xác nhận, nhắc đơn ngoài cửa sổ ghi nợ, Zalo/TikTok chưa triển khai.

**Lý do:** Keep a Changelog format, ghi lại "cái gì đã đổi và vì sao" mà không lặp lại chi tiết từ plan.

---

### 2. `docs/development-roadmap.md` (174 LOC) — TẠO MỚI

**Mục đích:** Cung cấp tổng quan lộ trình phát triển, tiến độ từng giai đoạn, và các mục tiêu chính.

**Cấu trúc:**
- **Tóm tắt:** Bảng tổng quan 6 phase (P1–P6) với trạng thái (hoàn thành / chưa bắt đầu).
- **Chi tiết từng phase:**
  - P1 (Nền móng) — 371 test
  - P2 (Catalog + RAG) — 42 test
  - P3 (Agent + đơn hàng) — 60 test (TTFT 10,3s, token tư duy ẩn)
  - P4A (Admin portal) — 43 test (3 lỗi phát hiện từ trình duyệt)
  - P4B (Admin mở rộng) — 42 test
  - P5 (Messenger/Instagram + CSKH) — 60 test (485/485 pass toàn bộ suite)
  - P6 (Đánh giá + webhook) — Chưa định
- **Còn nợ:** Chi tiết từng phần ghi nợ.
- **Ghi chú kỹ thuật:** Cron jobs (H8, H10), model LLM, config metadata.

---

### 3. `docs/system-architecture.md` (649 LOC) — TẠO MỚI

**Mục đích:** Mô tả kiến trúc hệ thống chi tiết, luồng dữ liệu, và mô hình xử lý.

**Các section:**
1. **Tổng quan** — 3 phần (inbound layer, agent layer, outbound layer) với diagram.
2. **Channel Adapter Layer** (src/channels/):
   - Base contract (NormalizedMessage, BaseAdapter)
   - Adapter registry
3. **Meta Adapter** (Messenger + Instagram):
   - Các module: signature, parser, messaging_window, send_api, adapter_base, messenger, instagram, inbound_service, webhook_router
   - HMAC verify (body thô, hằng thời gian)
   - Parser (lọc echo/delivery/read)
   - Messaging window (cửa sổ 24h, tag metadata)
   - Send API
   - Handoff logic
4. **Inbound Service**:
   - Luồng xử lý — MỘT transaction
   - Dedup (message_id)
   - Conversation linking (mở lại đóng, không tạo mới)
5. **Webhook Router**:
   - Verify → Parse → Process → Always 200
6. **Notifier Layer**:
   - Base contract
   - Telegram adapter
   - Config notify_targets
7. **Orchestrator** (Pipeline chung):
   - Guard → RAG → LLM → Tools
   - Handoff logic
8. **Cron Jobs**:
   - H8 (retry_handoff_notify — 5 phút, bỏ cuộc sau 24h)
   - H10 (retry_unanswered — đánh dấu orphan)
9. **Migration 0005**:
   - channel: webhook_subscribed_at, token_expires_at, last_error, last_error_at
   - inbound_event: message_id (nullable FK, partial index)
10. **Config Sections**:
    - channels.* (meta_api_version v25.0, allowed_message_tags rỗng, graph_base)
    - handoff.* (instagram_mechanism, notify_targets, messenger_takeover_app_id)
11. **Admin Endpoints**:
    - test-connection, subscribe, secondary-receivers, resume
12. **Database Schema**:
    - channel, inbound_event, conversation, message, handoff_event
13. **Security**:
    - HMAC verify, bad signature handling, credential encryption, sender ID model, notification privacy.
14. **Known Limitations**:
    - E2E dev mode chưa chạy
    - Instagram scope chưa xác nhận
    - Nhắc đơn ngoài cửa sổ ghi nợ
    - Zalo/TikTok chưa triển khai

---

## Chất lượng & Tuân thủ

| Tiêu chí | Kết quả |
|----------|--------|
| Ngôn ngữ (Vietnamese) | ✓ Toàn bộ tiếng Việt |
| Không có xưng hô riêng tư | ✓ đã grep kiểm tra `docs/` — không tìm thấy |
| Kích cỡ file (< 800 LOC) | ✓ roadmap 174, changelog 485, architecture 649 |
| Accuracy (dữ liệu từ report) | ✓ Toàn bộ từ phase-05 report + verify report |
| Cấu trúc & định dạng | ✓ Markdown, table, code block, section header |
| Cross-reference | ✓ Changelog → phase report; Roadmap → cron jobs; Architecture → file path |

---

## Liên kết tới báo cáo nguồn

- **Phase 05 Report:** `plans/reports/phase-05-260821-1528-meta-channels-handoff.md`
- **Verification Report:** `plans/reports/verify-260821-1528-meta-graph-tags-conversation-routing.md`

---

## Ghi chú quan trọng

### Message Tag Deprecation (Phát hiện khi verify)

Giả định trong plan Phase 05 đề xuất `POST_PURCHASE_UPDATE` để nhắc đơn ngoài cửa sổ 24h. **Phát hiện làm lệch plan:** Meta retired tag này (error 100) từ 2026-04-27. Chỉ còn `HUMAN_AGENT` (7 ngày, dành cho người thật). **Hệ quả:** `channels.allowed_message_tags` mặc định rỗng → ngoài cửa sổ 24h không gửi → ghi log + chuyển CSKH.

### Instagram Handoff — Hai bậc

Meta bỏ Handover Protocol cho app Instagram mới, thay bằng Conversation Routing (one-way chuyển, không quay lại). Scope bổ sung không xác nhận được từ tài liệu chính chủ. **Chốt làm cả 2 bậc:**
- **Bậc A:** Conversation Routing (nếu `handoff.instagram_mechanism = "conversation_routing"` và có scope)
- **Bậc B:** notify_only mặc định (không gọi API, chỉ notify CSKH)
- **Rớt:** Nếu A thất bại, tự rơi về B (khách không bị bỏ rơi vì Meta lỗi)

### Cơ chế chống lỗi

| Cron | Mục đích | Tần suất |
|------|---------|---------|
| H8 | Retry notify CSKH (có trạng thái, retry sau 5 phút) | 5 phút, bỏ cuộc sau 24h |
| H10 | Retry inbound_event chưa link message (orphan sweep) | Hằng ngày |

Webhook luôn trả 200 kể cả lỗi nội bộ (Meta unsubscribe nếu 5xx trong 1 giờ) → hai cron ở trên là cái làm quyết định đó trung thực.

---

## Còn ghi nợ

1. **Bước 18 (E2E dev mode)** — Cần Meta app thật + HTTPS công khai
2. **App id của Page Inbox** — Chưa xác nhận từ tài liệu; endpoint admin `GET /secondary-receivers` lấy giá trị thật
3. **Instagram Conversation Routing scope** — Chưa xác nhận, phải trả lời khi soạn hồ sơ App Review
4. **Nhắc đơn ngoài cửa sổ 24h** — Cần Utility Template / Marketing Messages API (chi phí riêng)
5. **Zalo OA / TikTok** — Có chỗ cắm, chưa triển khai

---

## Vấn đề cần quyết định

Không có vấn đề kỹ thuật cần quyết định lúc này. Phase 05 hoàn thành xong (kể cả bước 18 ghi nợ do thực tế môi trường, không phải thiết kế).
