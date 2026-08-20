# Cook report — Phase 01: Nền móng

**Ngày:** 2026-08-20
**Plan:** `plans/260819-1659-ai-sales-agent-platform/phase-01-foundation-skeleton-auth-config-engine.md`
**Mode:** code (thực thi plan có sẵn), auto
**Trạng thái:** DONE_WITH_CONCERNS

## Tóm tắt

Xong 23/24 todo của phase. Todo còn lại là track Meta — việc vận hành cần quyền
truy cập Meta Business, phần code của nó (webhook stub + test) đã xong. Todo #1
(git) làm được nửa: đã `git init` + set `user.email` local cho account
`midomax-hoa`; chưa `git remote add` vì chưa biết tên repo trên GitHub.

## Đã làm

- 57 file Python: app skeleton, core (db/redis/crypto/password/rate-limit/logging/
  errors/pagination/time/id), auth, config engine, channels, usage, webhooks stub,
  worker Taskiq.
- Migration Alembic `0001_foundation`: 10 bảng + extension `vector` + partial
  unique index "1 published config/workspace".
- Docker Compose dev + prod overlay + Dockerfile api/worker + Caddyfile.
- 57 test (unit + integration DB thật + integration Redis giả + e2e httpx).

## Bằng chứng đã tự tay kiểm chứng

Chạy trong WSL Ubuntu 24.04 (Windows không có Docker; Python phía Windows là 3.14,
nhiều gói chưa có wheel).

| Việc | Lệnh / cách kiểm | Kết quả |
|---|---|---|
| Migration lên/xuống | `alembic upgrade head` → `downgrade base` → `upgrade head` | sạch cả hai chiều |
| Schema đúng thiết kế | query `information_schema` | 10 bảng, id là `bigserial`, **0 cột `timestamp without time zone`**, extension `vector` có |
| Cross-check P5–P6 | query từng cột | 14/14 cột "giữ ở 0001" có; 3 cột "dời sang P5/P6" đều vắng |
| Seed | `python -m scripts.seed` (chạy 2 lần) | idempotent, tạo workspace/kênh web/admin/config v1 |
| Stack thật | `docker compose up -d` | api/db/redis/worker/scheduler đều Up |
| Probe | `curl /health`, `/ready` | 200 / `{"status":"ok","db":true,"redis":true}` |
| Đăng nhập thật | curl login → `/me` | 200, cookie HttpOnly |
| **Publish config không restart** | curl publish rồi đọc `/config/active` | **45 ms** thấy prompt mới |
| Rollback | curl rollback về v1 | tạo `version_no`=3, `parent_version_id`=1, payload cũ nguyên vẹn |
| Rate limit public | 65 request vào `/api/webhooks/meta` | 60 lọt, 5 cái sau nhận 429 — đúng ngưỡng config |
| Cron | log scheduler + worker | `heartbeat` gửi + thực thi đúng 1 lần lúc 07:25:00, 0 crash/3 phút |
| Test | `pytest` | 57 passed, không gọi mạng ngoài |
| Lint | `ruff check .` / `ruff format .` | sạch |
| Không hardcode | `grep datetime.now()` + grep số ngưỡng ngoài `config/` | 0 kết quả cả hai |

## Lỗi thật đã bắt được khi chạy

1. **Worker crash-loop 5 giây/lần.** redis-py 8 mặc định `socket_timeout=5s`, còn
   `BRPOP` của Taskiq chờ vô hạn. Chỉ lộ ra khi chạy container thật, test không
   thấy. Sửa: `ListQueueBroker(socket_timeout=None, socket_connect_timeout=5)`.
2. **Config draft sai schema trả 500 thay vì 422.** Draft được validate trong
   service nên `pydantic.ValidationError` không đi qua đường
   `RequestValidationError` của FastAPI. Sửa: thêm exception handler riêng.
3. **`MissingGreenlet` khi serialize object vừa flush.** Cột chỉ có
   `server_default` thì chưa có giá trị trong object, pydantic đọc thuộc tính →
   kích IO ngoài greenlet. Sửa: thêm `default=utc_now` phía Python bên cạnh
   `server_default`.
4. **`admin@...local` không đăng nhập được.** `EmailStr` từ chối special-use TLD.
   Đổi email test sang domain thật; `.env.example` dùng `example.com` (được chấp nhận).
5. **Cổng 5432/6379 đã bị Postgres/Redis native trong WSL chiếm.** Đưa cổng host
   thành biến `DB_HOST_PORT`/`REDIS_HOST_PORT`/`API_HOST_PORT`.

## Sai lệch so với plan (có chủ ý, đã ghi vào file phase)

- Tách file cho mọi module dưới 200 dòng: `channels/models.py` →
  `conversation_models.py`; `config/schemas.py` → `api_schemas.py` + `sections.py`;
  `config/service.py` → `publish_service.py` (đường publish + gate C4).
- Thêm `src/app/rate_limit_middleware.py`: plan yêu cầu rate limit cho *mọi* route
  public nhưng chỉ mô tả helper. Middleware miễn trừ `/health` `/ready` — throttle
  probe là tự báo chết oan.
- Thêm `src/channels/credential_rotation.py` (routine xoay khoá H7, cần DB session
  nên không nhét vào `core/crypto.py`).
- Thêm field `limits.rate_limit_login_per_minute` (plan đòi login chặt hơn nhưng
  chưa có chỗ cấu hình).
- Thêm 3 file test ngoài 5 file plan liệt kê, để phủ đủ test matrix.

## Cần chủ repo quyết

1. **Tên repo trên GitHub** để `git remote add` bằng SSH host `github.com`
   (account `midomax-hoa` đã chốt). Chưa push lần nào.
2. **Có commit `.claude/`, `.agents/`, `.opencode/`, `.agent/` vào repo không?**
   Bốn thư mục tooling này chiếm **3.374 / 3.471 file** khi `git add -A`. Đã rà:
   không có `.env` thật hay token nào trong đó (chỉ `.mcp.json.example`), nhưng
   commit hay ignore là quyết định của chủ repo. Hiện chưa stage gì.
3. Xác nhận có muốn commit ngay không, hay để tự review trước.

## Việc để lại cho phase sau

- **P3:** verify model id + đơn giá token từ trang giá chính chủ. Hiện
  `pricing.models` để **giá 0** cố ý — số bịa nghe hợp lý sẽ tạo hoá đơn sai mà
  không ai phát hiện, còn 0đ thì lộ ngay.
- **Vận hành (song song, không chặn code):** tạo Meta app, business verification,
  thêm 25 tester, dựng HTTPS công khai (tunnel/VPS) cho webhook dev mode.
- **P2:** cần scope Haravan `com.read_orders` + `com.write_orders` (lead time bên
  thứ ba).

## Câu hỏi chưa giải quyết

1. Tên repo GitHub (chặn bước push).
2. Có commit thư mục tooling agent vào repo không.
3. Khoá `APP_ENCRYPTION_KEYS` hiện nằm chung `.env` với DB dev. Plan (H7) yêu cầu
   tách khỏi nơi lưu backup DB — chốt chỗ để khoá thật ở P7 khi deploy.
