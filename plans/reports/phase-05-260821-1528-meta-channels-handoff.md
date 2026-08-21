# Phase 05 — Kênh Messenger/Instagram + bàn giao CSKH

**Ngày:** 2026-08-21
**Trạng thái:** hoàn thành phần kỹ thuật. Bước 18 (E2E dev mode với tài khoản tester) ghi nợ — chưa có Meta app thật.
**Test:** 491/491 pass toàn bộ suite (~70 test mới). `ruff check src tests` sạch.

---

## 1. Làm được gì

Bot giờ trả lời được trên Facebook Messenger và Instagram DM, dùng **đúng một** pipeline agent với web widget (C3 — không có nhánh riêng cho từng kênh), và bàn giao được cho người thật.

Luồng đầy đủ:

```
Meta → POST /api/webhooks/meta
       verify HMAC (body thô) → parse → lọc echo/delivery/read
       ↓ tìm/tạo conversation (transaction riêng — xem 8b)
       ↓ MỘT transaction: inbound_event (dedup theo mid) + message + link message_id
       ↓ COMMIT rồi mới enqueue
       worker: guard → RAG → LLM → tool  (orchestrator P3, dùng chung)
       ↓
       kiểm cửa sổ 24h → Send API
       ↓ nếu bàn giao
       pass_thread_control (Messenger) / config (Instagram) + Telegram cho CSKH
```

## 2. Phát hiện làm lệch plan — message tag đã chết

Plan đề xuất dùng `POST_PURCHASE_UPDATE` để nhắc đơn ngoài cửa sổ 24h. Kiểm chứng ngày 2026-08-21 cho thấy **không dùng được nữa**: từ 2026-04-27, cả `CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE` và `POST_PURCHASE_UPDATE` đều trả error code 100. Chỉ còn `HUMAN_AGENT` (7 ngày), và tag đó dành cho **người thật** soạn tin, không phải bot.

Chi tiết + nguồn: `verify-260821-1528-meta-graph-tags-conversation-routing.md`.

**Hệ quả:** `channels.allowed_message_tags` mặc định **rỗng**. Ngoài cửa sổ 24h hệ thống không gửi gì cả — ghi log, chuyển việc cho CSKH. Tính năng nhắc đơn ngoài cửa sổ **ghi nợ**, muốn làm phải qua Utility Template / Marketing Messages API (có chi phí và quy trình duyệt riêng).

Đây là lựa chọn an toàn có chủ đích: gửi sai ngoài cửa sổ không phải lỗi để retry, mà là vi phạm chính sách, và giá phải trả là app bị hạn chế hoặc khoá.

## 3. Instagram — làm cả 2 bậc, chọn bằng config

Meta đã bỏ Handover Protocol cho app Instagram mới, thay bằng Conversation Routing, và **chuyển sang là một chiều**. Scope bổ sung mà Routing đòi thì không xác nhận được từ tài liệu chính chủ (trang của Meta trả 404/500 ở cả hai lần thử).

Nên adapter ship cả hai bậc, chọn bằng `handoff.instagram_mechanism`:

| Giá trị | Hành vi |
|---|---|
| `notify_only` (**mặc định**) | Bậc B: bot im + đổi trạng thái + notify CSKH. Không gọi API. |
| `conversation_routing` | Bậc A: gọi thêm `pass_thread_control`. |

Bật bậc A khi có scope = **publish config**, không cần deploy. Và gọi API thất bại thì **tự rớt về bậc B** chứ không raise — khách không bị bỏ rơi vì Meta lỗi.

## 4. Hai bug do test bắt được

**4.1 — Hội thoại đã đóng không mở lại được.**
`uq_conversation_thread` là `(channel_id, external_thread_id)`, không kèm status. Code ban đầu bỏ qua hội thoại `closed` khi tìm rồi tạo mới → vi phạm unique constraint, sự kiện bị nuốt.

Sửa: **mở lại** hội thoại cũ thay vì tạo mới. Đúng với thực tế Messenger — khách chỉ thấy MỘT thread, và tạo hai dòng sẽ làm màn admin nói khác cái khách nhìn thấy. Hội thoại đang do người thật giữ (`handoff_*`) thì để nguyên, không kéo bot vào.

**4.2 — Lỗi thật bị che.**
Đọc `channel.id` sau `session.rollback()` làm object hết hạn → SQLAlchemy lazy-load ngoài greenlet → `MissingGreenlet`, che mất `IntegrityError` gốc. Sửa: đọc id ra biến trước khi vào `try`.

**4.3 — Một sửa nữa từ test:** `typing_on` đi qua cùng endpoint `/messages` nên cũng dính luật 24h. Giờ nó kiểm cửa sổ trước, không bắn call chắc chắn bị Meta từ chối.

