# Phase 01 — Nền móng: skeleton, schema, auth, config engine

## Context Links

- Thiết kế đã duyệt: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (§4 stack, §6 nợ kỹ thuật, §7 config engine, §8 token saving)
- Research stack Python: `plans/260819-1659-ai-sales-agent-platform/research/researcher-01-python-stack-report.md`
- Research tích hợp: `plans/260819-1659-ai-sales-agent-platform/research/researcher-02-integrations-report.md` (§1.4 App Review lead time)
- Quy tắc: `.claude/rules/development-rules.md`, `.claude/rules/documentation-management.md`
- Prompt nguồn để seed config v1: `D:\MyProject\rag\src\lib\llm\sales-system-prompt.ts`
- Schema tham chiếu (dự án cũ): `D:\MyProject\rag\prisma\schema.prisma`

## Overview

- **Priority:** P1 (chặn toàn bộ phase còn lại)
- **Status:** completed (code) — còn 1 việc vận hành ngoài code: track Meta (bước 22)
- **Effort:** 40h (~5 ngày công)
- **Mô tả:** Dựng repo + Docker Compose + FastAPI skeleton, toàn bộ schema nền (Alembic migration 0001), auth admin có phân quyền, rate limit Redis, và **config engine** (draft → publish → rollback + resolver có cache). Kết thúc phase: đăng nhập admin, sửa config bằng API, publish, thấy version mới được resolver trả về; worker Taskiq chạy được cron rỗng.

### Nợ kỹ thuật dự án cũ đóng ở phase này (brainstorm §6)

| Nợ | Cách đóng ở P1 |
|---|---|
| Không auth / rate-limit | Session cookie + role admin/editor; middleware rate-limit Redis cho mọi route public |
| Prompt fix cứng trong `.ts` | `agent_config_version.payload` JSONB, version hoá, draft/publish/rollback, audit log |
| History từ client, giả được lượt bot | Schema `conversation`/`message` server-side ngay từ migration 0001; client không bao giờ gửi history |
| Mã đơn tuần tự đoán được | `core/id_generator.py` sinh mã base32 ngẫu nhiên (dùng ở P3), cột `order_code` unique đã có sẵn trong thiết kế |
| Không deploy, timezone gotcha | Docker Compose từ ngày đầu; mọi cột thời gian `timestamptz`, app luôn ghi UTC |
| Embedding dimension khoá cứng | Bảng embedding tách riêng + cột `model`/`dim` + fail-fast khi config lệch DB (chi tiết ở P2, schema chuẩn bị ở P1) |

## Key Insights

- **Config engine là trái tim.** Làm trước mọi thứ; mọi module sau chỉ đọc config qua **một** resolver duy nhất (`src/config/resolver.py`). Không module nào được đọc thẳng bảng config.
- **Schema 0001 giữ phần rẻ + chắc chắn, cột phụ thuộc bước-verify để phase đó tự thêm (M21).** Cột chắc chắn P1–P4 cần (channel identity, `conversation.channel_type`, `external_thread_id`, `last_customer_message_at`, `config_version_id` trên message/conversation) **có ngay ở 0001**. Nhưng: cột `message.rating*`/`corrected_content` (P6) và cột cơ chế handoff phụ thuộc Conversation Routing của IG (`messenger_takeover_app_id` và tương tự — cơ chế Meta vừa đổi 8/2026, còn đổi tiếp) **dời sang migration của P5/P6, sau bước verify** — `ADD COLUMN nullable` bằng Alembic là chi phí chuẩn, không phải tai nạn cần front-load. Xem mục "Cross-check schema cho P5–P6" bên dưới.
- **Tách bí mật khỏi cấu hình nghiệp vụ.** Env = infra + secret (DB URL, Redis, API key nhà cung cấp, khoá mã hoá). DB config = giá trị nghiệp vụ (prompt, ngưỡng, model id, đơn giá token, budget). Credential của kênh lưu DB nhưng **mã hoá** bằng Fernet với khoá từ env.
- **Đặt tên file:** thư mục + file tài liệu = kebab-case; file Python = **snake_case** (bắt buộc để import được — đây là ngoại lệ có chủ đích so với quy tắc kebab-case chung, ghi rõ trong README).
- **Meta App Review có lead time nhiều tuần** (researcher-02 §1.4) ⇒ track hồ sơ Meta khởi động ngay ở P1, chạy song song, không chờ P5.
- Mọi file code giữ **dưới 200 dòng**; module nào phình thì tách theo chức năng (service / repository / schema / router).

## Requirements

### Functional

1. `docker compose up` dựng: postgres 16 + pgvector, redis 7, api (FastAPI), worker (Taskiq), caddy (chỉ bật ở profile prod).
2. `GET /health` (liveness) và `GET /ready` (kiểm tra DB + Redis) trả JSON.
3. Alembic migration 0001 tạo **toàn bộ schema nền** (bảng liệt kê ở Architecture) + `CREATE EXTENSION IF NOT EXISTS vector`.
4. Auth admin: `POST /api/admin/auth/login`, `POST /api/admin/auth/logout`, `GET /api/admin/auth/me`. Session cookie HttpOnly + SameSite=Lax + Secure (prod). Role `admin` (toàn quyền) / `editor` (sửa config, không quản user).
5. Rate limit theo IP + theo route, tham số đọc từ config DB, lưu counter trên Redis.
6. Config engine API: list versions (server-side pagination), get version, tạo/sửa draft, publish, rollback, diff 2 version.
7. Resolver: `get_active_config(workspace_id)` (cache Redis) và `get_config_version(version_id)` (không cache) trả về object Pydantic `AgentConfig` đã validate.
8. Seed script: workspace id=1, user admin đầu tiên (email/mật khẩu từ env), config version 1 = default port từ prompt legacy, publish luôn.
9. Worker Taskiq chạy được + scheduler có 1 task heartbeat để chứng minh cron hoạt động.
10. Track Meta (song song): tạo Meta app, nộp business verification, thêm tester, dựng endpoint webhook tối thiểu (verify challenge + HMAC + echo) **chỉ để quay screencast App Review** — không có logic agent.

### Non-functional

- Mọi cột thời gian `TIMESTAMPTZ`, app ghi `datetime.now(timezone.utc)`. Không dùng `datetime.now()` trần.
- Mật khẩu hash bằng Argon2id. Session token lưu **hash SHA-256**, không lưu token thô.
- Structured logging JSON + `request_id` (contextvar) trên mọi log line. Không log PII (tên, SĐT, số tài khoản) và không log secret.
- `ruff check` + `ruff format` sạch; `pytest` xanh không cần mạng ngoài.
- Mọi thay đổi schema **chỉ qua Alembic migration**. Cấm mọi hình thức "push schema" trực tiếp.

## Architecture

### Cây thư mục (tạo ở phase này)

