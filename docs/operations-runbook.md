# Hướng dẫn vận hành hệ thống

Tài liệu này mô tả cách vận hành, duy trì, và khắc phục sự cố hệ thống AI bán hàng đang chạy trên VPS.

**Mục đích:** Một người chưa từng làm quen với hệ thống có thể khởi động lại, sao lưu, khôi phục, xoay credential, và xử lý các sự cố thường gặp dựa vào tài liệu này mà không cần hỗ trợ kỹ thuật.

---

## Khởi động, dừng, khởi động lại

### Khởi động (lần đầu hoặc sau khi tất cả container dừng)

```bash
cd /app  # hoặc thư mục checkout của repo
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Chờ khoảng 10-15 giây để các container khởi động xong. Kiểm tra:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

Mỗi service (db, redis, api, worker, scheduler, caddy) phải có trạng thái `Up`. Nếu có service ở `Restarting`, xem log:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs <service-name>
```

**Lần đầu tiên:** Database cần khởi tạo schema từ Alembic. Script `deploy.sh` sẽ chạy bước này, nhưng nếu khởi động manual:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  run --rm api \
  alembic upgrade head
```

Xác nhận truy cập:

- Admin UI: `https://<domain>/admin` (yêu cầu đăng nhập)
- Health check: `curl https://<domain>/health` → `{"status":"ok"}`
- Ready check: `curl https://<domain>/ready` → `{"db":true,"redis":true}`

### Dừng

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml down
```

Tất cả container sẽ dừng. Dữ liệu trong volume PostgreSQL vẫn giữ nguyên.

**Cảnh báo:** Đừng dùng `docker compose down -v` — tùy chọn `-v` xóa volume, sẽ mất toàn bộ dữ liệu.

### Khởi động lại (restart một hoặc tất cả container)

Restart một service:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart api
```

Restart tất cả:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart
```

---

## Triển khai (Deploy)

### Quy trình chính

Chạy script deploy từ thư mục checkout:

```bash
scripts/deploy.sh
```

Script sẽ thực hiện theo **thứ tự bắt buộc**:

1. **Sao lưu cơ sở dữ liệu** → file `.dump.enc` (mã hoá)
2. **Dừng worker + scheduler** (tránh xung đột migration)
3. **Migrate schema** (`alembic upgrade head`)
4. **Khởi động lại api + worker + scheduler**
5. **Chạy smoke test** (kiểm tra các endpoint chính)

Nếu bất kỳ bước nào lỗi, script sẽ in ra lệnh khôi phục lại sao lưu và thoát với mã lỗi khác không.

**Ví dụ:**

```bash
$ scripts/deploy.sh
[13:45:22] Backing up database...
[13:45:45] Backup saved to backups/csai-prod-20260822T134545Z.dump.enc
[13:45:46] Stopping worker and scheduler...
[13:46:01] Running alembic upgrade head...
[13:46:15] Starting containers...
[13:46:30] Running smoke tests...
[13:46:45] ✓ All tests passed
```

### Tùy chọn

```bash
# Xem những lệnh sẽ chạy mà không thực thi thật
scripts/deploy.sh --dry-run

# Bỏ qua bước kéo code mới (dùng khi code đã sẵn sàng)
scripts/deploy.sh --skip-pull
```

### Rollback (quay lại phiên bản trước)

**Quy tắc an toàn:** Chỉ quay lại một tag (phiên bản) có **schema tương thích** với database hiện tại. Một migration làm hỏng tương thích (như thêm cột `NOT NULL` không có mặc định, hoặc xóa cột) không được rollback bằng cách đó — trong trường hợp đó, chỉ có khôi phục từ sao lưu là an toàn.

```bash
# Kiểm tra danh sách tag
git tag -l | sort -V

# Quay lại phiên bản cũ (nếu schema tương thích)
git checkout v1.2.3
scripts/deploy.sh

