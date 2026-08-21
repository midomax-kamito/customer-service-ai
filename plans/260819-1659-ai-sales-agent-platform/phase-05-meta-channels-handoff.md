# Phase 05 — Kênh Facebook/Instagram + bàn giao CSKH

## Context Links

- Phase trước: `phase-01-...md` (bảng `channel`/`conversation`/`inbound_event`, webhook stub), `phase-03-...md` (orchestrator, `handoff_event`, `handoff_service`), `phase-04-...md` (UI hội thoại)
- Thiết kế: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (§2.5 bàn giao, §5 gotchas Meta, §10.1–10.2 rủi ro)
- Research: `research/researcher-02-integrations-report.md` §1.1 webhook + dedup, §1.2 Send API + cửa sổ 24h + message tag, §1.3 Instagram, §1.4 App Review, §1.5 **Handover Protocol (Messenger) vs Conversation Routing (Instagram, Handover đã ngừng hỗ trợ 8/2026)**

## Overview

- **Priority:** P1
- **Status:** ✅ hoàn thành phần kỹ thuật (2026-08-21) — còn bước 18 (E2E dev mode) chờ Meta app thật
- **Effort:** 24h (~3 ngày công)
- **Mô tả:** Cắm Facebook Messenger và Instagram DM vào orchestrator qua lớp channel adapter, xử lý đầy đủ các bẫy của Meta (dedup retry, echo, cửa sổ 24h, HMAC), và hoàn thiện bàn giao CSKH: bot im lặng + gắn nhãn hội thoại + chuyển quyền cho inbox nền tảng + thông báo cho CSKH.
- **Điều kiện tiên quyết:** Meta app + business verification (P1) + dev mode 25 tester. **Nghiệm thu P5 chạy hoàn toàn ở dev mode** — App Review nộp ở P7 (validate 2026-08-19: dev mode trước, duyệt sau). Duyệt xong mới phục vụ khách thật (cổng launch, không phải cổng kỹ thuật của P5).

### Nợ kỹ thuật đóng ở phase này

| Nợ | Cách đóng ở P5 |
|---|---|
| Webhook không xác thực | Verify `X-Hub-Signature-256` bằng so sánh hằng thời gian, sai → 403 |
| Không chống trùng tin nhắn | Bảng `inbound_event` unique `(channel_id, external_event_id=mid)` |
| Không có đường bàn giao người thật | `handoff_event` + Handover Protocol / Conversation Routing + notify theo `config.handoff.notify_targets` |

## Key Insights

- **Messenger và Instagram dùng chung 1 Meta app, 1 webhook endpoint** (researcher-02 §1.3) — phân biệt bằng `object` (`page` vs `instagram`) và id người nhận. Không tạo app riêng cho IG.
- **Cách bàn giao khác nhau giữa 2 kênh** (researcher-02 §1.5): Messenger dùng **Handover Protocol** (`pass_thread_control` sang app inbox của Meta); Instagram **đã ngừng Handover Protocol từ 8/2026**, phải dùng **Conversation Routing**. ⇒ Adapter phải có hàm `handoff()` riêng cho từng kênh, không viết chung một đường.
- **Phải trả 200 trong ≤ 5 giây** (researcher-02 §1.1) ⇒ webhook chỉ làm: verify → dedup → ghi `message` → enqueue → trả 200. **Không gọi LLM trong handler.**
- **Cửa sổ 24h**: chỉ nhắn được trong 24h kể từ tin cuối của khách; ngoài cửa sổ phải dùng **message tag** phi khuyến mãi. Kịch bản nhắc đơn chưa thanh toán vì vậy bị giới hạn — dùng tag phù hợp (vd `POST_PURCHASE_UPDATE` họ đang cho phép cho cập nhật đơn) và **verify danh sách tag còn hiệu lực tại thời điểm làm** trước khi bật tính năng nhắc.
- **Echo event**: tin do chính Page gửi cũng quay lại webhook ⇒ phải lọc (`message.is_echo`), nếu không bot sẽ tự trả lời chính nó (vòng lặp đốt token).
- **Meta retry khi lỗi**: 15 phút cảnh báo, 1 giờ là gỡ subscribe. ⇒ handler phải luôn 200 cho sự kiện đã nhận diện; lỗi nội bộ thì vẫn ghi lại rồi xử lý bằng worker.