## 5. Chống mất tin (H10) và chống bỏ rơi khách (H8)

**H10 — biên transaction.** `inbound_event` + `message` nằm trong MỘT transaction, enqueue **chỉ sau commit**. (Hội thoại được tạo ở transaction riêng trước đó — lý do ở mục 8b: một hội thoại rỗng thì vô hại, còn để nó kéo dòng dedup rollback theo là mất tin vĩnh viễn.) Thêm cột `inbound_event.message_id`: NULL nghĩa là giao dịch ingest chết giữa chừng — và vì Meta retry cùng `mid` sẽ bị unique constraint nuốt, cron `retry_unanswered` quét riêng những dòng đó và báo ERROR cho người xử lý. Không tự sửa được, nên nói thẳng thay vì im lặng.

**H8 — notify có trạng thái.** `notified_at` **chỉ** đóng dấu khi gửi được thật. Không gửi được thì để NULL, cron `retry_handoff_notify` (5 phút/lần, bỏ cuộc sau 24h và báo ERROR) gửi lại.

**Webhook luôn trả 200** kể cả khi code mình lỗi — vì 500 làm Meta gỡ subscribe trong vòng một giờ và Messenger của shop tắt ngóm. Hai cron ở trên là cái làm cho quyết định đó trung thực chứ không phải giấu lỗi.

## 6. Bảo mật

- HMAC verify trên **body thô** (`Request.body()`), so sánh hằng thời gian. Thiếu app secret = từ chối tất cả, không phải bỏ qua kiểm tra.
- Sai chữ ký → 403, **không ghi gì**, kể cả log payload.
- Page token: mã hoá trong `channel.credentials_encrypted`, đi qua query param, không bao giờ vào log hay body. Mọi chuỗi lỗi lưu vào `channel.last_error` hoặc trả về UI đều qua `scrub_token()` trước. URL Telegram cũng không log vì nó chứa bot token.
- `sender_id` **không** dùng để suy quyền — kênh được tìm bằng `recipient_id` (Page nhận tin).
- Nội dung tin của khách không đi vào thông báo Telegram: nó qua server bên thứ ba, CSKH mở hội thoại trong admin mà đọc.
- 3 endpoint admin mới (`test-connection`, `subscribe`, `secondary-receivers`) đều `RequireAdmin` — cùng mức tin cậy với việc đặt token.

## 7. Cấu hình động (không fix cứng)

Section `channels` mới + `handoff` mở rộng. Những thứ đáng chú ý là **cấu hình chứ không phải hằng số**:

| Giá trị | Vì sao là config |
|---|---|
| `channels.meta_api_version` (`v25.0`) | v26.0 đã ra 2026-07-29; nâng là publish config |
| `channels.allowed_message_tags` (rỗng) | Bật tag là quyết định chính sách của shop, có rủi ro |
| `channels.meta_graph_base` / `instagram_graph_base` | IG-liên-kết-Page và IG-Login dùng host khác nhau |
| `handoff.messenger_takeover_app_id` | Giá trị lưu truyền rộng rãi nhưng KHÔNG có trong tài liệu Meta — nút admin đọc `secondary_receivers` để lấy số thật |
| `handoff.instagram_mechanism` | Bậc A/B, đổi khi có scope |
| `channels.unsupported_message_reply` | Lời của shop |

Ngoại lệ có chủ đích: cửa sổ 7 ngày của `HUMAN_AGENT` **không** phải config — đó là giới hạn Meta công bố, nới ra không làm Meta chấp nhận, chỉ làm mình gửi tin biết chắc sẽ bị từ chối.

## 8. Tiết kiệm token

- Echo bị lọc ở parser → bot không tự trả lời chính nó (vòng lặp đốt token hai chiều).
- Delivery/read receipt bị lọc → không trả lời hai lần.
- Sticker/voice/video trả template từ config, **không** gọi LLM.
- Tin trùng `mid` bị dedup → không tốn lượt model thứ hai.

## 8b. Vá sau code review

Code review sau khi hoàn thành bắt thêm mấy lỗi thiệt, đã vá và có test:

### Nghiêm trọng

**Bot nói đè lên người thật.** Nhánh trả lời template (sticker/voice) đi tắt qua orchestrator nên không qua guard 1. Khách gửi sticker trong lúc CSKH đang trả lời trong Business Suite thì bot chen ngang. Vá: kiểm `conversation.status` ngay trong worker, áp cho cả `typing_on`.

**Race tạo hội thoại làm mất tin vĩnh viễn.** Hai tin đầu tiên của cùng một khách tới cùng lúc: bên thua vi phạm `uq_conversation_thread`, kéo luôn dòng `inbound_event` rollback theo. Mà webhook đã trả 200 rồi, nên Meta retry cùng `mid` không bao giờ tới — tin biến mất, và cron cứu tin cũng không thấy (không có `message`, cũng không có `inbound_event` mồ côi).

