# Verify 2026-08-21 — Haravan `POST /orders` + SePay QR/webhook

Đóng bước 3 và bước 4 của `plans/260819-1659-ai-sales-agent-platform/phase-03-agent-core-orders-payment.md`.
Tất cả đều chạy thật trên store dev; doc Haravan **không** có ví dụ payload tạo đơn nên phần này là kết quả
thực nghiệm, không phải trích doc.

Script: `scripts/verify-haravan-order-create.py` (mặc định chỉ dò quyền; `--create` mới tạo đơn thật).

## 1. Quyền của token

`GET /orders/count.json` → `200 {"count":150}`. Token hiện tại **đã có** scope đọc lẫn ghi đơn
(`POST /orders.json` thành công), không cần cấp lại quyền.

## 2. Hai lần thử tạo đơn — lần đầu MẤT SẠCH thông tin khách

| Đơn | Payload gửi | Kết quả |
|---|---|---|
| `#10155` (id 1834091309) | `customer{first_name,last_name,phone}` + `billing_address{name,phone,address1}` | **Tạo được nhưng hỏng.** Haravan gán đơn vào customer dùng chung `guest@haravan.com` (id 1170564273), `billing_address.name = " "`, `phone = null`, `address1 = null`. Đơn 850.000đ mà shop không biết giao cho ai. |
| `#10156` (id 1834092140) | thêm `email` ở **cả** cấp order lẫn `customer`, và gửi **cả** `billing_address` lẫn `shipping_address` đầy đủ | **Đúng.** `customer.first_name='Test'`, `last_name='AI Agent'`, `phone='0900000000'`, `email` đúng, `shipping_address.address1='So 1 Duong Test'`, `phone` đúng. |

### 2.1 Kết luận bắt buộc cho `haravan_push.py`

1. **`email` là chìa khoá.** Thiếu `email`, Haravan không tạo customer mới mà rơi về customer khách vãng lai
   dùng chung, rồi **ghi đè** địa chỉ trong payload bằng địa chỉ rỗng của customer đó. Không có lỗi, không có
   cảnh báo — chỉ mất dữ liệu. Đây là lý do bước verify này không được bỏ qua.
   Hệ quả: đơn từ chat không có email thật ⇒ sinh email placeholder ổn định theo số điện thoại
   (vd `{phone}@no-email.local`), để mỗi khách vẫn ra một customer riêng.
2. **Phải gửi cả `billing_address` và `shipping_address`.** Gửi mỗi `billing_address` là mất luôn.
3. **`province` / `district` / `ward` bị bỏ nếu gửi tên chữ.** Gửi `"Hồ Chí Minh"` / `"Quận 1"` /
   `"Phường Bến Nghé"` → trả về `null` cả ba. Đơn `#10154` (đến từ Zalo) có đủ ba trường **kèm**
   `province_code="BV"`, `district_code="BV547"`, `ward_code="26506"` ⇒ Haravan khớp theo **mã**, không theo tên.
   P3 chỉ thu địa chỉ dạng văn bản tự do từ chat nên **không map ba trường này**; toàn bộ địa chỉ đi vào
   `address1`. Muốn đủ tỉnh/quận/phường thì phải có bảng mã địa giới — để P4/P5 nếu cần.
4. **`name` do Haravan tự ghép `"{last_name} {first_name}"`.** Gửi `first_name='Test'`, `last_name='AI Agent'`
   → trả về `"AI Agent Test"`; trường `name` mình gửi bị bỏ qua. ⇒ Mapper đặt **toàn bộ họ tên vào
   `last_name`**, để `first_name` rỗng, thì tên hiển thị đúng nguyên văn.
5. Đơn tạo ra mặc định `financial_status='pending'`, `confirmed_status='unconfirmed'`,
   `fulfillment_status='notfulfilled'`, `currency='VND'`, và tự sinh một `transaction` `kind='pending'`
   đúng bằng tổng tiền. Giá dòng hàng do Haravan tự đọc từ `variant_id` — **không gửi giá**, đúng nguyên tắc
   "giá không bao giờ đi từ ngoài vào".