## Requirements

### Functional

1. `GET /api/webhooks/meta` verify challenge (`hub.mode`, `hub.verify_token`, `hub.challenge`).
2. `POST /api/webhooks/meta`: verify HMAC → parse `entry[].messaging[]` → bỏ echo/delivery/read → dedup theo `mid` → tìm/tạo `conversation` theo `(channel, sender_id)` → ghi `message(role=user)` + cập nhật `last_customer_message_at` → enqueue xử lý → trả 200.
3. Adapter interface chung: `receive(payload) -> list[NormalizedMessage]`, `send(conversation, text|attachment)`, `handoff(conversation)`, `typing_on(conversation)`.
4. Adapter Messenger: Send API `POST /v{version}/me/messages` với page access token; hỗ trợ text, ảnh (QR thanh toán gửi dạng attachment URL), `sender_action`.
5. Adapter Instagram: cùng Send API, khác `handoff()` (Conversation Routing) và ràng buộc riêng của IG.
6. Kiểm tra cửa sổ 24h trước khi gửi: ngoài cửa sổ → chỉ gửi được với message tag hợp lệ, không có tag phù hợp → không gửi, ghi log + chuyển việc cho CSKH.
7. Handoff hoàn chỉnh: đặt `conversation.status=handoff_human`, gọi API bàn giao theo kênh, ghi `handoff_event`, gửi thông báo theo `config.handoff.notify_targets` (danh sách kiểu `{type, target}` — hỗ trợ ít nhất 1 kênh thật ở phase này, các kênh khác cắm sau).
8. Nhận lại quyền (`take_thread_control`) khi CSKH đóng hội thoại — thao tác từ UI admin (P4).
9. Quản lý kênh trong admin: nhập Page ID/IG ID + token (mã hoá), nút "kiểm tra kết nối", nút subscribe/unsubscribe webhook fields.
10. Xử lý loại tin không hỗ trợ (sticker, voice, video): trả lời mẫu từ config (`config.token_saving.smalltalk_templates` mở rộng hoặc mục riêng `channels.unsupported_message_reply`), không đẩy vào LLM.

### Non-functional

- Webhook p95 < 500ms (chỉ ghi DB + enqueue).
- Không mất tin khi worker chết: `message` được ghi **trước** khi enqueue; cron quét tin `user` chưa có phản hồi quá n phút để xử lý lại.
- Không tự gửi tin ngoài cửa sổ 24h nếu không có tag hợp lệ (rủi ro chính sách).
- Token của Page lưu mã hoá; không log token, không log nội dung tin khách ở mức INFO.

## Architecture

```
Meta  ──POST /api/webhooks/meta──►  verify HMAC ─► parse entry[] ─► lọc echo/delivery/read
        (≤5s phải 200)                                   │
                                                         ▼
                                          inbound_event (unique mid) ── trùng ─► 200, dừng
                                                         │ mới
                                                         ▼
                                   upsert conversation (channel_id, external_thread_id=sender_id)
                                   ghi message(role=user), cập nhật last_customer_message_at
                                                         │
                                                         ▼   enqueue
                                        worker: orchestrator P3 (guard → RAG → LLM → tools)
                                                         │
                                                         ▼
                                   adapter.send()  ─► Send API (kiểm cửa sổ 24h + tag)
                                                         │ nếu handoff
                                                         ▼
                       Messenger: pass_thread_control   |   Instagram: Conversation Routing
                       + handoff_event + notify CSKH    |   + handoff_event + notify CSKH
```

**Bảng/cột thêm:** không thêm bảng mới (đã chuẩn bị ở P1/P3). Có thể thêm cột phụ `channel.webhook_subscribed_at`, `channel.token_expires_at` bằng migration 0004 nhỏ.

## Related Code Files

**Tạo mới:**

- `src/channels/base_adapter.py` (interface + `NormalizedMessage`)
- `src/channels/meta/webhook_router.py`, `signature.py` (HMAC), `parser.py` (payload → NormalizedMessage), `send_api.py` (client chung), `messenger_adapter.py`, `instagram_adapter.py`, `messaging_window.py` (kiểm 24h + tag)
- `src/channels/adapter_registry.py` (map `channel.type` → adapter)
- `src/channels/notify/` (`email_notifier.py` hoặc `telegram_notifier.py` — chọn theo quyết định ở bước 1, cùng interface `Notifier.send(event)`)
- `src/worker/tasks/process_inbound_message.py`, `src/worker/tasks/retry_unanswered.py`
- `migrations/versions/0004_channel_fields.py` (nếu cần)
- `tests/test_meta_signature.py`, `test_meta_parser.py`, `test_meta_dedup.py`, `test_messaging_window.py`, `test_handoff_flow.py`