```
customer-service-ai/
├─ docker/{Dockerfile.api,Dockerfile.worker,Caddyfile}
├─ docker-compose.yml            # dev: postgres, redis, api, worker
├─ docker-compose.prod.yml       # thêm caddy, bỏ port mapping DB ra ngoài
├─ .env.example  .gitignore  .dockerignore  README.md
├─ pyproject.toml                # deps + ruff + pytest config
├─ alembic.ini
├─ migrations/{env.py,script.py.mako,versions/}
├─ src/
│  ├─ app/{main.py,settings.py,lifespan.py,middleware.py,router.py}
│  ├─ core/{db.py,redis_client.py,security.py,password.py,rate_limit.py,
│  │        logging.py,errors.py,pagination.py,time_utils.py,
│  │        id_generator.py,crypto.py,base_model.py}
│  ├─ auth/{models.py,schemas.py,service.py,dependencies.py,router.py}
│  ├─ config/{models.py,schemas.py,defaults.py,service.py,resolver.py,diff.py,router.py}
│  ├─ channels/{models.py,schemas.py,router.py}     # channel + conversation + message + dedup
│  ├─ catalog/__init__.py   # rỗng, P2
│  ├─ agent/__init__.py     # rỗng, P3
│  ├─ orders/__init__.py    # rỗng, P3
│  ├─ payments/__init__.py  # rỗng, P3
│  ├─ training/__init__.py  # rỗng, P6
│  ├─ usage/{models.py}     # llm_usage + channel_daily_usage
│  ├─ webhooks/{meta_stub_router.py}   # tối thiểu cho screencast App Review
│  └─ worker/{broker.py,scheduler.py,tasks/__init__.py,tasks/heartbeat.py}
├─ scripts/{seed.py,create_admin.py}
└─ tests/{conftest.py,test_health.py,test_auth.py,test_config_engine.py,test_rate_limit.py}
```

### Schema migration 0001

Quy ước chung: `id BIGSERIAL PK` (trừ chỗ ghi rõ UUID), `workspace_id BIGINT NOT NULL DEFAULT 1` trên mọi bảng thuộc tenant, `created_at`/`updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`.

| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `workspace` | `id`, `name`, `is_active` | Seed 1 dòng id=1. **M23:** KHÔNG có cột `timezone` — timezone hiển thị/rollup là **1 giá trị global** (`config.general.timezone`) đọc qua 1 helper `core/time_utils.py:display_tz()`; cột `workspace_id` giữ để mở multi-workspace sau, nhưng không tham số hoá logic ngày tháng theo tenant |
| `app_user` | `workspace_id`, `email` (unique), `password_hash`, `full_name`, `role` (`admin`\|`editor`), `is_active`, `last_login_at` | Argon2id |
| `user_session` | `id UUID PK`, `user_id`, `token_hash` (unique), `expires_at`, `revoked_at`, `ip`, `user_agent` | Lưu hash, không lưu token |
| `agent_config_version` | `workspace_id`, `version_no` (unique theo workspace), `status` (`draft`\|`published`\|`archived`), `name`, `payload JSONB`, `parent_version_id`, `note`, `created_by`, `published_at`, `published_by` | Partial unique index: tối đa 1 `published`/workspace |
| `config_audit_log` | `workspace_id`, `config_version_id`, `action` (`create_draft`\|`update_draft`\|`publish`\|`rollback`), `actor_user_id`, `diff_json JSONB`, `created_at` | Chỉ ghi thêm, không sửa/xoá |
| `channel` | `workspace_id`, `type` (`web`\|`messenger`\|`instagram`\|`zalo`\|`tiktok`), `name`, `external_id` (page id / IG id, unique cùng `type`), `is_enabled`, `credentials_encrypted BYTEA`, `key_version SMALLINT NOT NULL DEFAULT 1`, `settings_json JSONB`, `daily_token_budget_override` | Credential mã hoá **MultiFernet**; `key_version` = index khoá dùng để mã hoá blob này (H7, hỗ trợ xoay khoá) |
| `conversation` | `id UUID PK`, `workspace_id`, `channel_id`, `channel_type`, `external_thread_id`, `external_user_id` (PSID/IGSID), `customer_name`, `customer_phone`, `status` (`active`\|`handoff_pending`\|`handoff_human`\|`closed`), `handoff_reason`, `handoff_at`, `bot_reply_count`, `summary_text`, `summary_upto_message_id`, `config_version_id`, `last_message_at`, `last_customer_message_at`, `meta_json JSONB` | Unique `(channel_id, external_thread_id)`. `last_customer_message_at` = mốc tính cửa sổ 24h của Meta (P5) |
| `message` | `conversation_id`, `role` (`user`\|`assistant`\|`tool`\|`system`\|`note`), `content`, `tool_calls_json JSONB`, `external_message_id`, `config_version_id`, `model`, `tokens_in`, `tokens_out`, `latency_ms`, `created_at` | Index `(conversation_id, created_at)`. **M21:** cột `rating`/`rating_note`/`rating_by_user_id`/`rating_at`/`corrected_content` **dời sang migration P6** (0005) — ADD COLUMN nullable là chi phí chuẩn của Alembic, không cần front-load |
| `inbound_event` | `channel_id`, `external_event_id`, `received_at`, `payload_hash` | Unique `(channel_id, external_event_id)` = cổng dedup webhook (P5) |
| `llm_usage` | `workspace_id`, `channel_id`, `conversation_id`, `message_id`, `provider`, `model`, `purpose` (`chat`\|`embedding`\|`summary`\|`scenario`), `tokens_in`, `tokens_out`, `cached_tokens`, `unit_price_snapshot JSONB`, `cost_usd NUMERIC(12,6)`, `cost_vnd NUMERIC(14,2)`, `created_at` | Index `(workspace_id, created_at)` cho dashboard P4. `unit_price_snapshot` = bộ đơn giá của `model` tại thời điểm ghi (H12: audit chi phí, dùng fallback model đắt vẫn ghi đúng giá) |
| `channel_daily_usage` | `workspace_id`, `channel_id`, `usage_date DATE`, `tokens_in`, `tokens_out`, `cost_vnd`, `message_count` | Unique `(channel_id, usage_date)`. Bảng đếm nhanh để chặn budget realtime (P3) |

Bảng của P2 (`product`, `product_variant`, `product_embedding`, `kb_document`, `kb_chunk`, `sync_log`), P3 (`order`, `order_item`, `stock_reservation`, `payment_transaction`), P5 (`handoff_event`), P6 (`scenario`, `scenario_run`, `few_shot_example`) tạo ở migration riêng của phase tương ứng — **không dồn vào 0001**.

### Cross-check schema cho P5–P6 (bắt buộc rà trước khi merge migration 0001)