# Nếu không chắc schema tương thích, dùng khôi phục backup thay vì rollback code
scripts/restore-check.sh <tên-file-backup.dump.enc>
```

---

## Sao lưu và khôi phục

### Sao lưu thủ công

```bash
scripts/backup-db.sh
```

Script sẽ:
- Dump database bằng `pg_dump` (định dạng nén custom)
- Mã hoá dump bằng `openssl enc -aes-256-cbc` với passphrase
- Đẩy file mã hoá ra nơi lưu trữ ngoài máy (S3, ổ cứng khác, v.v. qua `rclone`)
- Giữ 14 bản gần nhất trên máy, xóa bản cũ hơn

**Cấu hình** (đặt trong `.env` trên server):

```bash
# Bắt buộc — passphrase để mã hoá dump
BACKUP_ENCRYPTION_PASSPHRASE_FILE=/secure/backup-passphrase.txt

# Tuỳ chọn — nơi đẩy backup
BACKUP_RCLONE_REMOTE=s3:my-bucket/backups

# Số bản giữ lại
BACKUP_RETAIN_COUNT=14

# Chỉ cho phép backup nằm local (không đẩy ra ngoài) nếu rclone lỗi
BACKUP_ALLOW_LOCAL_ONLY=0
```

**Đặc điểm bảo mật:**

- ✅ Dump **luôn luôn mã hoá** (bỏ lựa chọn). Sao lưu plaintext = lộ toàn bộ khách hàng.
- ✅ Passphrase đọc từ file (`BACKUP_ENCRYPTION_PASSPHRASE_FILE`), không từ biến môi trường (tránh lộ trong `ps aux`)
- ✅ Database password (`PGPASSWORD`) chuyển qua biến môi trường mà không qua command-line argument
- ✅ File plaintext luôn xoá ngay sau khi mã hoá xong (thông qua `trap`)

### Khôi phục (diễn tập khôi phục)

Script `restore-check.sh` khôi phục một bản backup vào database **tạm**, chạy kiểm tra, rồi xóa database tạm. Dùng **để kiểm tra** sao lưu có dùng được, không phải để phục hồi dữ liệu.

```bash
# Khôi phục bản mới nhất
scripts/restore-check.sh

# Khôi phục một bản cụ thể
scripts/restore-check.sh backups/csai-prod-20260822T134545Z.dump.enc
```

Script sẽ:
- Yêu cầu passphrase giải mã
- Tạo database tạm có tên chứa `restore_check` (bắt buộc — tránh vô tình xoá database thật)
- Restore schema + dữ liệu
- Kiểm tra Alembic revision có khớp hiện tại
- Đếm số dòng trong các bảng quan trọng (sanity check)
- In kết quả
- Xóa database tạm

**Kết quả thành công:** Tất cả check xanh, không có lỗi:

```
✓ Decryption successful
✓ Restore completed
✓ Alembic revision matches (current: 000f_...)
✓ Tables present: app_user (1), conversation (42), order (17), payment_transaction (5)
✓ pgvector extension present
```

**Ghi chép:** Hãy giữ một bản copy của kết quả kiểm tra lần đầu được diễn tập thành công dưới đây. Theo kế hoạch, diễn tập phải chạy thực tế ít nhất một lần, và kết quả cần lưu trữ:

| Ngày | Người thực hiện | Kết quả | Ghi chú |
|------|---|---|---|
| (Chưa diễn tập) | — | — | — |

---

## Xoay credential

### Toàn bộ khoá mã hoá (APP_ENCRYPTION_KEYS)

Hệ thống dùng Fernet multi-key rotation (các khoá cũ giữ lại để giải mã, khoá mới dùng để mã hoá).

**Tạo khoá mới:**

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Kết quả ví dụ: Ks9dK_2x7gH4jK_pLmN0qR_sTu1vW2xY3zAbCdEfGhI=
```

**Cập nhật:** Thêm khoá mới vào đầu danh sách `APP_ENCRYPTION_KEYS` trong `.env`:

```bash
# Trước
APP_ENCRYPTION_KEYS=old-key-1:old-key-2

# Sau
APP_ENCRYPTION_KEYS=new-key:old-key-1:old-key-2
```

Lưu `.env`, khởi động lại api:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart api
```

Toàn bộ credential kênh được giải mã bằng một trong các khoá cũ, rồi mã hoá lại bằng khoá mới trong lần lọc tương ứng. Không cần action thêm; các khoá cũ nằm lại để giải mã dữ liệu lịch sử.

### Token Meta (Facebook/Instagram)

**Đặc điểm:** Token hết hạn theo lịch (thường 60 ngày); có cảnh báo khi còn < 7 ngày.

**Làm mới token:**

1. Đăng nhập vào [Meta App Dashboard](https://developers.facebook.com/apps)
2. Chọn app, chọn tool "Graph API Explorer"
3. Lấy token mới (thường là "Get Access Token")
4. Vào admin UI: **Kênh** → chọn kênh Messenger hoặc Instagram → **Edit** → dán token mới → **Lưu**
5. Nút **Test connection** để xác nhận token hoạt động

Không cần deploy lại — token cập nhật ngay.

### Token Haravan

**Làm mới token:**

1. Đăng nhập vào [Haravan Partner Dashboard](https://partner.haravan.com)
2. Cấp token mới cho shop (thường ở **Xác thực** hoặc **API key**)
3. Vào admin UI: **Kênh** → **Haravan** (hoặc **Tích hợp**) → **Edit** → dán token mới → **Lưu**
4. Nút **Test connection** để xác nhận

**Chú ý:** Nếu token cũ vẫn còn hiệu lực, lưu cả hai — hệ thống sẽ thử lần lượt cho tới khi một cái thành công (fallback).

### Secret webhook SePay

**Làm mới secret:**

1. Liên hệ SePay để lấy secret mới
2. Cập nhật `.env` trên server:

```bash
SEPAY_WEBHOOK_SECRET=new_secret_here
```

3. Khởi động lại api:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart api
```

Webhook mới từ SePay sẽ được verify bằng secret này. Cố gắng hoàn thành trong khung thời gian đó để không mất sự kiện thanh toán.

### APP_SECRET_KEY

**Dùng cho:** Ký session cookie, CSRF token, v.v. Thay đổi sẽ khiến tất cả phiên admin hết hạn.

**Tạo khoá mới:**

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

**Cập nhật `.env` và khởi động lại:**

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml restart api
```

Tất cả admin phải đăng nhập lại.

---

## Cảnh báo (Alerts)

Hệ thống có **sáu cảnh báo tối thiểu** được kiểm tra bởi cron task `monitor_alerts` (chạy mỗi vài phút). Khi một điều kiện kích hoạt, thông báo được gửi tới Telegram (hoặc kênh được cấu hình).

### Danh sách cảnh báo

| # | Tên | Điều kiện | Hành động | Config |
|---|---|---|---|---|
| **(a)** | Worker chết | Heartbeat cũ > 10 phút | Gửi Telegram | `alerts.worker_heartbeat_stale_minutes` |

> **Quan trọng — cảnh báo (a) KHÔNG tự phát hiện được worker đang chết.** `monitor_alerts`
> bản thân nó là một task chạy trong worker, nên worker chết thì nó chết theo; nó chỉ mô tả được
> khoảng trống *sau khi* worker sống lại. Việc phát hiện theo thời gian thực phải do một prober
> **bên ngoài** đảm nhiệm — xem mục [Prober bên ngoài](#prober-ben-ngoai-phat-hien-worker-chet-theo-thoi-gian-thuc)
> ngay dưới đây.

### Prober bên ngoài (phát hiện worker chết theo thời gian thực)

`GET /health` (không cần đăng nhập) trả về:

```json
{ "status": "ok", "worker_heartbeat_age_seconds": 42.7 }
```

- `status` luôn là `ok` khi tiến trình API còn sống — **không** phụ thuộc DB hay Redis, để một sự cố
  Redis không làm orchestrator khởi động lại một API đang khoẻ.
- `worker_heartbeat_age_seconds` là số giây kể từ lần `monitor_alerts` chạy xong gần nhất. Worker
  chết ⇒ con số này tăng vô hạn.
- `null` nghĩa là **không xác định được** (Redis không tới được, hoặc worker chưa từng chạy).
  Prober phải coi `null` là *chưa biết*, **tuyệt đối không** coi là khoẻ.

Cấu hình prober (UptimeRobot, Better Uptime, hoặc cron trên host — bất kỳ thứ gì nằm NGOÀI stack này):

- Gọi `https://<tên-miền>/health` mỗi 5 phút.
- Báo động khi `worker_heartbeat_age_seconds > 600` hoặc bằng `null` hai lần liên tiếp.
- **Không** dùng `/api/admin/metrics` cho việc này: endpoint đó yêu cầu phiên admin nên prober
  thông thường không gọi được.