**Sửa:** `src/webhooks/meta_stub_router.py` → **xoá** sau khi router thật chạy được; `src/channels/handoff_service.py` (gọi adapter + notifier); `src/config/defaults.py` (`handoff.notify_targets`, `channels.unsupported_message_reply`, `channels.meta_api_version`); `src/admin_api/*` (màn kênh: kiểm tra kết nối, subscribe); `src/worker/scheduler.py`.

**Xoá:** `src/webhooks/meta_stub_router.py`.

## Implementation Steps

1. **Chốt kênh notify CSKH** (câu hỏi còn treo ở brainstorm §12.5): chọn 1 kênh làm trước (đề xuất: Telegram bot — dựng nhanh, không phụ thuộc SMTP), thiết kế `Notifier` interface để cắm thêm email/Zalo sau. Ghi quyết định vào `reports/`.
2. **Verify tại thời điểm làm**: phiên bản Graph API hiện hành (`config.channels.meta_api_version`), danh sách message tag còn hiệu lực, và Conversation Routing của Instagram có đòi scope mới không (researcher-02 Q5).
3. `base_adapter.py` + `NormalizedMessage` (channel_type, external_thread_id, external_user_id, external_message_id, text, attachments, timestamp, is_echo).
4. `signature.py`: HMAC-SHA256 payload thô + app secret, so sánh `hmac.compare_digest`. **Phải đọc body thô trước khi FastAPI parse JSON** (dùng `Request.body()`).
5. `parser.py`: duyệt `entry[].messaging[]`, phân loại message/postback/delivery/read/echo; chuẩn hoá cả Messenger và Instagram (khác biệt gói gọn ở đây).
6. `webhook_router.py`: `GET` challenge + `POST` theo luồng ở mục Architecture; mọi nhánh đã nhận diện đều trả 200; lỗi bất thường trả 200 nhưng ghi log ERROR + lưu payload để xử lý lại (tránh bị Meta gỡ subscribe).
7. Dedup: insert `inbound_event(channel_id, external_event_id=mid)`; vi phạm unique ⇒ bỏ qua, trả 200.
8. `send_api.py`: client `httpx` gọi `POST /v{version}/me/messages`, token lấy từ `channel.credentials_encrypted`; xử lý lỗi Meta theo code (token hết hạn → đánh dấu kênh lỗi + notify admin; ngoài cửa sổ → không retry mù).
9. `messaging_window.py`: `can_send(conversation)` = `utc_now() - last_customer_message_at < 24h`; ngoài cửa sổ trả về danh sách tag khả dụng theo config; không có tag phù hợp → `SendBlocked`.
10. `messenger_adapter.py`: `send`, `typing_on`, `handoff` = `pass_thread_control` tới app inbox (`config.handoff.messenger_takeover_app_id`), `take_back` = `take_thread_control`.
11. `instagram_adapter.py`: `send` dùng chung `send_api`; `handoff` dùng **Conversation Routing** theo tài liệu verify ở bước 2 (không dùng Handover Protocol).
12. `adapter_registry.py` + sửa `handoff_service.py`: khi handoff → đổi trạng thái, gọi `adapter.handoff()`, ghi `handoff_event(notified_at, notify_result)`, enqueue notifier.
13. `process_inbound_message.py`: worker gọi orchestrator P3 rồi `adapter.send()`; lỗi gửi → retry backoff giới hạn; hết lượt → ghi `handoff_event(triggered_by='tool', reason='send_failed')` + notify admin.
14. `retry_unanswered.py` (cron 5 phút): tìm `message(role=user)` chưa có phản hồi sau n phút và hội thoại vẫn `active` → enqueue lại (chống mất tin khi worker chết).
15. Tin không hỗ trợ (sticker/voice/video/tin quá dài): trả template từ config, **không** gọi LLM.
16. Admin: màn Kênh thêm nút "kiểm tra kết nối" (gọi Graph API `/me`), "subscribe webhook fields", hiển thị `token_expires_at` và cảnh báo sắp hết hạn.
17. Xoá `meta_stub_router.py`; cập nhật `docker/Caddyfile` nếu đường dẫn webhook đổi.
18. Kiểm thử thật ở dev mode với tài khoản tester: 1 hội thoại chốt đơn đầy đủ trên Messenger, 1 trên Instagram; thử handoff, thử gửi ngoài cửa sổ 24h.

