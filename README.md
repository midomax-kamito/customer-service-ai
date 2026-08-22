# Customer Service AI

Nền tảng AI bán hàng đa kênh cho thị trường Việt Nam: tư vấn → giữ hàng → lên đơn →
VietQR → đối soát tự động. Kênh: web widget, Facebook Messenger, Instagram DM
(adapter chừa sẵn cho Zalo OA / TikTok).

Kế hoạch triển khai đầy đủ: [`plans/260819-1659-ai-sales-agent-platform/plan.md`](plans/260819-1659-ai-sales-agent-platform/plan.md).

## Trạng thái

- **Phase 01–03 đã xong:** skeleton FastAPI, schema migration 0001, auth admin có
  phân quyền, rate limit, config engine (draft → publish → rollback), worker
  Taskiq, đồng bộ catalog Haravan + RAG tiếng Việt, lõi agent + đơn hàng +
  VietQR + đối soát SePay.
- **Phase 04 Track A đã xong:** admin SPA (dashboard chi phí, config editor có
  diff/publish/rollback, preview chat chạy đúng pipeline production, kho kiến
  thức) và web widget nhúng được vào website khách.
- Phase 04 Track B (hội thoại, đơn hàng, đối soát, kênh & user trên UI) và các
  phase sau xây tiếp trên nền này.

## Stack

| Thành phần | Công nghệ |
|---|---|
| API | FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2 |
| Database | PostgreSQL 16 + pgvector |
| Queue / cache | Redis 7 + Taskiq |
| Migration | Alembic (async) |
| Admin UI | React 19 + Vite + TypeScript + TanStack Query + Tailwind CSS |
| Web widget | TypeScript build IIFE 1 file, không framework |
| Deploy | Docker Compose + Caddy |

## Production (VPS)

Hướng dẫn vận hành, deploy, sao lưu, khôi phục, xoay credential, cảnh báo, xử lý sự cố nằm ở:

**[`docs/operations-runbook.md`](docs/operations-runbook.md)**

TL;DR:
```bash
scripts/deploy.sh          # Backup → Stop worker → Migrate → Start → Smoke test
scripts/backup-db.sh       # Sao lưu mã hoá + đẩy S3
scripts/restore-check.sh   # Diễn tập khôi phục vào DB tạm
```

---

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

### Frontend

Hai project npm tách biệt, cố ý không dùng chung `node_modules`: admin được phép
kéo React, widget thì không — widget nằm trên trang chủ của khách nên mỗi KB đều
là băng thông của người mua.

```bash
cd admin  && npm install && npm run dev     # SPA ở :5173, proxy /api sang :8000
cd widget && npm install && npm run build   # ra widget/dist/widget.js (IIFE 1 file)
```

Build xong thì API tự phục vụ luôn, không cần Caddy:

```bash
cd admin && npm run build
uvicorn src.app.main:app --reload
# http://localhost:8000/admin        → giao diện quản trị
# http://localhost:8000/widget/demo.html → trang mẫu nhúng widget
```

Chưa build thì `src/admin_static.py` không mount gì cả — backend vẫn chạy bình
thường.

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

### Frontend: chọn gì, vì sao

- **Data layer là TanStack Query.** Chốt 2026-08-21 (P4 yêu cầu chọn 1 và ghi lý
  do). Lý do: sau khi publish config phải làm mới cùng lúc danh sách version, bản
  active và diff; sau khi embed lại phải làm mới danh sách tài liệu. Tự viết
  fetch wrapper thì phải tự làm cache + invalidate cho từng chỗ, và chỗ nào quên
  thì màn hình hiện số đã cũ — đúng cái lỗi mà config engine sinh ra để tránh.
  Toàn bộ cache key nằm ở `admin/src/lib/query-keys.ts`, không rải chuỗi lung tung.
- **Không dùng UI kit nặng.** Chỉ Tailwind + vài primitive tự viết trong
  `components/ui-primitives.tsx`. Admin cần khoảng 6 primitive; kéo về một thư
  viện 200 component là bắt người dùng tải cho vui.
- **Lọc / sắp xếp / phân trang luôn ở server.** `data-table.tsx` cố ý KHÔNG có
  logic lọc: đổi cột sort thì gọi ngược lên để chủ sở hữu fetch lại với tham số
  `sort` mới. Bảng 5.000 dòng thì browser không bao giờ giữ quá 1 trang.
- **Form config sinh từ chính payload**, không viết cứng danh sách field. Thêm
  một knob vào `sections.py` là UI có ngay, khỏi deploy lại frontend.
- **Frontend không giữ giá trị nghiệp vụ.** Không tỷ giá, không ngưỡng, không mẫu
  câu. Chi phí VND do backend quy đổi sẵn (H12 snapshot đơn giá lúc gọi), widget
  nhận cả danh sách host QR được phép từ `/api/widget/session`.
- **Widget không nhận history từ client.** Trình duyệt chỉ giữ session token đã
  ký; lịch sử do server trả về, tối đa `limits.widget_history_turns` lượt.
- **SSE không đi cùng nén.** Không có `GZipMiddleware` trong stack FastAPI, và
  `docker/Caddyfile` loại `/api/widget/chat` + `/api/internal/chat` khỏi `encode`.
  gzip phải đệm trước khi phát, đệm một stream token là làm hỏng nó.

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
├─ catalog/    đồng bộ Haravan, embeddings, kho kiến thức (kb_router)
├─ agent/      orchestrator, tools, LLM gateway, chat_stream (SSE dùng chung)
├─ orders/     đơn hàng, giữ hàng, tra cứu
├─ payments/   VietQR, webhook SePay, ghi nhận thủ công
├─ admin_api/  dashboard, preview conversation
├─ admin_static.py  phục vụ bản build admin + widget
└─ training/   Phase 06

admin/          React SPA (Vite). src/{lib,components,pages}
widget/         Widget nhúng (Vite, IIFE 1 file). src/, public/demo.html
```

## Điểm cần biết trước khi đi tiếp

- `pricing.models` và `llm.model` trong config seed là **placeholder giá 0**. Con
  số bịa nghe hợp lý sẽ tạo ra hoá đơn sai mà không ai phát hiện, nên để 0 cho lộ.
  Phase 03 bắt buộc verify từ trang giá chính chủ trước khi chạy thật.
- Webhook Meta cần **HTTPS công khai** ngay từ đầu (tunnel hoặc VPS nhỏ) — Meta
  không verify được localhost, kể cả ở dev mode.
- Khoá `APP_ENCRYPTION_KEYS` phải để tách khỏi nơi lưu backup DB. Rò cả hai cùng
  lúc là giải mã được toàn bộ credential kênh.