Ngưỡng và chu kỳ của bản thân cảnh báo (a) vẫn nằm trong `config.alerts`; `/health` chỉ báo số.
| **(b)** | Webhook lỗi liên tiếp | Lỗi > N lần/5 phút | Gửi Telegram | `alerts.webhook_error_threshold`, `webhook_error_window_minutes` |
| **(c)** | Chi phí LLM vượt trần | Tổng VND hôm nay > ngưỡng | Gửi Telegram | `alerts.daily_llm_cost_threshold_vnd` |
| **(d)** | Đĩa cạn | Dung lượng dùng > 80% | Gửi Telegram | `alerts.disk_usage_threshold_pct`, `disk_check_path` |
| **(e)** | Token Meta sắp hết | Còn < 7 ngày | Gửi Telegram | `channels.token_expiry_warning_days` |
| **(f)** | Tỷ lệ handoff tăng | > 40% conversation bàn giao/giờ | Gửi Telegram | `alerts.handoff_rate_threshold_pct`, `handoff_rate_window_minutes` |

### Cấu hình cảnh báo

Admin UI: **Cấu hình** → **Cảnh báo** (tab `alerts` trong payload JSON):

```json
{
  "alerts": {
    "enabled": true,
    "cooldown_minutes": 60,
    "worker_heartbeat_stale_minutes": 10,
    "webhook_error_threshold": 10,
    "webhook_error_window_minutes": 5,
    "daily_llm_cost_threshold_vnd": 1000000.0,
    "disk_usage_threshold_pct": 80.0,
    "disk_check_path": "/",
    "handoff_rate_window_minutes": 60,
    "handoff_rate_threshold_pct": 40.0,
    "handoff_rate_min_conversations": 5
  }
}
```

### Độ trễ cảnh báo (Cooldown)

`cooldown_minutes` (mặc định 60) tránh spam: nếu cảnh báo (a) kích hoạt lúc 14:00, nó sẽ không kích hoạt lại cho tới 15:00, kể cả điều kiện vẫn đúng. Điều này áp dụng cho tất cả 6 cảnh báo.

Để tránh cảnh báo lúc 2 sáng (ngoài giờ làm việc), chỉnh `cooldown_minutes` cao hơn (ví dụ 1440 = 24 giờ), hoặc tạm vô hiệu:

```json
"alerts": {
  "enabled": false
}
```

---

## Redis chết — suy giảm có kiểm soát (H8)

Khi Redis không phản hồi, hệ thống vẫn chạy nhưng một số chức năng bị giới hạn. **Không có việc gì bị mất dữ liệu** vì DB (Postgres) vẫn sống, nhưng hiệu suất giảm.

### Cái gì fail-closed (đóng cửa = từ chối dịch vụ)