## Todo List

- [x] 1. Chốt kênh notify CSKH + thiết kế `Notifier` interface — **Telegram**, chốt 2026-08-21
- [x] 2. Verify Graph API version, danh sách message tag, scope Conversation Routing — `reports/verify-260821-1528-meta-graph-tags-conversation-routing.md`
- [x] 3. `base_adapter` + `NormalizedMessage`
- [x] 4. Verify HMAC trên body thô
- [x] 5. Parser cho Messenger + Instagram (lọc echo/delivery/read)
- [x] 6. Webhook router (GET challenge + POST ≤5s trả 200)
- [x] 7. Dedup qua `inbound_event`
- [x] 8. Send API client + xử lý lỗi token/policy
- [x] 9. Kiểm cửa sổ 24h + message tag
- [x] 10. Messenger adapter (send/typing/handoff/take back)
- [x] 11. Instagram adapter (2 bậc, chọn bằng `handoff.instagram_mechanism`)
- [x] 12. Registry + hoàn thiện `handoff_service` + notifier
- [x] 13. Worker xử lý tin đến + retry gửi
- [x] 14. Cron quét tin chưa được trả lời (+ cron gửi lại notify — H8)
- [x] 15. Xử lý loại tin không hỗ trợ bằng template
- [x] 16. Admin: kiểm tra kết nối + subscribe + xem app nhận hội thoại + cảnh báo token hết hạn
- [x] 17. Xoá webhook stub P1
- [ ] 18. Kiểm thử thật trên tài khoản tester (Messenger + Instagram) — **chờ Meta app + HTTPS công khai**, chốt 2026-08-21 là làm code + test mock trước

## Kết quả thực hiện (2026-08-21)

**Test:** 485/485 pass toàn bộ suite (60 test mới cho phase này). `ruff check src tests` sạch.
Lỗi lint duy nhất còn lại nằm ở `migrations/env.py` — có từ trước phase này, không đụng tới.

### Phát hiện làm lệch plan

**Message tag `POST_PURCHASE_UPDATE` mà plan đề xuất đã chết.** Từ 2026-04-27, cả ba tag
`CONFIRMED_EVENT_UPDATE` / `ACCOUNT_UPDATE` / `POST_PURCHASE_UPDATE` trả error code 100.
Chỉ còn `HUMAN_AGENT` (7 ngày) và nó dành cho người thật soạn tin, không phải bot.
⇒ `channels.allowed_message_tags` mặc định RỖNG: ngoài cửa sổ 24h thì không gửi gì cả,
chuyển việc cho CSKH. Tính năng nhắc đơn ngoài cửa sổ ghi nợ (cần Utility Template).

### Hai bug do test bắt được

1. `uq_conversation_thread` là `(channel_id, external_thread_id)` không kèm status ⇒ hội thoại
   đã `closed` không thể tạo hội thoại mới cho cùng người. Sửa: **mở lại** hội thoại cũ thay vì
   tạo mới — đúng với thực tế Messenger (khách chỉ thấy MỘT thread).
2. Đọc `channel.id` sau `session.rollback()` làm object hết hạn → lazy-load ngoài greenlet →
   `MissingGreenlet` che mất lỗi thật. Sửa: đọc id trước khi vào `try`.

### Quyết định thiết kế đáng ghi

- **Instagram làm cả 2 bậc, chọn bằng config** (`handoff.instagram_mechanism`), mặc định `notify_only`
  (bậc B) vì scope Conversation Routing chưa xác nhận được. Bật bậc A chỉ cần publish config.
- **Chuyển quyền thất bại tự rớt về bậc B**, không bao giờ raise — khách không bị bỏ rơi vì API Meta lỗi.
- **`notified_at` chỉ đóng dấu khi gửi được thật.** Không gửi được thì để NULL cho cron
  `retry_handoff_notify` quét lại (H8).