- [x] `channel.type` + `channel.external_id` + `channel.credentials_encrypted` → P5 cắm Page/IG account.
- [x] `conversation.channel_type` + `external_thread_id` + `external_user_id` → P5 map PSID/IGSID.
- [x] `conversation.last_customer_message_at` → P5 tính cửa sổ 24h Meta. **(giữ ở 0001 — rẻ + chắc)**
- [x] `conversation.status` + `handoff_reason` + `handoff_at` + `bot_reply_count` → P5 handoff & ngưỡng `max_bot_replies`. **(giữ ở 0001 — generic, web widget cũng dùng)**
- [x] `inbound_event` unique → P5 dedup retry của Meta. **(giữ ở 0001)**
- [x] `message.config_version_id` + `conversation.config_version_id` → P6 truy ngược "câu này do config version nào sinh ra". **(giữ ở 0001)**
- [x] `channel_daily_usage` → P3/P4 chặn budget + dashboard. **(giữ ở 0001)**
- [x] `message.rating*` / `corrected_content` → **DỜI sang migration P6 (0005)**, sau khi UI chấm điểm được verify.
- [x] Cột cơ chế handoff Meta (`messenger_takeover_app_id` và tương tự) → **DỜI sang migration P5 (0004)**, sau bước verify Conversation Routing.

Cột "giữ ở 0001" thiếu ⇒ sửa **trước** khi merge 0001. Cột "dời" thì phase tương ứng tự `ADD COLUMN` — không rà trước, không chở cột chết.

**Kết quả rà (2026-08-20):** verify bằng truy vấn `information_schema.columns` trên DB đã migrate — 14/14 cột "giữ ở 0001" có mặt, ràng buộc `uq_inbound_event` và bảng `channel_daily_usage` có mặt; 3 cột "dời" (`message.rating`, `message.corrected_content`, `conversation.messenger_takeover_app_id`) đều vắng đúng như thiết kế.

### Cấu trúc `agent_config_version.payload` (Pydantic `AgentConfig`)

```yaml
general:      { timezone }                                  # 1 giá trị global (default Asia/Ho_Chi_Minh) — xem M23
persona:      { system_prompt, closing_script, hard_rules[], max_sentences, allow_markdown }
llm:          { provider, model, temperature, max_output_tokens,
                summary_model, prompt_caching_enabled }     # KHÔNG còn auto-failover (M18): đổi provider = publish config
pricing:      { models: { "<model_id>": { input_per_1m_usd, output_per_1m_usd, cached_input_per_1m_usd } },
                embedding_per_1m_usd, usd_to_vnd }          # H12: MAP theo model_id; fail-fast khi model đang dùng thiếu giá; placeholder verify ở P3
embedding:    { provider, model, dim, batch_size }
rag:          { top_k, max_context_chars, min_similarity, include_kb, kb_top_k, exact_match_shortcut }  # H14: đường tắt SKU/title
token_saving: { max_bot_replies, handoff_keywords[], smalltalk_enabled,
                smalltalk_templates[], history_window, summary_enabled, summary_trigger_turns }
budget:       { daily_token_budget_default, over_budget_action }
orders:       { reservation_ttl_minutes, max_qty_per_item, max_items_per_order,
                order_code_prefix, order_code_length, push_to_haravan, haravan_push_trigger,
                payment_timeout_minutes,                    # H9: TTL đơn → cron expire
                lookup_max_attempts, lookup_lockout_minutes, # M16: khoá tra cứu theo đơn ở DB
                pending_payment_alert_hours }               # H9: alert đơn treo quá lâu (SePay cạn retry)
payment:      { provider, bank_code, account_number, sub_account, webhook_auth_mode,  # C5: mode HMAC-only ở default
                qr_template, transfer_content_template }
handoff:      { enabled, notify_targets[], web_widget_ask_phone }   # M21: messenger_takeover_app_id dời sang P5 sau verify
sync:         { haravan_cron, page_size, full_sync_hour, webhook_enabled,
                mass_deactivation_abort_pct }               # M19: ngưỡng abort khi full sync sắp ẩn quá nhiều
runtime:      { conversation_lock_ttl_seconds, conversation_lock_renew_seconds,  # M17: lock TTL > max turn + renewal
                task_max_retries, task_retry_backoff_seconds }         # H8: retry policy Taskiq
limits:       { rate_limit_public_per_minute, rate_limit_admin_per_minute, max_message_chars }
```

Mọi field có default trong `src/config/defaults.py`. **Không giá trị nghiệp vụ nào được viết cứng trong code** — nếu cần một con số, nó phải là field của `AgentConfig`.

**Config path được bảo vệ (C4) — publish yêu cầu role `admin`:** danh sách `PROTECTED_CONFIG_PATHS = {payment.*, orders.push_to_haravan, orders.haravan_push_trigger, payment.webhook_auth_mode, llm.model, llm.provider}` là **hằng số trong `src/config/service.py`** (KHÔNG để trong AgentConfig — nếu editor sửa được thì tự gỡ được bảo vệ; đây là ranh giới bảo mật, ngoại lệ hợp lệ của luật "mọi thứ là config"). Draft đụng path bảo vệ vẫn cho `editor` sửa, nhưng `publish` bị chặn nếu diff chứa path bảo vệ và actor không phải `admin` (kiểm ở backend, không ở UI). Đổi `payment.account_number` ⇒ ghi audit + phát alert out-of-band (dùng `Notifier` P5).

### Luồng dữ liệu

**Đăng nhập:** `POST /login {email,password}` → tra `app_user` theo email (so sánh hash kể cả khi user không tồn tại để chống timing attack) → sinh token ngẫu nhiên 32 byte → lưu `user_session(token_hash=sha256(token))` → `Set-Cookie: sid=<token>` HttpOnly/Secure/SameSite=Lax, TTL theo config → request sau: dependency `get_current_user` đọc cookie → hash → tra session chưa hết hạn/chưa revoke → nạp user → check role.

**Publish config (C4 + M20):** `PUT /config/versions/{id}` (draft) → validate bằng `AgentConfig` → lưu payload. `POST /config/versions/{id}/publish` → **C4: nếu diff chứa `PROTECTED_CONFIG_PATHS` mà actor không phải `admin` → 403 (kiểm ở backend trước khi mở transaction)** → transaction: khoá dòng workspace → version đang `published` → `archived` → version này → `published` + `published_at/by` → ghi `config_audit_log(action=publish, diff_json)` → **DELETE Redis key `config:active:{workspace_id}` (M20: xoá key ngay trong bước publish, không pubsub)** → commit. Nếu diff đụng `payment.account_number` → enqueue alert out-of-band.