- **Tra cứu đơn** (`GET /api/order/...`): Yêu cầu từ khách hàng từ chối (per P3 M16 spec). Khách không thể tra tình trạng đơn.
- **Rate limit**: Không thể kiểm tra, nên coi như không áp dụng. **Nguy hiểm:** Có thể bị spam.

### Cái gì fail-open (mở rộng = chấp nhận yêu cầu)

- **Chat bot** (inbound từ Messenger/Instagram + `/api/widget/chat`): Có thể chạy, nhưng không cache config → mỗi lần đọc từ DB
- **Admin API**: Vẫn chạy (không dùng Redis)

### Cron cứu hộ (Recovery Tasks)

Khi Redis sống lại, cron task sẽ quét Postgres để phục hồi trạng thái:

- `retry_unanswered`: Các `inbound_event` chưa link `message` (giao dịch không hoàn)
- `retry_handoff_notify`: Handoff chưa notify thành công (retry lại)

Chi tiết: `src/worker/tasks/retry_*.py`

---

## Giữ lại dữ liệu cá nhân + xóa theo yêu cầu (H7, PDPD NĐ13/2023)

### Chính sách giữ lại (Retention Policy)

Cấu hình **`privacy`** trong admin UI:

```json
{
  "privacy": {
    "enabled": true,
    "conversation_retention_days": 730,
    "order_retention_days": 1825,
    "payment_payload_redaction_days": 1825,
    "batch_size": 500
  }
}
```

**Hiện tại `enabled=false` (mặc định)** vì chủ sở hữu hệ thống chưa ký phê duyệt chính sách. Để bật:

```json
"privacy": { "enabled": true, ... }
```

### Dọn dữ liệu tự động (Purge Job)

Mỗi ngày, cron task `purge_expired_data` chạy và xóa/redact:

- **Conversation** (history chat khách): Xóa hoàn toàn nếu > 730 ngày và không liên quan đơn nào
- **Order**: Xóa hoàn toàn nếu > 1825 ngày
- **Payment transaction**: Giữ dòng, nhưng redact (làm mờ) trường `raw_payload` nếu > 1825 ngày

Không xóa dòng `payment_transaction` vì H12 (đối soát) cần audit trail.

### Xóa theo yêu cầu của chủ thể dữ liệu (Data Subject Erasure Request)

Quy trình thủ công:

1. **Nhận yêu cầu**: Khách gửi yêu cầu xóa data (qua form, email, v.v.)
2. **Xác định SĐT/ID khách**: Tìm tất cả `conversation` của khách
3. **Xóa:**

```bash
# Từ terminal hoặc admin script
psql <DATABASE_URL> << 'SQL'
BEGIN;

-- Xóa tất cả tin nhắn/hội thoại của khách (ví dụ SĐT 0987654321)
DELETE FROM message
WHERE conversation_id IN (
  SELECT id FROM conversation
  WHERE external_customer_id = '0987654321'  -- hoặc ID khách
);

DELETE FROM conversation
WHERE external_customer_id = '0987654321';

-- Redact thanh toán (giữ dòng cho audit, nhưng xóa chi tiết)
UPDATE payment_transaction
SET raw_payload = '{}'
WHERE payer_phone = '0987654321';

COMMIT;
SQL
```

4. **Ghi log**: Lưu lại ngày, người yêu cầu, kết quả trong một bảng audit riêng (ngoài scope P7, để ngài như là bước thủ công)

---

## Đối soát hoá đơn provider LLM (H12)

Mỗi tuần, so sánh hoá đơn thật từ provider (Google/OpenAI) với tổng chi phí dashboard:

**Bước 1: Lấy hoá đơn provider**

- **Google Cloud**: Console → Billing → Invoices
- **OpenAI**: Dashboard → Billing → Invoices

Ghi lại tổng USD/VND hôm nay (hoặc chu kỳ).

**Bước 2: So sánh với dashboard**

Admin UI → **Dashboard** → **Chi phí** → Chọn ngày → Ghi lại tổng VND.

Hoặc query trực tiếp:

