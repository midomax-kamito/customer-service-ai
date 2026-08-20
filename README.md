# Customer Service AI

Nền tảng AI bán hàng đa kênh cho thị trường Việt Nam: tư vấn → giữ hàng → lên đơn →
VietQR → đối soát tự động. Kênh: web widget, Facebook Messenger, Instagram DM
(adapter chừa sẵn cho Zalo OA / TikTok).

Kế hoạch triển khai đầy đủ: [`plans/260819-1659-ai-sales-agent-platform/plan.md`](plans/260819-1659-ai-sales-agent-platform/plan.md).

## Trạng thái

Phase 01 (nền móng) đã xong: skeleton FastAPI, schema migration 0001, auth admin
có phân quyền, rate limit, config engine (draft → publish → rollback), worker
Taskiq. Các phase sau xây tiếp trên nền này.

## Stack

| Thành phần | Công nghệ |
|---|---|
| API | FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2 |
| Database | PostgreSQL 16 + pgvector |
| Queue / cache | Redis 7 + Taskiq |
| Migration | Alembic (async) |
| Deploy | Docker Compose + Caddy |

## Chạy môi trường dev

```bash
cp .env.example .env          # rồi điền APP_SECRET_KEY và APP_ENCRYPTION_KEYS
docker compose up -d db redis
alembic upgrade head
python -m scripts.seed        # workspace 1, kênh web, admin, config version 1
docker compose up -d api worker scheduler
curl localhost:8000/health
```

Sinh khoá mã hoá:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Cổng phía host cấu hình được bằng `DB_HOST_PORT` / `REDIS_HOST_PORT` /
`API_HOST_PORT` trong `.env` — máy nào đã chạy sẵn Postgres hay Redis thì đổi ở
đây, cổng bên trong container không đổi.

Chạy test và lint:

```bash
pytest          # tự tạo DB `<tên-db>_test`, chạy alembic, Redis giả trong tiến trình
ruff check .
ruff format .
```

## Quy ước dự án

### Đặt tên file

- Thư mục và tài liệu: **kebab-case** (`plans/260819-1659-ai-sales-agent-platform/`).
- File Python: **snake_case** (`id_generator.py`). Đây là ngoại lệ có chủ đích so
  với quy tắc kebab-case chung — dấu gạch ngang không import được trong Python.
- Mỗi file code giữ dưới **200 dòng**; vượt thì tách theo bảng hoặc theo chức năng.

### Cấu hình động, không fix cứng

Mọi giá trị nghiệp vụ (prompt, ngưỡng, model id, đơn giá token, budget, TTL) là
field của `AgentConfig` trong `src/config/schemas.py`, mặc định ở
`src/config/defaults.py`, lưu trong DB có version. **Không viết số nghiệp vụ
thẳng vào code.**

Ngoại lệ duy nhất: `PROTECTED_CONFIG_PATHS` trong `src/config/service.py`. Nếu
danh sách đường dẫn được bảo vệ cũng nằm trong config thì `editor` sửa được để tự
gỡ bảo vệ — đây là ranh giới bảo mật nên phải là hằng số trong code.

Env chỉ chứa hạ tầng và bí mật (DB URL, Redis, khoá mã hoá, API key nhà cung cấp).

### Đọc config

Mọi module chỉ đọc config qua `src/config/resolver.py`. Không module nào được
query bảng `agent_config_version` trực tiếp.

### Thay đổi schema

**Chỉ qua Alembic migration.** Không dùng bất kỳ hình thức push schema trực tiếp
nào. Quy trình: sửa model → `alembic revision --autogenerate -m "..."` → **đọc lại
SQL sinh ra** → `alembic upgrade head`. Migration phải có `downgrade` thật.

Luôn giữ **một head duy nhất** — hai nhánh cùng thêm migration thì phải merge
trước khi push.

### Thời gian

Mọi cột thời gian là `TIMESTAMPTZ`. Code chỉ dùng `src/core/time_utils.utc_now()`,
không gọi `datetime.now()` trần. Timezone hiển thị là **một giá trị global**
(`config.general.timezone`), không tham số hoá theo workspace.

### Độ tin cậy hàng đợi

`ListQueueBroker` là **at-most-once** — worker chết giữa chừng là mất task. Vì vậy
mọi task **có side-effect** bắt buộc phải có:

1. cột trạng thái trong Postgres, và
2. một cron quét lại những dòng chưa hoàn tất.

Hàng đợi là đường nhanh; Postgres là nguồn phục hồi. Task chỉ đọc/ghi log thì được
miễn. Hết số lần retry (`runtime.task_max_retries`) thì đánh dấu `failed` ở bảng
nghiệp vụ **và phát alert** — không nuốt lỗi im lặng.

### Commit

Conventional commit, viết bằng **tiếng Anh**: `feat:`, `fix:`, `docs:`,
`refactor:`, `test:`, `chore:`. Không nhắc tới AI trong commit message. Không
commit `.env` hay bất kỳ bí mật nào.

Comment trong code viết tiếng Anh; tài liệu trong `plans/` và `docs/` viết tiếng
Việt.

## Cấu trúc thư mục

```
src/
├─ app/        FastAPI app, settings, middleware, route table
├─ core/       db, redis, crypto, password, rate limit, logging, time, ids
├─ auth/       user, session, login, phân quyền
├─ config/     config engine: schema, defaults, service, resolver, diff, router
├─ channels/   workspace, channel, conversation, message, dedup
├─ usage/      llm_usage, channel_daily_usage
├─ webhooks/   Meta webhook stub (dev mode)
├─ worker/     Taskiq broker, scheduler, tasks
├─ catalog/    Phase 02
├─ agent/      Phase 03
├─ orders/     Phase 03
├─ payments/   Phase 03
└─ training/   Phase 06
```

## Điểm cần biết trước khi đi tiếp

- `pricing.models` và `llm.model` trong config seed là **placeholder giá 0**. Con
  số bịa nghe hợp lý sẽ tạo ra hoá đơn sai mà không ai phát hiện, nên để 0 cho lộ.
  Phase 03 bắt buộc verify từ trang giá chính chủ trước khi chạy thật.
- Webhook Meta cần **HTTPS công khai** ngay từ đầu (tunnel hoặc VPS nhỏ) — Meta
  không verify được localhost, kể cả ở dev mode.
- Khoá `APP_ENCRYPTION_KEYS` phải để tách khỏi nơi lưu backup DB. Rò cả hai cùng
  lúc là giải mã được toàn bộ credential kênh.