Vá: **tách việc tạo hội thoại ra khỏi transaction chống-mất-tin**, commit riêng, bắt `IntegrityError` rồi đọc lại. Hội thoại rỗng thì vô hại; tin nhắn mất mới là thảm hoạ. Transaction H10 giờ chỉ còn `inbound_event` + `message`.

Thử `SAVEPOINT` trước nhưng không được: lỗi flush làm hỏng luôn transaction ngoài (`PendingRollbackError`).

**Rate limit toàn cục làm Meta gỡ subscribe.** `/api/webhooks/meta` rơi vào bucket công khai 60 req/phút/IP. Meta gửi từ một nhóm IP nhỏ — mỗi 429 là một lần giao tin thất bại, một giờ như vậy là bị gỡ subscribe và Messenger của shop tắt ngóm. Vá: bucket riêng `limits.rate_limit_webhook_per_minute` (mặc định 6000). Các request này đã được HMAC xác thực rồi, nên ngưỡng ở đây là chống flood chứ không phải kiểm soát truy cập.

### Vừa

- **Cron tự bỏ đói mình:** hội thoại web không có adapter nên không bao giờ gửi được, mà query là `ORDER BY id LIMIT n` — mấy dòng kẹt vĩnh viễn nằm đầu mọi lượt quét, chặn mất tin thiệt sự cần cứu. Vá: chỉ quét kênh có adapter.
- **Sticker bị cứu thành lượt gọi LLM:** `_requeue` luôn truyền `is_unsupported=False`. Vá: suy lại từ dấu `[...]` trong transcript.
- **Token có thể lọt lên UI:** Graph API để token trong query string; `channel.last_error` được lưu **và** hiển thị trong admin. Comment trong model còn ghi "đã che token" trong khi chẳng có gì che. Vá: `scrub_token()` ở mọi chỗ lưu/trả về.
- **`DEFAULT_WORKSPACE_ID = 1` chôn cứng** trong 2 router mới → đọc nhầm config của tenant khác. Vá: lấy từ chính dòng dữ liệu.
- **Quét `abandoned` không có LIMIT** → log lại vô hạn cùng mấy dòng không gửi được.

### Hoàn thiện 2 mục plan bị bỏ dở

- **Bước 15** — tin quá dài (`limits.max_message_chars`) giờ trả template `channels.too_long_message_reply`, không gọi model.
- **Bước 16** — ngưỡng cảnh báo token đọc từ `channels.token_expiry_warning_days`, tính ở server (`token_expiring_soon`) thay vì hằng số 14 chôn trong bundle JS.

### Còn để lại có chủ đích (cần anh quyết)

- **Tin tới giữa lượt đang chạy** có thể không ai trả lời: orchestrator gộp tin chờ *trước* khi gọi model, tin tới sau đó lọt khe, mà cron cũng không thấy vì đã có dòng assistant sau nó.
- **Reply commit trước khi gửi:** worker chết giữa hai bước để lại transcript nói bot đã trả lời mà khách không nhận được gì.
- **`over_budget_action=block` trên kênh Meta = bot im vĩnh viễn**, không notify ai. Trên web widget thì chấp nhận được, trên Messenger thì không.

Ba cái này cần quyết định thiết kế (thêm cột `delivered_at`? đổi hành vi budget?), vá vội sẽ sinh rủi ro gửi trùng.

## 9. Còn nợ

1. **Bước 18 — E2E dev mode.** Cần Meta app thật + URL HTTPS công khai (tunnel/VPS) để Meta gọi webhook. Code và test mock đã đủ; chỉ thiếu môi trường.
2. **App id của Page Inbox** chưa xác nhận từ tài liệu chính chủ. Đã có nút admin đọc `GET /me/secondary_receivers` để lấy giá trị thật khi có credentials.
3. **Scope Conversation Routing của Instagram** chưa xác nhận. Phải trả lời khi soạn hồ sơ App Review — để tới lúc launch mới phát hiện thiếu scope là mất thêm một vòng duyệt.
4. **Nhắc đơn ngoài cửa sổ 24h** — cần Utility Template / Marketing Messages API, chưa khảo sát chi phí.
5. **Zalo OA / TikTok** — mới có chỗ cắm adapter (`adapter_registry`), chưa triển khai.
6. **Lint `migrations/env.py`** — một lỗi sắp xếp import có từ trước phase này, không sửa để tránh phình diff.

## Câu hỏi cần quyết định

1. Khi nào dựng Meta app + HTTPS công khai để chạy bước 18?
2. Có làm tính năng nhắc đơn qua Utility Template không, hay bỏ hẳn kịch bản nhắc ngoài cửa sổ 24h?