- **`inbound_event.message_id`** mới: NULL = giao dịch ingest chết giữa chừng, mà Meta retry cùng `mid`
  sẽ bị unique constraint nuốt ⇒ cron báo ERROR cho người xử lý (H10).
- **Thông báo cho CSKH không mang nội dung tin của khách** — nó đi qua server bên thứ ba.

## Success Criteria

- Nhắn từ tài khoản tester vào Page → bot trả lời trong vài giây; toàn bộ hội thoại hiện trong admin với `channel_type='messenger'`.
- Meta gửi lại cùng `mid` (mô phỏng bằng script) → chỉ 1 dòng `message`, bot **không** trả lời 2 lần.
- Tin echo của Page không sinh phản hồi (kiểm bằng `llm_usage` không tăng).
- Chốt được 1 đơn end-to-end trên Messenger và 1 trên Instagram (tư vấn → đơn → QR → webhook → paid).
- Gõ từ khoá trong `handoff_keywords` → bot im, hội thoại chuyển `handoff_human`, quyền chuyển sang inbox Meta (CSKH trả lời được trong Business Suite), CSKH nhận thông báo, `handoff_event` có `notified_at`.
- Ngoài cửa sổ 24h: hệ thống **không** gửi tin thường; log ghi rõ lý do.
- Webhook p95 < 500ms (đo bằng log).
- Tắt worker → nhắn 1 tin → bật lại worker → cron `retry_unanswered` khiến bot vẫn trả lời (không mất tin).

### Test matrix

| Loại | Phạm vi |
|---|---|
| Unit | HMAC đúng/sai/thiếu header; parser (message, postback, echo, delivery, read, attachment, IG vs Messenger); `can_send` quanh mốc 24h |
| Integration (DB) | dedup theo `mid`; upsert conversation theo `(channel, sender)`; `last_customer_message_at` cập nhật đúng |
| Integration (HTTP mock) | Send API 200 / lỗi token / lỗi ngoài cửa sổ / 429; `pass_thread_control` gọi đúng tham số |
| E2E (dev mode, tài khoản tester) | 2 hội thoại chốt đơn (FB + IG), 1 handoff mỗi kênh |
| Chịu lỗi | worker tắt → cron cứu tin; webhook trả 200 cả khi xử lý nội bộ lỗi |

## Risk Assessment

| Rủi ro | Khả năng | Tác động | Giảm thiểu |
|---|---|---|---|
| App Review chưa duyệt khi tới phase | Trung bình | Cao (không phục vụ khách thật) | Dev mode 25 tester đủ hoàn thiện kỹ thuật (nghiệm thu P5); nộp App Review ở P7 — validate 2026-08-19 |
| Instagram Conversation Routing khác tài liệu/đòi scope mới | Trung bình | Trung bình | Verify ở bước 2; nếu vướng, tạm handoff kiểu "bot im + gắn nhãn + notify" (không chuyển quyền) và ghi nợ |
| Webhook trả chậm → Meta gỡ subscribe | Thấp | Rất cao | Handler chỉ ghi DB + enqueue; giám sát thời gian phản hồi; alert khi p95 > 2s |
| Vòng lặp bot tự trả lời chính nó (echo) | Trung bình | Cao (đốt token) | Lọc `is_echo` + test khẳng định + trần `max_bot_replies` |
| Token Page hết hạn giữa chừng | Trung bình | Cao | Lưu `token_expires_at`, cảnh báo sớm trên admin, notify admin khi Send API trả lỗi token |
| Vi phạm chính sách nhắn ngoài 24h | Thấp | Rất cao (khoá app) | Chặn ở `messaging_window`, chỉ dùng tag đã verify, mặc định tắt tính năng nhắc đơn |
| Trùng tin do Meta retry | Cao | Trung bình | `inbound_event` unique |

**Rollback plan:** tắt `channel.is_enabled` cho Messenger/Instagram (bot ngừng trả lời ngay, không cần deploy) → unsubscribe webhook trên App Dashboard nếu cần dừng hẳn → revert commit. Hội thoại đã có vẫn nằm trong DB, CSKH tiếp tục trả lời trong Business Suite. Không có migration phá huỷ dữ liệu.

## Security Considerations

