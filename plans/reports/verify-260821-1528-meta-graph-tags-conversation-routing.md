# Verify — Meta Graph API version, message tags, Conversation Routing

**Ngày:** 2026-08-21
**Phạm vi:** Bước 2 của `phase-05-meta-channels-handoff.md` — kiểm chứng tại thời điểm làm, trước khi viết adapter.
**Kết luận ngắn:** 1 giả định trong plan đã **sai** (message tag `POST_PURCHASE_UPDATE`), phần còn lại giữ nguyên hướng.

---

## 1. Phiên bản Graph API

| Version | Phát hành | Hết hạn |
|---|---|---|
| v26.0 | 2026-07-29 | chưa xác định |
| v25.0 | 2026-02-18 | 2028-07-29 |

- Nguồn: <https://developers.facebook.com/docs/graph-api/changelog/versions/> (đọc 2026-08-21).
- **Quyết định:** mặc định `channels.meta_api_version = "v25.0"` — còn hiệu lực tới 2028-07-29, tài liệu ổn định, đã qua giai đoạn breaking-change đầu. v26.0 mới 3 tuần tuổi và có báo cáo breaking change ở Marketing API.
- Đây là **giá trị cấu hình**, đổi bằng publish config chứ không cần deploy.

## 2. Message tag — GIẢ ĐỊNH TRONG PLAN ĐÃ CHẾT

Plan (§Key Insights) đề xuất dùng `POST_PURCHASE_UPDATE` cho kịch bản nhắc đơn chưa thanh toán. **Không dùng được nữa.**

> "Effective April 27th, 2026, all API requests containing the Message Tags
> `CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE`, and `POST_PURCHASE_UPDATE` will
> receive error code 100."
> — <https://developers.facebook.com/documentation/business-messaging/messenger-platform/send-messages> (đọc 2026-08-21)

### Còn lại gì

| Tag | Trạng thái | Cửa sổ | Dùng được cho dự án này? |
|---|---|---|---|
| `HUMAN_AGENT` | Còn hiệu lực | 7 ngày | Có — nhưng **chỉ khi người thật soạn tin**, không phải bot |
| `CONFIRMED_EVENT_UPDATE` | Chết 2026-04-27 | — | Không |
| `ACCOUNT_UPDATE` | Chết 2026-04-27 | — | Không |
| `POST_PURCHASE_UPDATE` | Chết 2026-04-27 | — | Không |

Meta hướng dẫn chuyển sang **Utility Templates / Marketing Messages API** — hai thứ này có chi phí và quy trình duyệt riêng, nằm ngoài phạm vi P5.

### Hệ quả cho thiết kế

1. `messaging_window.can_send()` mặc định: ngoài 24h ⇒ **không gửi**, ghi log + chuyển việc cho CSKH. Không có đường vòng cho bot.
2. Danh sách tag cho phép là **config** (`channels.allowed_message_tags`), mặc định `[]` (rỗng = cấm hoàn toàn). Ai muốn bật `HUMAN_AGENT` phải tự chịu trách nhiệm chính sách và phải là luồng người thật.
3. Tính năng "nhắc đơn chưa thanh toán ngoài cửa sổ 24h" — **ghi nợ, không làm ở P5**. Muốn làm phải qua Utility Template, là một hạng mục riêng.

## 3. Handover Protocol / Conversation Routing

### Messenger (Facebook)

- Handover Protocol còn hoạt động bình thường.
- Endpoint xác nhận: `POST /{page-id}/pass_thread_control`
  — tham số: `recipient` (object, bắt buộc), `target_app_id` (numeric string, tuỳ chọn), `metadata` (string, tuỳ chọn).
  Nguồn: <https://developers.facebook.com/docs/graph-api/reference/page/pass_thread_control/> (đọc 2026-08-21).