**Đọc config (M20 — chỉ 1 tầng cache Redis, deploy 1 instance):** `resolver.get_active_config(ws)` → thử Redis key `config:active:{ws}` (TTL từ env, mặc định 300s) → miss thì đọc DB, parse `AgentConfig`, `SET` cache. **KHÔNG có cache tiến trình, KHÔNG pubsub, KHÔNG subscriber lifecycle** — 1 `GET` Redis/tin nhắn là chi phí muỗi so với 1 lời gọi LLM. Publish xoá key ⇒ lượt kế tiếp đọc DB mới (đạt "≤ 1s không restart" mà không cần cache local). Khi nào scale nhiều replica thì thêm pubsub (điểm nối để sẵn); nếu thêm thì **bắt buộc** kèm test đa-instance ở P7.

**Rollback:** `POST /config/versions/{id}/rollback` → **không** sửa version cũ; clone payload của version đích thành version mới (`parent_version_id` = đích) rồi publish → lịch sử bất biến, audit truy được.

### Độ tin cậy hàng đợi Taskiq (H8) — chốt ở P1, mọi phase sau tuân theo

- **Broker `ListQueueBroker` là at-most-once** (worker BRPOP rồi chết = mất task). Vì vậy **quy tắc cứng toàn dự án:** mọi task **có side-effect** phải có **cột trạng thái trong Postgres** + **1 cron quét lại** hàng chưa hoàn tất — hàng đợi chỉ là "đường nhanh", Postgres là nguồn phục hồi. Áp cho: `push_order_to_haravan` (đã có `haravan_push_status`), `notify_handoff` (dùng `handoff_event.notified_at IS NULL`, P3/P5), `embed_products` (dựa `product_embedding` thiếu), `process_inbound_message` (dựa `message(role=user)` chưa có phản hồi, P5).
- **Retry/max-attempts:** cấu hình `runtime.task_max_retries` + backoff `runtime.task_retry_backoff_seconds`. Quá số lần → task vào trạng thái `failed` trong bảng nghiệp vụ tương ứng + **alert** (không im lặng). Poison message (crash lặp) không được chiếm worker vô hạn: dừng ở `task_max_retries`, đánh dấu `failed`, để cron/người xử lý.
- **Redis là điểm chết tương quan** (broker + scheduler + lock + rate limit + cache đều trên 1 Redis). Thiết kế "Redis down degradation" (webhook vẫn ghi DB + trả 200, xử lý dồn khi Redis sống lại) đặc tả đầy đủ ở **P7**; P1 chỉ chốt quy tắc "side-effect task = Postgres status + cron re-scan" để các phase sau không phát sinh task mồ côi.

### Mã hoá credential + xoay khoá (H7)

- `core/crypto.py` dùng **`MultiFernet`**: `APP_ENCRYPTION_KEYS` là danh sách khoá (mới nhất đứng đầu để mã hoá; các khoá cũ giải mã được). Ghi kèm `channel.key_version` = index khoá đã dùng. Xoay khoá = thêm khoá mới lên đầu list → chạy routine `re-encrypt` quét mọi `channel` `key_version < current`, giải mã bằng khoá tương ứng rồi mã hoá lại bằng khoá mới, cập nhật `key_version`. Routine này **phải có test** (không để "xoay khoá bằng tay lúc sự cố").
- Khoá mã hoá **để ở trình quản lý bí mật tách khỏi host DB** (không nằm chung `.env` với backup DB); nếu buộc dùng `.env` thì backup DB **luôn mã hoá** (xem P7 H7). Rò `.env` + dump plaintext = giải mã trivial ⇒ hai thứ phải tách.

### Đơn giá theo model (H12)

- `pricing.models` là **map theo `model_id`**; `usage_recorder` tra giá theo đúng `model` của lời gọi (chat/summary/embedding có thể khác model) → **fail-fast/alert khi model đang dùng thiếu giá** (không âm thầm tính giá model chính cho model khác). Lưu `llm_usage.unit_price_snapshot` = bộ giá đã dùng để tính, phục vụ audit + đối soát hoá đơn provider (P7).

### Tiên quyết track Meta (H13) — khởi động từ P1, không chờ P7

- Webhook Meta cần **endpoint HTTPS công khai** để verify challenge + reviewer test → dựng **subdomain + tunnel/VPS mini từ tuần 1** (deploy prod đầy đủ vẫn ở P7). Không để track Meta chạy trên localhost.
- App Review với `pages_messaging`/`instagram_business_manage_messages` **bắt buộc**: trang **Privacy Policy URL** + **Data-Deletion callback/URL** → làm ở **P7 khi nộp review** (validate 2026-08-19: dev mode trước, duyệt sau). P1 chỉ tạo Meta app + business verification + webhook stub cho dev-mode testing.
- **Chiến lược App Review (validate 2026-08-19): dev mode trước, duyệt sau.** Toàn bộ P1–P6 chạy bằng **dev mode (25 tester)** — đủ để hoàn thiện kỹ thuật. **Nộp App Review dời tới P7 (sát launch)**, khi sản phẩm đã hoàn chỉnh và screencast là use case thật ⇒ giảm rủi ro reject. App Review **không nằm trên đường găng của P5**; P5 nghiệm thu bằng dev mode. Tiên quyết hồ sơ (privacy policy, data-deletion) làm ở P7 lúc nộp; **HTTPS công khai (tunnel/subdomain) vẫn cần từ tuần 1** vì webhook dev mode cũng đòi HTTPS.

## Related Code Files