- Verify `X-Hub-Signature-256` trên **body thô**, so sánh hằng thời gian; sai chữ ký → 403, không ghi gì.
- `verify_token` và app secret nằm ở env; page/IG token nằm trong `channel.credentials_encrypted`.
- Không tin `sender.id` để suy quyền: mọi hội thoại bị ràng vào `channel_id` của Page đang phục vụ.
- Không log token, không log nội dung tin nhắn ở mức INFO; payload chỉ log khi lỗi và đã che.
- Rate limit riêng cho endpoint webhook (chống flood giả mạo dù có chữ ký).
- Khi chuyển quyền cho người thật, bot **tuyệt đối không** gửi tin nữa cho tới khi `take_thread_control` — kiểm ở tầng `handle_incoming_message` (guard 3a của P3).

## Hardening Red Team (áp dụng 2026-08-19)

Từ phân xử `reports/redteam-adjudication-consolidated.md`.

### H10 — Biên transaction webhook Meta (chống mất tin vĩnh viễn)
- `inbound_event` (dedup) + upsert `conversation` + insert `message` phải nằm trong **MỘT transaction**. Enqueue xử lý **CHỈ SAU khi commit** (không enqueue trước commit → tránh worker đọc message chưa commit).
- Nếu crash làm `inbound_event` đã commit nhưng `message` chưa → Meta retry cùng `mid` sẽ bị dedup nuốt ⇒ **`retry_unanswered` cron phải quét thêm `inbound_event` KHÔNG có `message` tương ứng** và xử lý lại (không chỉ dựa vào dòng `message`). Sửa Requirements + Implementation Steps tương ứng.

### H8 — notify_handoff có trạng thái + cron cứu
- `handoff_event.notified_at`/`notify_result` (đã có ở P3) + **cron mới quét `handoff_event WHERE notified_at IS NULL`** để gửi lại notify (task `notify_handoff` rớt không được để khách treo `handoff_pending` vĩnh viễn). Tuân theo retry/DLQ policy Taskiq đã chốt ở P1.

### M21 — P5 sở hữu migration cột cơ chế handoff (sau verify)
- Migration của P5 (0004) thêm cột cơ chế handoff (`messenger_takeover_app_id` + cột phụ thuộc cơ chế) — đặt **SAU bước 2 verify Conversation Routing của Instagram**, không front-load ở 0001. Thêm vào "Bảng/cột thêm" + Related Code Files + Implementation Steps.

### F8 — Success Criteria dạng bậc thang + sửa nuance
- Sửa mô tả: Instagram **không phải "đã ngừng hoàn toàn"** — chính xác là "lời gọi Handover cũ vẫn chạy; app mới dùng Conversation Routing" (researcher-02 §1.5). Giữ Handover Protocol như phương án đệm nếu Routing vướng.
- Success Criteria viết **2 bậc**:
  - **Bậc A (mục tiêu):** Instagram chốt đơn + chuyển quyền qua Conversation Routing end-to-end.
  - **Bậc B (đạt tối thiểu, ghi nợ):** nếu App Review/scope chưa cấp kịp → bot im + gắn nhãn + notify (không chuyển quyền); phase **vẫn pass ở bậc B**, nợ ghi vào roadmap.
- Câu hỏi scope IG (researcher-02 Q5) phải trả lời **khi soạn hồ sơ review ở P2**, không để tới P5 mới phát hiện phải nộp thêm scope (một vòng review nữa).

### H13 — App Review là cổng launch (không phải cổng kỹ thuật)
- Ghi rõ: duyệt App Review thật = cổng **launch khách thật**; dev mode (25 tester) = mốc nghiệm thu kỹ thuật của P5. Tiên quyết hồ sơ (HTTPS công khai, privacy policy, data-deletion callback) do P1/P2 lo (xem P1/P2 Hardening H13), không dồn về P5/P7.

## Next Steps

- **Chặn:** không chặn phase nào; P6 và P7 chạy được song song sau khi P5 xong phần adapter.
- **Theo dõi:** hạn dùng token Page; thay đổi chính sách Meta (đọc changelog định kỳ — Instagram vừa đổi cơ chế handoff 8/2026, khả năng còn đổi tiếp).
- **Ghi nợ nếu có:** Zalo OA / TikTok chỉ mới có chỗ cắm adapter, chưa triển khai.