- `take_thread_control`, `request_thread_control`, `secondary_receivers` cùng họ endpoint.
- **CHƯA KIỂM CHỨNG ĐƯỢC:** app id của Page Inbox (giá trị `263902037430900` lưu truyền rộng rãi trong cộng đồng nhưng không tìm thấy trong tài liệu chính chủ — trang `docs/messenger-platform/reference/handover-protocol` trả HTTP 500 ở cả 2 lần thử).
  ⇒ Xử lý: để thành cấu hình `handoff.messenger_takeover_app_id`, mặc định là giá trị lưu truyền đó, và bổ sung endpoint admin đọc `GET /me/secondary_receivers` để lấy app id **thật** từ chính Page của shop khi có credentials. Không chôn cứng.

### Instagram

- Handover Protocol **đã ngừng hỗ trợ cho app mới**, thay bằng **Conversation Routing**; lời gọi cũ vẫn chạy (khớp với đính chính F8 trong plan).
- Conversation Routing gán quyền theo **entry point** (Default App cho DM tự nhiên, Marketing App cho tin từ quảng cáo), thao tác qua Pass Control / Release Control.
- **Chuyển sang Conversation Routing là thao tác một chiều — Meta không cho quay lại Handover Protocol.**
  Nguồn: tài liệu Sprinklr/Manychat về Conversation Routing for Instagram (đọc 2026-08-21). Tài liệu chính chủ Meta cho IG handover trả HTTP 404/500.
- **CHƯA KIỂM CHỨNG ĐƯỢC:** scope bổ sung cho Conversation Routing (câu hỏi Q5 của researcher-02). Không xác nhận được từ tài liệu chính chủ vì trang lỗi.

### Hệ quả cho thiết kế — chốt làm cả 2 bậc, chọn bằng config

`handoff.instagram_mechanism`:

| Giá trị | Hành vi |
|---|---|
| `notify_only` (**mặc định**) | Bậc B: bot im + đổi trạng thái + gắn nhãn + notify. Không gọi API chuyển quyền. |
| `conversation_routing` | Bậc A: gọi thêm `pass_thread_control` trên host Instagram. |

Gọi API chuyển quyền thất bại ⇒ **tự rớt về bậc B** (hội thoại vẫn chuyển `handoff_human`, vẫn notify), ghi lý do vào `handoff_event.notify_result`. Không bao giờ để khách treo vì API Meta lỗi.

## 4. Host Graph API khác nhau giữa 2 luồng Instagram

| Luồng | Host | Scope |
|---|---|---|
| IG liên kết với Facebook Page (luồng dự án này dùng) | `graph.facebook.com` + page access token | `pages_messaging` |
| IG với Instagram Login (độc lập) | `graph.instagram.com`, endpoint `/me/messages` | `instagram_business_basic`, `instagram_business_manage_messages` |

Nguồn: <https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/messaging-api/> (đọc 2026-08-21).

⇒ Base host là **cấu hình** (`channels.meta_graph_base`, `channels.instagram_graph_base`), không chôn cứng, để đổi luồng không cần deploy.

## 5. Kênh thông báo CSKH (bước 1)

**Đã chốt 2026-08-21: Telegram bot.** Lý do: dựng nhanh (chỉ cần bot token + chat_id), không phụ thuộc SMTP, gửi tức thì, không rơi vào spam.

Thiết kế cho phép cắm thêm: `Notifier` protocol + registry theo `type`, `handoff.notify_targets` là danh sách `{type, target}` để mai mốt thêm `email` / `zalo` chỉ là thêm một module.

---

## Câu hỏi chưa giải quyết

1. App id của Page Inbox chưa xác nhận từ tài liệu chính chủ — cần chạy `GET /me/secondary_receivers` trên Page thật để lấy giá trị đúng (đã có nút trên màn admin).
2. Conversation Routing của Instagram có đòi scope mới không — chưa xác nhận được, tài liệu Meta lỗi server. Phải trả lời khi soạn hồ sơ App Review (theo plan là ở P2), không để tới lúc launch mới phát hiện thiếu scope.
3. Tính năng nhắc đơn ngoài cửa sổ 24h qua Utility Template / Marketing Messages API — chi phí và quy trình duyệt chưa khảo sát.