**Tạo mới** (đường dẫn đầy đủ, gốc `d:\MyProject\customer-service-ai\`):

- `pyproject.toml`, `.env.example`, `.gitignore`, `.dockerignore`, `README.md`, `alembic.ini`
- `docker-compose.yml`, `docker-compose.prod.yml`, `docker/Dockerfile.api`, `docker/Dockerfile.worker`, `docker/Caddyfile`
- `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_foundation.py`
- `src/app/main.py`, `src/app/settings.py`, `src/app/lifespan.py`, `src/app/middleware.py`, `src/app/router.py`
- `src/core/db.py`, `src/core/base_model.py`, `src/core/redis_client.py`, `src/core/security.py`, `src/core/password.py`, `src/core/rate_limit.py`, `src/core/logging.py`, `src/core/errors.py`, `src/core/pagination.py`, `src/core/time_utils.py`, `src/core/id_generator.py`, `src/core/crypto.py`
- `src/auth/models.py`, `src/auth/schemas.py`, `src/auth/service.py`, `src/auth/dependencies.py`, `src/auth/router.py`
- `src/config/models.py`, `src/config/schemas.py`, `src/config/defaults.py`, `src/config/service.py`, `src/config/resolver.py`, `src/config/diff.py`, `src/config/router.py`
- `src/channels/models.py`, `src/channels/schemas.py`, `src/channels/router.py`
- `src/usage/models.py`
- `src/webhooks/meta_stub_router.py`
- `src/worker/broker.py`, `src/worker/scheduler.py`, `src/worker/tasks/heartbeat.py`
- `scripts/seed.py`, `scripts/create_admin.py`
- `tests/conftest.py`, `tests/test_health.py`, `tests/test_auth.py`, `tests/test_config_engine.py`, `tests/test_rate_limit.py`

**Sửa:** không có (greenfield). **Xoá:** không có.

## Implementation Steps

1. **Khởi tạo git — DỪNG LẠI TRƯỚC KHI CHẠY.** Hỏi chủ repo và chờ trả lời: (1) đẩy lên GitHub account nào — `midomax-hoa` (SSH host `github.com`) hay `nhonhoatran` (SSH host alias `github-nhonhoa`); (2) email dùng cho commit; (3) tên repo trên GitHub. **Chỉ sau khi có câu trả lời** mới chạy `git init`, `git config user.email` (mức local, không `--global`), `git remote add` bằng **SSH alias** (không dùng URL HTTPS), rồi push. Kiểm chứng account: `ssh -T git@github-nhonhoa` phải trả `Hi nhonhoatran!`.
2. `pyproject.toml`: python 3.12; deps `fastapi`, `uvicorn[standard]`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pgvector`, `pydantic`, `pydantic-settings`, `redis`, `taskiq`, `taskiq-redis`, `taskiq-fastapi`, `argon2-cffi`, `cryptography`, `httpx`, `sse-starlette`, `python-multipart`; dev: `pytest`, `pytest-asyncio`, `ruff`, `respx`. Cấu hình `[tool.ruff]` (line-length 100) và `[tool.pytest.ini_options]`.
3. Docker Compose dev: service `db` (image `pgvector/pgvector:pg16`, volume, healthcheck `pg_isready`), `redis` (7-alpine, appendonly), `api` (build `docker/Dockerfile.api`, `depends_on` healthy, mount `./src` để reload), `worker` (cùng image, command chạy taskiq worker + scheduler). `docker-compose.prod.yml` thêm `caddy` reverse proxy, bỏ expose cổng DB/Redis ra host.
4. `.env.example`: `DATABASE_URL` (postgresql+asyncpg://...), `REDIS_URL`, `APP_SECRET_KEY`, `APP_ENCRYPTION_KEYS` (**danh sách khoá MultiFernet, phân tách bằng dấu phẩy, mới nhất đầu** — H7), `SESSION_TTL_HOURS`, `CONFIG_CACHE_TTL_SECONDS`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` (chỉ dùng khi seed), `LOG_LEVEL`, `ENVIRONMENT`. Khoá provider LLM/Haravan/SePay/Meta thêm ở phase dùng tới. **Không commit `.env` thật.**
5. `src/app/settings.py`: `Settings(BaseSettings)` đọc env, cache bằng `lru_cache`. Chỉ chứa infra + secret, tuyệt đối không chứa giá trị nghiệp vụ.
6. `src/core/db.py`: `create_async_engine(pool_pre_ping=True)`, `async_sessionmaker(expire_on_commit=False)`, dependency `get_session` (mở/commit/rollback/close). `src/core/base_model.py`: `DeclarativeBase` + mixin `TimestampMixin` (`created_at`/`updated_at` kiểu `DateTime(timezone=True)`, server_default `now()`).
7. `src/core/time_utils.py`: `utc_now()` duy nhất; thêm rule ruff/review cấm `datetime.now()` trần. `src/core/id_generator.py`: `new_order_code(prefix, length)` dùng `secrets.choice` trên bảng chữ Crockford base32 đã bỏ ký tự dễ nhầm (`I`, `L`, `O`, `U`) → `DH-7K3M9Q`.
8. `src/core/crypto.py` (**H7 — MultiFernet, có key-versioning**): `encrypt(str) -> (bytes, key_version)` / `decrypt(bytes, key_version) -> str` dùng `MultiFernet` khởi tạo từ danh sách `APP_ENCRYPTION_KEYS` (env, mới nhất đầu list); trả `key_version` để lưu vào `channel.key_version`. Hàm `rotate_channel_credentials()` quét `channel.key_version < current`, giải mã + mã hoá lại bằng khoá mới (có test). Kèm `mask_secret()` cho log.
9. Viết model SQLAlchemy 2.0 (`Mapped[...]` + `mapped_column`) theo bảng ở mục Architecture: `src/auth/models.py` (app_user, user_session), `src/config/models.py` (agent_config_version, config_audit_log), `src/channels/models.py` (workspace, channel, conversation, message, inbound_event), `src/usage/models.py` (llm_usage, channel_daily_usage). File nào vượt 200 dòng thì tách theo bảng.
10. Alembic async: `alembic init -t async migrations`; sửa `migrations/env.py` đọc `DATABASE_URL` từ settings, import module `src.core.base_model` + tất cả model để `target_metadata` đầy đủ, đăng ký kiểu `vector` cho autogenerate. Sinh migration: `alembic revision --autogenerate -m "foundation"`; **đọc lại SQL sinh ra trước khi apply**; thêm thủ công `op.execute("CREATE EXTENSION IF NOT EXISTS vector")` lên đầu `upgrade()` và các partial unique index (1 published config/workspace). Apply bằng `alembic upgrade head`. **Không dùng bất kỳ cách push schema trực tiếp nào.**
11. `src/core/logging.py`: JSON formatter + `request_id` contextvar; `src/app/middleware.py`: middleware gán `X-Request-ID`, đo thời gian, thêm security headers (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` — trừ route widget ở P4). `src/core/errors.py`: exception handler chuẩn hoá body lỗi `{error: {code, message}}`, không leak stacktrace ra client.
12. `src/core/rate_limit.py`: sliding-window counter trên Redis (`INCR` + `EXPIRE`), key theo `route:ip`; limit đọc từ `config.limits.*` qua resolver. Fallback khi Redis chết: **fail-open cho route đọc thông thường**, nhưng **fail-closed (hoặc rơi về in-process limiter chặt) cho route login VÀ route tra cứu đơn** (M16 — tra cứu đơn là đường lộ PII, không được mất throttle khi Redis chập). Phát **alert khi Redis unavailable** để cửa sổ fail-open ngắn + nhìn thấy được. (Đếm sai theo từng đơn ở DB — chống brute-force xuyên outage — làm ở P3/P4.)
13. Auth: `password.py` (Argon2id hash/verify), `service.py` (login, logout, revoke, dọn session hết hạn), `dependencies.py` (`get_current_user`, `require_role("admin")`), `router.py` (login/logout/me). Login có rate-limit riêng chặt hơn (theo IP **và** theo email).
14. `src/config/schemas.py`: Pydantic `AgentConfig` với đầy đủ section ở mục Architecture, mỗi field có default + ràng buộc (vd `max_bot_replies >= 1`, `rag.top_k 1..20`, `pricing.usd_to_vnd > 0`, `runtime.conversation_lock_ttl_seconds > max turn dự kiến`). **H12:** `pricing.models` là `dict[model_id -> {input/output/cached_input_per_1m_usd}]`; validator cảnh báo nếu `llm.model`/`llm.summary_model` không có trong map. `defaults.py`: `DEFAULT_CONFIG` — port nguyên văn prompt tiếng Việt từ `D:\MyProject\rag\src\lib\llm\sales-system-prompt.ts` vào `persona.system_prompt` + `closing_script` (5 bước) + `hard_rules[]`; model id và các bộ `pricing.models[...]` để **placeholder kèm comment "verify ở P3"**. `general.timezone` default `Asia/Ho_Chi_Minh`; `orders.order_code_length` default **10** (không phải 6 — M16/H8 tăng không gian mã), `orders.payment_timeout_minutes` default **1440** (24h — validate 2026-08-19; phải > reservation TTL 15'). `llm.provider` default **`gemini`**, `llm.model` = Gemini flash-class (placeholder — validate 2026-08-19 "ưu tiên rẻ"; verify id + giá chính chủ ở P3).
15. `src/config/service.py`: `create_draft(from_version|from_active)`, `update_draft`, `publish`, `rollback_to`, `list_versions(page,size,sort)`, `get_version`. **C4:** `publish(version_id, actor)` — tính diff so bản đang published; nếu bất kỳ path nào khớp `PROTECTED_CONFIG_PATHS` (hằng số trong module này: `payment.*`, `orders.push_to_haravan`, `orders.haravan_push_trigger`, `payment.webhook_auth_mode`, `llm.model`, `llm.provider`) mà `actor.role != 'admin'` → raise 403 **trước** khi mở transaction. Diff đụng `payment.account_number` → enqueue alert out-of-band. Mọi hàm ghi tạo `config_audit_log` trong cùng transaction. `diff.py`: so sánh 2 payload trả về danh sách `{path, old, new}` (JSON path phẳng) — dùng chung cho gate C4 và UI diff P4.
16. `src/config/resolver.py` (**M20 — 1 tầng Redis**): `get_active_config(ws)` (chỉ cache Redis, không cache tiến trình), `get_config_version(id)` (không cache), `invalidate(ws)` = **DELETE Redis key** (gọi trong transaction publish, không pubsub). Bỏ subscriber lifecycle trong `lifespan.py`.
17. `src/config/router.py` + `src/channels/router.py`: REST dưới `/api/admin/...`, **phân trang/sắp xếp/lọc phía server** (`page`, `size`, `sort`, `q`) qua helper `core/pagination.py`. Route ghi yêu cầu role `editor` trở lên; quản lý user yêu cầu `admin`.
18. Worker: `src/worker/broker.py` (`ListQueueBroker` Redis + result backend) — **H8: cấu hình retry/backoff từ `config.runtime.task_max_retries`/`task_retry_backoff_seconds`; quá số lần → task đánh dấu `failed` ở bảng nghiệp vụ + alert (không nuốt lỗi)**; `scheduler.py` (taskiq scheduler, khai báo cron); `tasks/heartbeat.py` (ghi log mỗi 5 phút — chứng minh cron chạy). Chốt quy tắc dự án ở README: **mọi task có side-effect = cột trạng thái Postgres + 1 cron quét lại** (xem mục "Độ tin cậy hàng đợi Taskiq"). Worker dùng chung `src/core/db.py`, **không** import module FastAPI app.
19. `scripts/seed.py`: tạo workspace 1, channel `web` mặc định, user admin từ env, config version 1 từ `DEFAULT_CONFIG` và publish. Idempotent (chạy lại không nhân bản).
20. Track Meta (chạy song song, không chặn code) — **H13 bổ sung tiên quyết cứng**: (a) tạo Meta App, bật Messenger + Instagram product, nộp **business verification** (lead time dài — làm sớm nhất có thể), thêm 25 tester; (b) **dựng endpoint HTTPS công khai từ tuần 1** (subdomain + tunnel/VPS mini) trỏ về stub — Meta không verify được localhost; (c) **tạo trang Privacy Policy (URL công khai) + endpoint/URL Data-Deletion callback** (bắt buộc cho App Review — thiếu là reject); (d) `src/webhooks/meta_stub_router.py`: `GET /api/webhooks/meta` trả `hub.challenge`, `POST` verify `X-Hub-Signature-256` (so sánh hằng thời gian) rồi echo. Ghi App ID/Secret/Verify Token vào trình quản lý bí mật, **không commit**. **Không nộp review bằng screencast echo** — dời mốc nộp sang khi P3 chạy được hội thoại thật (screencast phải thể hiện use case thật, tránh reject "unable to verify use case").
21. Tests: `conftest.py` (fixture DB test dùng transaction rollback hoặc schema riêng, fixture httpx AsyncClient, fake Redis), `test_health.py`, `test_auth.py` (login sai/đúng, session hết hạn, phân quyền editor bị chặn route admin), `test_config_engine.py` (draft→publish→resolver trả version mới; rollback tạo version mới chứ không sửa cũ; chỉ 1 published tại một thời điểm; validate payload sai bị 422), `test_rate_limit.py`.
22. `README.md`: cách chạy dev, quy ước đặt tên (kebab-case cho thư mục/tài liệu, snake_case cho `.py`), quy tắc **mọi thay đổi schema phải qua Alembic**, quy tắc commit tiếng Anh dạng conventional commit.

## Todo List

- [~] 1. Hỏi chủ repo về GitHub account/email/tên repo → `git init` + `user.email` local xong (account `midomax-hoa`, `dev03@midomax.vn`). **Còn lại:** chưa biết tên repo trên GitHub ⇒ chưa `git remote add`, chưa push
- [x] 2. `pyproject.toml` + ruff + pytest config
- [x] 3. Docker Compose dev + prod + Dockerfile api/worker + Caddyfile
- [x] 4. `.env.example` + `.gitignore` (chặn `.env`)
- [x] 5. `settings.py` (chỉ infra/secret)
- [x] 6. `core/db.py` + `base_model.py` (TimestampMixin timestamptz)
- [x] 7. `core/time_utils.py` + `core/id_generator.py` (mã base32 ngẫu nhiên)
- [x] 8. `core/crypto.py` (**MultiFernet + key_version + rotate routine có test**) + mask secret khi log
- [x] 9. Model SQLAlchemy: auth, config, channels (workspace/channel(+`key_version`)/conversation/message(**không** rating cols)/inbound_event), usage(+`unit_price_snapshot`) — `channels/models.py` tách thành `models.py` (workspace/channel) + `conversation_models.py` để giữ dưới 200 dòng
- [x] 10. Alembic async + migration 0001 (+ `CREATE EXTENSION vector`, partial unique index) — `0001_foundation.py`, đã chạy `upgrade head` + `downgrade base` sạch
- [x] 11. **Rà cross-check schema P5–P6** (giữ cột "0001", dời cột rating→P6/handoff-mechanism→P5) — đã verify bằng query information_schema: 14/14 cột phải-có đều tồn tại, 3 cột phải-hoãn đều vắng
- [x] 12. Logging JSON + request id + error handler + security headers
- [x] 13. Rate limit Redis (config-driven, **fail-closed cho login + tra cứu đơn**, alert khi Redis down)
- [x] 14. Auth: password, service, dependencies, router
- [x] 15. `AgentConfig` schema (+ `general.timezone`, `pricing.models` map, `runtime.*`, `orders.payment_timeout_minutes`/lookup) + `defaults.py` (port prompt legacy, model/giá placeholder, `order_code_length`=10) — giá + model id là placeholder giá 0, verify ở P3
- [x] 16. Config service: draft/update/publish (**C4: gate PROTECTED_CONFIG_PATHS theo role admin + alert `payment.account_number`**)/rollback/list + audit log
- [x] 17. Config diff (dùng chung cho gate C4 + UI)
- [x] 18. Resolver **1 tầng Redis** (M20: DELETE key trong publish, không pubsub/không cache tiến trình)
- [x] 19. Admin router config + channel (pagination/sort/filter phía server)
- [x] 20. Worker Taskiq + scheduler + heartbeat (**H8: retry/backoff config, quy tắc side-effect = Postgres status + cron**) — cron đã verify nổ đúng 1 lần/5 phút, worker tiêu thụ được
- [x] 21. `scripts/seed.py` idempotent
- [~] 22. Track Meta: **webhook stub đã xong + có test** (`src/webhooks/meta_stub_router.py`). **Chưa làm (việc vận hành, cần quyền truy cập Meta Business):** tạo app, business verification, thêm 25 tester, dựng HTTPS công khai (tunnel/VPS)
- [x] 23. Tests + `ruff check` sạch — 55 test xanh, `ruff check` + `ruff format` sạch
- [x] 24. README (quy ước đặt tên, luật Alembic, luật commit tiếng Anh)

## Success Criteria

- `docker compose up -d` rồi `curl /health` → 200; `/ready` → 200 khi DB+Redis sống, 503 khi tắt DB.
- `alembic upgrade head` chạy sạch trên DB rỗng; `alembic downgrade base` cũng chạy sạch (migration có `downgrade` thật).
- Đăng nhập bằng user seed → nhận cookie; gọi `/api/admin/auth/me` → 200. Thiếu cookie → 401. Editor gọi route quản lý user → 403.
- Sửa `persona.system_prompt` trong draft → publish → gọi resolver (qua endpoint debug hoặc test) thấy nội dung mới **trong ≤ 1s** mà không restart process.
- Rollback về version cũ tạo ra version mới (`version_no` tăng), version cũ giữ nguyên payload.
- Bắn 100 request/phút vào route public → nhận 429 đúng ngưỡng đọc từ config.
- `pytest` xanh, không gọi mạng ngoài. `ruff check` không lỗi.
- Rà `grep -rn "datetime.now()" src/` → 0 kết quả (ngoài `time_utils.py`).
- Rà giá trị nghiệp vụ hardcode: `grep -rn` các số ngưỡng trong `src/` → chỉ tồn tại trong `config/defaults.py`.

### Test matrix

| Loại | Phạm vi |
|---|---|
| Unit | password hash/verify, `id_generator` (độ dài, bảng chữ, không trùng trong 10k lần sinh), `crypto` round-trip, `diff` |
| Integration (DB thật trong container) | migration up/down, config draft→publish→rollback, chỉ 1 published, audit log ghi đủ, phân trang server-side |
| Integration (Redis) | rate limit đếm đúng, cache invalidate sau publish |
| E2E (httpx) | login → tạo draft → publish → đọc active config |
| Thủ công | `docker compose up` từ máy sạch; webhook stub Meta trả `hub.challenge` + verify HMAC |

## Risk Assessment

| Rủi ro | Khả năng | Tác động | Giảm thiểu |
|---|---|---|---|
| Schema thiếu cột mà P5/P6 cần → migration đau về sau | Trung bình | Cao | Checklist cross-check bắt buộc (bước 11) trước khi merge 0001 |
| Alembic autogenerate không nhận kiểu `vector` | Cao | Trung bình | Đăng ký `ischema_names['vector']` trong `env.py`; luôn đọc lại SQL trước khi apply (researcher-01 §3) |
| Cache config stale (M20 — deploy 1 instance) | Thấp | Cao (khách nhận prompt cũ) | 1 tầng Redis + DELETE key trong publish (không cache tiến trình ⇒ không có stale local); nếu về sau thêm replica + pubsub thì **bắt buộc** test đa-instance ở P7 |
| Insider `editor` publish `payment.*`/`llm.model` (C4) | Trung bình | Rất cao (chuyển tiền khách sang tài khoản lạ) | Gate `PROTECTED_CONFIG_PATHS` theo role admin ở backend; alert out-of-band khi đổi `payment.account_number` |
| Rò `APP_ENCRYPTION_KEY` + dump plaintext → giải mã token Page/IG (H7) | Thấp | Rất cao | MultiFernet + key_version + xoay khoá có test; khoá tách khỏi host DB; backup mã hoá (P7) |
| Business verification Meta bị từ chối / kéo dài | Trung bình | Cao (chặn P5) | Khởi động từ P1; dev mode 25 tester đủ để demo; P5 không chặn P6/P7 |
| Thời gian sai lệch do timezone (lỗi đã gặp ở dự án cũ) | Trung bình | Cao | `timestamptz` toàn bộ + chỉ dùng `utc_now()` + test khẳng định tzinfo |
| Bí mật lọt vào git | Thấp | Rất cao | `.gitignore` chặn `.env*`; chỉ commit `.env.example`; review trước khi push |
| File phình > 200 dòng | Cao | Thấp | Tách theo bảng/chức năng ngay khi vượt |

**Rollback plan:** phase chưa có traffic thật ⇒ rollback = `alembic downgrade -1` + `git revert` commit tương ứng + `docker compose down -v` dựng lại DB dev. Không có dữ liệu production cần bảo toàn ở phase này.

## Security Considerations

- Cookie session: HttpOnly, `SameSite=Lax`, `Secure` khi `ENVIRONMENT=production`, TTL từ env; logout revoke server-side (không chỉ xoá cookie).
- Lưu **hash** session token; brute-force login bị chặn bằng rate limit theo IP + theo email; thông báo lỗi login luôn chung chung ("email hoặc mật khẩu không đúng").
- Phân quyền kiểm ở dependency, không kiểm ở tầng UI.
- Credential kênh mã hoá **MultiFernet** trong DB (kèm `key_version`); khoá ở trình quản lý bí mật **tách khỏi host DB**; có routine + test xoay khoá; API admin không bao giờ trả credential thô (chỉ trạng thái + 4 ký tự cuối).
- **Tách quyền publish (C4):** đổi `payment.*`/`orders.push_to_haravan`/`payment.webhook_auth_mode`/`llm.model|provider` chỉ role `admin` publish được (kiểm ở backend, không ở UI); đổi `payment.account_number` phát alert out-of-band.
- Webhook stub Meta verify `X-Hub-Signature-256` bằng `hmac.compare_digest`; sai chữ ký → 403 và không ghi gì.
- Endpoint public đều qua rate limit; body giới hạn kích thước (`limits.max_message_chars`).
- Log không chứa PII/secret; payload webhook chỉ log khi lỗi và đã cắt/che.

## Next Steps

- **Chặn:** P2 (catalog + RAG) cần migration 0001, worker, config `embedding.*`/`rag.*`, resolver.
- **Song song:** track Meta tiếp tục sang P2 để nộp App Review.
- **Chuẩn bị trước cho P2:** xin Haravan mở scope `com.read_orders` + `com.write_orders` (brainstorm §10.4) và tài khoản dev để test webhook — lead time do bên thứ ba.


## Kết quả thực thi (2026-08-20)

### Môi trường chạy

Máy dev không có Docker phía Windows; toàn bộ stack chạy trong **WSL Ubuntu 24.04**
(Docker 29.6.1, compose v5.2.0, Python 3.12.3). Windows chỉ có Python 3.14 nên
không dùng được — nhiều gói chưa có wheel cho 3.14.

WSL đã chạy sẵn Postgres 16 + Redis native chiếm cổng 5432/6379, nên cổng phía host
của compose được đưa thành biến: `DB_HOST_PORT` (mặc định 5433), `REDIS_HOST_PORT`
(6380), `API_HOST_PORT` (8000). Cổng bên trong container giữ nguyên.

### Bằng chứng nghiệm thu

| Tiêu chí | Kết quả |
|---|---|
| `docker compose up` → `/health` | 200 |
| `/ready` khi DB+Redis sống | `{"status":"ok","db":true,"redis":true}` |
| `/ready` khi Redis chết | 503, `redis:false` (test `test_ready_is_503_when_redis_is_down`) |
| `alembic upgrade head` trên DB rỗng | sạch, tạo 10 bảng + extension `vector` |
| `alembic downgrade base` | sạch, chỉ còn `alembic_version` |
| Đăng nhập bằng user seed → cookie → `/me` | 200, cookie HttpOnly + SameSite=Lax |
| Editor gọi route admin | 403 |
| Publish config → resolver thấy giá trị mới, không restart | **45 ms** (đo trực tiếp trên stack đang chạy) |
| Rollback | tạo version mới (`version_no`=3, `parent_version_id`=1), version cũ giữ nguyên payload |
| Rate limit route public | 60 request lọt, request thứ 61 trở đi nhận 429 — đúng `limits.rate_limit_public_per_minute` |
| Worker + cron | scheduler gửi `heartbeat` đúng 1 lần lúc `07:25:00`, worker thực thi; 0 crash trong 3 phút theo dõi |
| `pytest` | 57 test xanh, không gọi mạng ngoài |
| `ruff check` / `ruff format` | sạch |
| `grep datetime.now()` ngoài `time_utils.py` | 0 kết quả |
| Giá trị nghiệp vụ hardcode ngoài `config/` | 0 kết quả |

### Sai lệch so với plan (có chủ ý)

1. **Tách file để giữ dưới 200 dòng:**
   - `src/channels/models.py` → thêm `conversation_models.py` (conversation /
     message / inbound_event).
   - `src/config/schemas.py` → thêm `api_schemas.py` (DTO của API) và
     `sections.py` (14 section model); `schemas.py` chỉ còn `AgentConfig` gốc +
     validator xuyên section.
   - `src/config/service.py` → thêm `publish_service.py` (publish, rollback, gate
     C4, alert đổi tài khoản nhận tiền). Ranh giới rõ: đọc/draft ở `service.py`,
     đường publish có gate bảo mật ở `publish_service.py`.
2. **Thêm file `src/app/rate_limit_middleware.py`** — plan yêu cầu rate limit cho
   *mọi* route public nhưng chỉ mô tả helper; middleware này áp ngưỡng
   `limits.rate_limit_public_per_minute` / `rate_limit_admin_per_minute` cho toàn
   bộ route, miễn trừ `/health` và `/ready` (throttle probe = báo chết oan).
3. **Thêm `src/channels/credential_rotation.py`** cho routine xoay khoá (H7), tách
   khỏi `core/crypto.py` vì nó cần DB session.
4. **Thêm field `limits.rate_limit_login_per_minute`** — plan yêu cầu login có
   ngưỡng chặt riêng nhưng chưa có chỗ cấu hình.
5. **Cột thời gian có thêm default phía Python** (`default=utc_now`) bên cạnh
   `server_default=now()`. Chỉ có server default thì object sau `flush()` chưa có
   giá trị, và pydantic serialize sẽ kích IO ngoài greenlet → `MissingGreenlet`.
6. **Thêm handler cho `pydantic.ValidationError`** → 422. Config draft được validate
   trong service nên lỗi không đi qua đường `RequestValidationError` của FastAPI,
   trước khi vá thì trả 500.
7. **`ListQueueBroker(socket_timeout=None)`** — redis-py 8 mặc định
   `socket_timeout=5s` còn BRPOP của broker chờ vô hạn ⇒ worker crash-loop mỗi 5
   giây. Đây là lỗi thật đã bắt được khi chạy stack, không phải chỉnh cho đẹp.
8. **Test nhiều hơn 5 file plan liệt kê:** thêm `test_core_units.py`,
   `test_credential_rotation.py`, `test_meta_webhook.py` để phủ đủ test matrix.
9. **Dev dependency `taskiq[reload]`** cho `taskiq worker --reload` ở compose dev.

### Việc chưa xong

| Việc | Lý do | Ai làm tiếp |
|---|---|---|
| `git remote add` + push đầu tiên | Chưa biết tên repo trên GitHub. Account + email commit đã chốt (`midomax-hoa` / `dev03@midomax.vn`), đã `git init` + set `user.email` mức local | Chủ repo cho tên repo |
| Track Meta: tạo app, business verification, 25 tester, HTTPS công khai | Việc vận hành cần quyền truy cập Meta Business, không phải việc code. Webhook stub + test đã xong | Chủ hệ thống |
| Đơn giá token + model id thật | Cố ý để placeholder **giá 0**. Con số bịa nghe hợp lý sẽ tạo hoá đơn sai mà không ai phát hiện; 0đ thì lộ ngay | P3, verify từ trang giá chính chủ |
