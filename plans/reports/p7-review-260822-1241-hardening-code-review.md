# Phase 07 — Code review (hardening + deployment)

**Ngày:** 2026-08-22
**Phạm vi:** 13 file sửa + 20 file mới (không tính `docs/**`, `plans/**`), ~1.900 LOC.
**Điểm tổng:** 7/10.
**Trạng thái test lúc review:** 601 passed / 0 failed, `ruff check` sạch.

Điểm mạnh: comment giải thích lý do trung thực (gap được khai báo chứ không che), test bề mặt public
làm bằng introspection thật, guard của task purge tốt hơn mặt bằng chung.
Điểm yếu: `scripts/deploy.sh` **không chạy nổi** trên VPS sạch (2 lỗi chặn độc lập), một script lộ mật
khẩu DB qua `ps aux`, và task purge phá vỡ chính bất biến mà docstring của nó cam kết.

---

## CRITICAL

### C-1 — `deploy.sh` chết ngay bước 1: không script nào nạp `.env` (CONFIRMED)

`scripts/deploy.sh:67` ghi "Environment (read from .env in this directory)", nhưng không chỗ nào
`set -a; . ./.env`. `docker compose` chỉ thay `.env` vào *compose file*, tiến trình con không thừa kế gì.
Nên `scripts/backup-db.sh:51` (`: "${POSTGRES_PASSWORD:?...}"`) nổ lập tức.

**Kịch bản:** chạy `scripts/deploy.sh` trên VPS → bước 1 exit 1 → `abort_with_restore_hint` → deploy
không bao giờ chạy. Cùng nguyên nhân chặn `SEPAY_WEBHOOK_SECRET` / `ADMIN_EMAIL` / `ADMIN_PASSWORD`
trong `scripts/smoke-test.sh:73,107`.

### C-2 — smoke test gọi vào cổng mà production cố tình không mở (CONFIRMED)

`scripts/smoke-test.sh:21` mặc định `http://localhost:8000`; `docker-compose.prod.yml` đặt
`api: ports: !reset []`. `deploy.sh:153` gọi nó mà không truyền `SMOKE_BASE_URL`.

**Kịch bản:** backup ✓, dừng worker ✓, **migration đã áp dụng ✓**, container đã start ✓ — rồi mọi
curl fail, `deploy.sh` abort và in gợi ý restore cho một lần deploy vốn đã THÀNH CÔNG. Tệ nhất là
người vận hành restore bản dump trước migration đè lên DB đã migrate lành lặn. Mất dữ liệu do chính
cơ chế an toàn gây ra.

---

## HIGH

### H-1 — `restore-check.sh` đưa mật khẩu DB vào argv của docker CLI (CONFIRMED)

`scripts/restore-check.sh:112-114` dựng `RESTORED_URL="postgresql+asyncpg://user:${POSTGRES_PASSWORD}@..."`
rồi truyền `-e DATABASE_URL="${RESTORED_URL}"`. Bất kỳ user local nào cũng thấy qua `ps aux`, và nó rơi
vào bash history. Trái với chính quy tắc `backup-db.sh:18-23` nêu ra và tuân thủ đúng ở mọi chỗ khác.

### H-2 — Xoá đơn phá vỡ liên kết đối soát thanh toán mà task cam kết giữ (CONFIRMED)

`purge_expired_data.py:8-12` nói `payment_transaction` không bao giờ bị xoá chính là để giữ đường đối
soát. Nhưng `_purge_orders` xoá đơn `paid`, và `payment_transaction.matched_order_id` là
`ondelete="SET NULL"` (`src/payments/models.py:82-84`), `order_item` thì CASCADE. Mặc định hai cửa sổ
bằng nhau (1825 ngày) nên đơn và giao dịch hết hạn cùng ngày.

**Kịch bản:** ngày 1825, đơn `paid` + giao dịch SePay đã khớp. Đơn và toàn bộ dòng hàng biến mất; giao
dịch còn lại thành một khoản tiền không quy được về đâu với `matched_order_id = NULL`.

*Ghi chú của phiên chính:* mức độ nhẹ hơn báo cáo — mã đơn vẫn còn dạng text trong
`payment_transaction.content` (`payment.transfer_content_template = "{order_code}"`), cùng gateway,
số tiền, ngày là cột riêng. Dù vậy vẫn phải sửa: xoá đơn mà để trơ bản ghi tiền là sai.

### H-3 — Cảnh báo worker chết về mặt cấu trúc không thể phát khi worker chết (CONFIRMED)

`monitor_alerts.py:29` là taskiq task; `check_worker_heartbeat` (`alert_rules.py:37-63`) chỉ báo
khoảng trống *sau khi* worker sống lại. Success Criteria của plan: "Tắt worker → cảnh báo phát ra
trong ≤ 10 phút". Không có gì poll `/api/admin/metrics.worker_heartbeat_age_seconds`, và endpoint đó
cần cookie admin nên prober uptime thông thường cũng không dùng được.