```bash
psql <DATABASE_URL> << 'SQL'
SELECT
  DATE(created_at) as day,
  SUM(cost_vnd) as total_cost_vnd
FROM llm_usage
WHERE DATE(created_at) = CURRENT_DATE
GROUP BY day;
SQL
```

**Bước 3: Điều tra nếu chênh lệch lớn**

Lệch > 10% hoặc > 100k VND có khả năng:
- **Sai model ID**: Mô hình được gọi không khớp `pricing.models` config
- **Giá cũ**: `unit_price_snapshot` được lưu khi tạo usage, nếu đổi giá provider nhưng không update config → giá không khớp
- **Đếm token sai**: LLM provider đếm token khác cách của chúng ta (ít gặp, nhưng xảy ra)
- **Token ẩn từ chuyên sâu/cache**: Một số model dùng token tư duy (hidden), không được tính trong `prompt_tokens + completion_tokens` mà provider tính

**Hành động:**

1. Liên hệ provider để xác nhận hoá đơn thật
2. Cập nhật bảng giá nếu cần: Admin → **Cấu hình** → **Giá mô hình** → Sửa `unit_price`
3. Nếu lệch do token ẩn, ghi chú trong comment của bảng `llm_usage` để sau này kiểm tra lại
4. Lưu lại kết quả kiểm tra vào log/file để theo dõi xu hướng

---

## Webhook Meta bị gỡ subscribe

**Triệu chứng:** Messenger/Instagram không nhận tin, log không có request tới `/api/webhooks/meta`

**Nguyên nhân:** Meta tự gỡ subscribe nếu endpoint trả về 5xx quá nhiều lần (hoặc 0 phản hồi > 30s).

**Sửa:**

1. **Kiểm tra endpoint sống:**

```bash
curl -I https://<domain>/api/webhooks/meta
```

Phải trả về 405 (Method Not Allowed) cho GET, 200 cho POST. Nếu không:

```bash
# Kiểm tra logs
docker compose logs api | tail -50
docker compose logs worker | tail -50
```

2. **Nếu endpoint OK:** Re-subscribe webhook trong admin UI:

   - **Kênh** → chọn Messenger hoặc Instagram → **Re-subscribe** (hoặc nút tương tự)
   - System sẽ gọi Meta API để đăng ký lại webhook

3. **Nếu không có nút re-subscribe:** Làm thủ công (yêu cầu dev):

```bash
# Ví dụ (cần token + page_id + app_secret)
curl -X POST "https://graph.facebook.com/v25.0/<page-id>/subscribed_apps" \
  -H "Authorization: Bearer <page-token>" \
  -H "Content-Type: application/json"
```

4. **Verify webhook có hoạt động:** Kiểm tra trong Meta App Dashboard → Webhooks → xem `Delivery` và `Security` (có được webhook test từ Meta không)

---

## Đơn stuck `unmatched` (không match với Haravan)

**Triệu chứng:** Đơn được tạo ở hệ thống này nhưng không thấy ở Haravan

**Nguyên nhân thường:**
- Token Haravan hết hạn hoặc không đủ quyền
- Haravan API trả lỗi 4xx (dữ liệu không hợp lệ)
- Network timeout (kết nối Haravan chậm)

**Kiểm tra + sửa:**

1. **Xem lỗi:** Admin → **Đối soát** → Lọc `Trạng thái` = "Unmatched" → Xem cột "Lỗi cuối"
2. **Nếu lỗi token:** Làm mới token Haravan (xem mục "Token Haravan" ở trên)
3. **Nếu lỗi dữ liệu:** Kiểm tra order details, đảm bảo sản phẩm có SKU hợp lệ ở Haravan
4. **Nếu lỗi network:** Chờ, sau đó bấm **Retry** ở order đó, hoặc chờ cron retry (chạy định kỳ)

Nếu lâu không được đẩy thành công, cần điều tra kỹ:

```bash
# Query order lỗi
psql <DATABASE_URL> << 'SQL'
SELECT
  id, created_at, haravan_order_id, haravan_push_status, haravan_error_message
FROM "order"
WHERE haravan_push_status = 'failed'
ORDER BY created_at DESC
LIMIT 10;
SQL
```

---

## Worker chết im lặng (container dừng mà không restart)

**Triệu chứng:** Cảnh báo "Worker heartbeat stale"; log `docker compose logs worker` trống hoặc kết thúc

**Nguyên nhân:**
- Crash lúc startup (ví dụ: Redis không sẵn)
- Out of memory
- Exception không được catch trong task

**Kiểm tra:**

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps worker
# Nếu trạng thái Exited: xem log

docker compose -f docker-compose.yml -f docker-compose.prod.yml logs worker --tail 100
```

**Sửa:**

1. **Khởi động lại:** `docker compose restart worker`
2. **Nếu không sống lại:** Xem log để biết nguyên nhân
   - Nếu Redis lỗi: restart redis: `docker compose restart redis`
   - Nếu Database lỗi: restart database: `docker compose restart db`
3. **Nếu còn lỗi:** Liên hệ dev, gửi kèm:

```bash
docker compose logs worker --tail 200 > /tmp/worker-logs.txt
docker compose logs api --tail 100 >> /tmp/worker-logs.txt
```

---

## Disk cạn (Log/Backup phình to)

**Triệu chứng:** Cảnh báo "Disk usage > 80%"; container mới không thể start

**Kiểm tra:**

```bash
df -h /
du -sh /app/*
du -sh /app/backups/*
```

**Dọn dọn:**

1. **Log xoay vòng:** Docker compose tự xoay log (mặc định giữ 10 file × 10MB = 100MB). Nếu log cũ còn:

```bash
docker system prune --volumes -f  # ⚠️ CẨN THẬN: xóa tất cả volume không dùng
```

2. **Backup cũ:** Giữ 14 bản, xóa bản > 14:

```bash
ls -lt /app/backups/*.dump.enc | tail -n +15 | awk '{print $NF}' | xargs rm
```

3. **Database phình to:** Nếu DB chiếm nhiều, cần `VACUUM`:

```bash
docker compose exec db vacuumdb <database-name>
```

---

## Checklist hằng tuần

Để đảm bảo hệ thống ổn định, chạy lần lượt:

- [ ] Kiểm tra `/metrics` không có lỗi: `curl https://<domain>/api/admin/metrics`
- [ ] Kiểm tra cảnh báo cuối tuần (dù enabled=false, vẫn xem có triggered chưa)
- [ ] So sánh chi phí LLM với provider (nếu có)
- [ ] Diễn tập khôi phục backup 1 lần/tháng: `scripts/restore-check.sh`
- [ ] Kiểm tra disk: `df -h`
- [ ] Xem log lỗi cuối tuần: `docker compose logs api worker | grep ERROR`

---

## Cấu hình mỏng (Minimal Config)

Nếu chỉ muốn hệ thống chạy với cấu hình tối thiểu:

```json
{
  "general": {
    "timezone": "Asia/Ho_Chi_Minh"
  },
  "alerts": {
    "enabled": false
  },
  "privacy": {
    "enabled": false
  },
  "limits": {
    "rate_limit_widget_chat_per_minute": 12,
    "rate_limit_order_lookup_per_minute": 5
  }
}
```

---

## Liên hệ hỗ trợ + Log cần thiết

Khi liên hệ dev về sự cố, ghi kèm:

```bash
# Ngày giờ sự cố xảy ra
date -u

# Status các container
docker compose ps -a

# Log 100 dòng gần nhất từ API
docker compose logs api --tail 100

# Log 100 dòng gần nhất từ worker
docker compose logs worker --tail 100

# Metrics endpoint
curl https://<domain>/api/admin/metrics
```

Lưu tất cả vào file `.txt` và gửi kèm báo cáo.
