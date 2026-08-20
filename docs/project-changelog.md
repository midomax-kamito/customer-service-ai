# Project Changelog

Ghi nhận các thay đổi đáng kể của dự án. Định dạng theo [Keep a Changelog];
phiên bản chưa phát hành nằm ở mục `Unreleased`.

Quy ước tài liệu: kế hoạch chi tiết nằm ở `plans/`, quy ước code và cách chạy nằm
ở `README.md`. File này chỉ ghi *cái gì đã đổi và vì sao*, không lặp lại hai chỗ kia.

---

## [Unreleased]

### Phase 01 — Nền móng (2026-08-20)

Dựng toàn bộ nền cho nền tảng AI bán hàng: skeleton FastAPI, schema, auth, config
engine, worker. Chi tiết + bằng chứng nghiệm thu:
`plans/260819-1659-ai-sales-agent-platform/phase-01-foundation-skeleton-auth-config-engine.md`.

#### Added

- **Config engine có version** (`src/config/`): draft → publish → rollback →
  audit log. Toàn bộ hành vi nghiệp vụ của bot (prompt, ngưỡng, model id, đơn giá
  token, budget, TTL) nằm trong `agent_config_version.payload`, đọc qua một
  resolver duy nhất có cache Redis. Đổi config không cần deploy — đo được 45 ms từ
  lúc publish tới lúc resolver trả giá trị mới.
- **Auth admin** (`src/auth/`): session cookie HttpOnly server-side, Argon2id,
  phân quyền `admin` / `editor` kiểm ở dependency.
- **Schema nền** (migration `0001_foundation`): 10 bảng — workspace, app_user,
  user_session, agent_config_version, config_audit_log, channel, conversation,
  message, inbound_event, llm_usage, channel_daily_usage. Toàn bộ cột thời gian là
  `TIMESTAMPTZ`.
- **Rate limit** đọc ngưỡng từ config, đếm trên Redis, áp cho mọi route trừ probe.
- **Mã hoá credential kênh** bằng MultiFernet có key ring xoay được, kèm routine
  xoay khoá đã có test.
- **Worker Taskiq** + scheduler + task heartbeat chứng minh cron chạy.
- **Webhook stub Meta** (verify challenge + kiểm HMAC) phục vụ dev mode.
- **Docker Compose** dev + prod overlay (Caddy), Dockerfile riêng cho api/worker.

#### Security

- Mã đơn hàng chuyển từ số tuần tự (dự án cũ, đoán được đơn của người khác) sang
  chuỗi base32 ngẫu nhiên 10 ký tự đã loại `I`, `L`, `O`, `U`.
- Lịch sử hội thoại lưu server-side ngay từ đầu; client không bao giờ gửi lượt cũ,
  đóng lỗ hổng giả lượt trả lời của bot.
- Session token chỉ lưu SHA-256, không lưu token thô.
- **Tách quyền publish (C4):** đổi `payment.*`, `llm.model|provider`,
  `orders.push_to_haravan` chỉ role `admin` mới publish được; kiểm ở backend.
  Đổi `payment.account_number` phát alert out-of-band.
- Thông báo lỗi đăng nhập không phân biệt email sai và mật khẩu sai; hàm verify
  vẫn chạy cho email không tồn tại để không lộ qua thời gian phản hồi.

#### Fixed

- Worker crash-loop mỗi 5 giây khi rảnh: redis-py 8 mặc định `socket_timeout=5s`
  trong khi `BRPOP` của broker chờ vô hạn. Đã đặt `socket_timeout=None` cho kết
  nối của broker.

#### Known limitations

- `pricing.models` và `llm.model` trong config seed là **placeholder giá 0**, cố ý
  không điền số ước đoán. Phase 03 phải verify từ trang giá chính chủ.
- Track Meta (tạo app, business verification, 25 tester, HTTPS công khai) chưa
  làm — là việc vận hành cần quyền truy cập Meta Business.
- Repo chưa có remote GitHub (chờ chốt tên repo).

[Keep a Changelog]: https://keepachangelog.com/vi/1.1.0/