**⇒ Tiêu chí nghiệm thu này hiện KHÔNG ĐẠT.** Cần prober bên ngoài, chờ chủ hệ thống quyết.

### H-4 — Tử số và mẫu số của tỷ lệ handoff lấy từ hai tập khác nhau (CONFIRMED)

`alert_rules.py:182-195`: mẫu số = hội thoại non-sandbox **tạo trong cửa sổ**; tử số = số
`HandoffEvent.conversation_id` phân biệt có `created_at` trong cửa sổ, **không lọc `is_sandbox` và
không giới hạn trong cùng tập hội thoại đó**.

**Kịch bản:** 6 hội thoại mới trong 1 giờ, cộng 4 handoff của hội thoại hôm qua và 1 từ preview admin
→ tỷ lệ 5/6 = 83% → gọi điện cho chủ shop lúc 2 giờ sáng vì một cú tăng vọt không có thật. Giá trị có
thể vượt 100%.

---

## MEDIUM

| # | File | Vấn đề |
|---|---|---|
| M-1 | `monitor_alerts.py:57-58` | Cooldown bị tiêu thụ TRƯỚC khi xác nhận gửi được. Telegram chết ở lần đầu ⇒ quy tắc câm 60 phút. Đĩa đầy 99% không ai được báo. |
| M-2 | `restore-check.sh:42,47-55,103` | Cổng an toàn chỉ kiểm tra chuỗi con ⇒ cũng là điểm SQL injection. `restore_check"; DROP DATABASE csai; --` lọt qua và `psql -c` chạy nhiều câu lệnh. |
| M-3 | `deploy.sh:109-111` | Lệnh restore in ra không chạy được (kết thúc bằng placeholder `< <(decrypted-dump-file)`). |
| M-4 | `purge_expired_data.py:97-99` | Comment nói "một câu lệnh, không race" nhưng thực tế là SELECT rồi DELETE. Đơn tạo xen giữa mất lịch sử chat dù còn mở. |
| M-5 | `main.py:37-41` | Phản hồi 413 thoát khỏi CORS và security header (middleware ngoài cùng). Widget cross-origin thấy lỗi CORS mờ thay vì `payload_too_large`. Đường chunked thì lại có đủ — hai đường không nhất quán. |
| M-6 | `router.py:13` → `metrics.py:34-35` | Tiến trình API giờ import toàn bộ worker (mọi task module + đăng ký `@broker.task`), phá ranh giới mà `Dockerfile.worker:21` tuyên bố. |
| M-7 | `backup-db.sh:127-135` | Chỉ dọn `BACKUP_DIR` cục bộ; remote rclone phình vô hạn. |
| M-8 | `sections.py` PrivacyConfig | `payment_transaction_retention_days` không điều khiển retention mà điều khiển *redaction*. Tên field đánh lừa người vận hành. |

---

## LOW

- `alert_rules.py` 203 dòng, `tests/test_monitor_alerts.py` 215 dòng — vượt trần 200 dòng của dự án.
- `check_meta_token_expiry` quét mọi channel đang bật chứ không riêng Meta — hành vi đúng, tên gọi sai.
- `_parse_iso` import `datetime` trong thân hàm không lý do.
- `docker-compose.yml:15` hardcode `pg_isready -U csai -d csai`; overlay prod cho phép đổi user/db
  nhưng không override healthcheck ⇒ suy giảm âm thầm thành kiểm tra yếu hơn.
- `smoke-test.sh:110-114` ghi `/tmp/...$$` không có `trap` (rò khi fail sớm), `curl -o` đi theo symlink
  cài sẵn trên máy dùng chung.
- `_percentile` (`metrics.py:79-83`) p50 của 2 mẫu trả về giá trị trên — chấp nhận được cho số ops.
- CI trigger cả `push: ["**"]` lẫn `pull_request` ⇒ mỗi PR chạy đôi.
- `loadtest/README.md:75-85` khuyên dùng `LLM_API_KEY` sai cố ý; p95 đo kiểu đó là đường lỗi, không
  phải độ trễ chat thật — phải ghi rõ khi báo số.

---

## Đã kiểm tra kỹ, KHÔNG có lỗi

- **`/api/admin/metrics` thực sự chỉ admin vào được.** `metrics.py:126` dùng `RequireAdmin` →
  `require_role(ROLE_ADMIN)` → `get_current_user`, kiểm ở backend (`auth/dependencies.py:39-51`).
  `tests/test_public_surface.py` khẳng định mọi route `/api/admin/*` có dependency auth ⇒ không thể
  âm thầm hồi quy.