6. `source` / `source_name` gửi lên **không** được ghi nhận (trả `null`). Muốn đánh dấu đơn đến từ bot thì
   dùng `note` hoặc `tags`, không dùng `source`.

### 2.2 Việc phải làm bằng tay

Hai đơn test `#10155` và `#10156` là **đơn thật trên store**, tổng 850.000đ mỗi đơn, đang giữ tồn kho của
biến thể `KMVH260121.M`. Cần vào admin Haravan **huỷ cả hai**.

## 3. SePay

### 3.1 QR — `https://qr.sepay.vn/img` (đo 2026-08-21)

Không cần API key, không cần gọi API: dựng URL **là** sinh QR. Query: `acc`, `bank`, `amount`, `des`, `template`.

| `template` | Kết quả |
|---|---|
| `compact` | 200 `image/png`, **19.200 byte** — bản có kèm thông tin tài khoản |
| `qronly` | 200 `image/png`, **2.264 byte** — chỉ ô QR |
| `compact2` | 200 `image/png`, 5.236 byte |
| `print` | 200 `image/png`, 5.236 byte |
| chuỗi rác | 200 `image/png`, 5.236 byte |
| bỏ hẳn `template` | 200 `image/png`, 5.236 byte |

**Phát hiện:** `compact2`, `print` và một chuỗi rác cho ra **cùng một ảnh 5.236 byte** với khi không truyền
`template` gì cả ⇒ SePay **không nhận** `compact2`, nó lặng lẽ rơi về mặc định. Config hiện tại
(`payment.qr_template = "compact2"`) vì vậy đang là "mặc định" chứ không phải cái admin tưởng.
⇒ Đổi default sang `compact` (bản dự án cũ đã chạy thật) và **giới hạn giá trị hợp lệ ở `compact|qronly`**
để một typo không âm thầm biến thành template khác.

### 3.2 Webhook — xác thực và payload

Theo `docs.sepay.vn/tich-hop-webhooks.html`: SePay hỗ trợ **HMAC-SHA256, API Key, OAuth 2.0, hoặc không xác thực**.
Định dạng API Key: header `Authorization: Apikey <secret>`.

- C5 (chỉ chấp nhận HMAC) **khả thi** — SePay có HMAC-SHA256, không mâu thuẫn thực tế.
- Config đã sẵn `payment.webhook_auth_mode ∈ {hmac, api_key, both}`, default `hmac`. Giữ nguyên; `api_key` là
  đường lui phải admin bật tay.
- Payload (khớp y hệt schema dự án cũ `sepay-webhook-schema.ts`):
  `id`, `gateway`, `transactionDate`, `accountNumber`, `subAccount`, `code`, `content`, `transferType`,
  `description`, `transferAmount`, `accumulated`, `referenceCode` — **camelCase**.
- Retry: tối đa **7 lần trong 5 giờ**, giãn cách theo Fibonacci; timeout kết nối 5s, phản hồi 30s.
  Coi là thành công khi endpoint trả 200/201 **kèm body `{"success": true}`** trong 30s.
  ⇒ Handler phải trả đúng body đó, không phải 200 rỗng.

### 3.3 Chưa verify được

Chưa có tài khoản SePay / `SEPAY_WEBHOOK_SECRET` ⇒ **chưa bắn được webhook thật**. Cách ký HMAC cụ thể
(ký cái gì, header tên gì, encoding) lấy từ doc chứ chưa đối chứng bằng request thật. Hàm xác thực vì vậy được
viết tách riêng, có test bằng payload mô phỏng (`scripts/simulate-sepay-webhook.py`), và **phải chạy lại một lần
với webhook thật trước khi lên production**.

## Chưa giải quyết

- Huỷ tay đơn `#10155`, `#10156` trên Haravan admin.
- Xác thực HMAC của SePay chưa đối chứng bằng request thật.
- Chưa có bảng mã tỉnh/quận/phường ⇒ đơn đẩy sang Haravan chỉ có `address1`.