- **`BodySizeLimitMiddleware` xử lý đúng body chunked và `Content-Length` nói dối.** Kiểm độ dài khai
  báo trước khi đọc (`middleware.py:129-131`); bộ đếm chạy trong `limited_receive` (`:136-147`) phủ
  chunked và body khai thiếu. Chỉ bọc `receive`, không bọc `send` ⇒ SSE không bị đụng.
- **`backup-db.sh` mã hoá thật sự luôn luôn (H7).** Không passphrase → `exit 1` trước khi ghi file
  (`:91-95`); openssl lỗi thì xoá file dở (`:100`); dump thô là `mktemp` có EXIT trap (`:66-70`);
  file cuối `chmod 600`. Mật khẩu không vào argv.
- **`--dry-run` không gây tác dụng phụ.** Mọi bước ghi đều đi qua `run()` (`deploy.sh:83-90`).
- **Thứ tự deploy khớp H11 chính xác:** backup → stop worker+scheduler → `alembic upgrade head` →
  start → smoke test, mỗi bước đều `|| abort_with_restore_hint`. Cửa sổ `api` không dừng được khai
  báo trong header chứ không giấu.
- **Guard trạng thái cuối của purge chạy đúng.** Đơn `pending_payment` và hội thoại gắn đơn đang mở
  sống sót bất kể tuổi; subquery `NOT IN` loại đúng `conversation_id` NULL — tránh bẫy NOT-IN/NULL
  kinh điển. Batch `LIMIT batch_size` có chặn và kết thúc được.
- **Redaction không thể đảo ngược nhưng đúng phạm vi** — chỉ dòng quá cửa sổ, `raw_payload IS NOT NULL`
  nên chạy lại là idempotent.
- **Caddy xử lý SSE khớp route thật**, `flush_interval -1`, `encode` loại trừ qua `@compressible`.
  HSTS + nosniff + Referrer-Policy có đủ; `X-Frame-Options` chỉ áp `/admin/*` — đúng cho widget nhúng.
- **Overlay compose prod** reset toàn bộ publish cổng bằng `!reset []`, ép `POSTGRES_PASSWORD` bằng
  `:?`, và `curl` trong healthcheck api **có** trong `Dockerfile.api:10`.
- **Kỷ luật config giữ vững.** Mọi ngưỡng/cửa sổ nằm trong `AlertsConfig`/`PrivacyConfig`;
  `privacy.enabled` mặc định False; hai con số không thể biết trước có đánh dấu
  "CONFIRM WITH SYSTEM OWNER" rõ ràng.
- **Không có xưng hô cá nhân** trong file nào; comment tiếng Anh và giải thích *lý do*.

---

## Câu hỏi chưa giải quyết

1. `deploy.sh` nên tự `source .env`, hay runbook bắt buộc `set -a; . ./.env` trước khi gọi? Source
   trong script an toàn hơn nhưng đưa mọi secret vào môi trường của shell deploy.
2. **H-2:** xoá đơn `paid` có chấp nhận được không? Quy định lưu trữ chứng từ bán hàng ở Việt Nam có
   thể đòi lâu hơn 1825 ngày — đây là câu hỏi pháp lý cho chủ hệ thống. Giữ `privacy.enabled = false`
   cho tới khi có câu trả lời.
3. **H-3:** ai sở hữu prober bên ngoài, và một trường tuổi-heartbeat không cần auth trên `/health` có
   lộ gì đáng kể không? (Đánh giá là không, nhưng nó đổi bề mặt public và
   `tests/test_public_surface.py`.)

---

## Thứ tự sửa đề xuất

1. C-1 + C-2 (`deploy.sh` hôm nay không chạy được — cả hai đều ~5 dòng).
2. H-1 (mật khẩu trong argv), H-2 (đơn/thanh toán mồ côi).
3. H-4, M-1 (nếu không, cảnh báo sẽ báo sai hoặc câm đúng lúc cần nhất).
4. H-3 — quyết: dựng prober bên ngoài, hoặc đánh dấu tiêu chí KHÔNG ĐẠT.
5. M-2 … M-8, rồi Low.

---

**Status:** DONE_WITH_CONCERNS
**Summary:** Thiết kế hardening chắc và tự khai gap trung thực, nhưng `scripts/deploy.sh` có 2 lỗi
chặn khiến nó fail trên VPS sạch, `restore-check.sh` lộ mật khẩu DB qua `ps aux`, và task purge phá
liên kết đối soát thanh toán mà docstring của chính nó cam kết giữ. 2 Critical, 4 High, 8 Medium,
7 Low.
**Concerns/Blockers:** Không chạy `scripts/deploy.sh` trên VPS cho tới khi sửa xong C-1 và C-2. Giữ
`privacy.enabled = false` cho tới khi H-2 được giải quyết và chính sách retention được chốt. H-3 nghĩa
là tiêu chí "worker chết → cảnh báo trong 10 phút" của plan hiện KHÔNG ĐẠT.
