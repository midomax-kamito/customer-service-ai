# Tóm tắt cơ sở mã (Codebase Summary)

Tài liệu này cung cấp tổng quan về cấu trúc, các module chính, và quy ước của nền tảng AI bán hàng.

## Cấu trúc thư mục

```
customer-service-ai/
├── src/                          # Backend (FastAPI + async)
│   ├── agent/                    # Orchestrator, guard, tool execution
│   │   ├── chat_stream.py        # Unified pipeline for all channels
│   │   ├── guard.py              # Pre-LLM filtering (handoff, template, budget)
│   │   ├── prompt_builder.py     # Prompt assembly with RAG context
│   │   └── tools/                # 6 business tools (search, reserve, order, etc.)
│   ├── channels/                 # Inbound/outbound abstraction layer
│   │   ├── base_adapter.py       # Channel adapter contract
│   │   ├── adapter_registry.py   # channel.type → adapter class mapping
│   │   ├── meta/                 # Messenger, Instagram implementation
│   │   ├── web/                  # Web widget session + CORS
│   │   ├── notify/               # Telegram, email notifiers
│   │   └── meta/inbound_service.py  # Transaction: dedup → conversation → message
│   ├── catalog/                  # Product sync, RAG, KB
│   │   ├── haravan_client.py     # Haravan API (leaky-bucket, retry, idempotent)
│   │   ├── sync_service.py       # Full/incremental sync with hash dedup
│   │   ├── search_service.py     # Vector search: chọn đường, tính chi phí
│   │   ├── search_queries.py     # SQL truy hồi + lọc tồn kho + shortcut SKU
│   │   └── kb_service.py         # Knowledge base CRUD, chunk upload
│   ├── training/                 # Phase 06: Scenario runner, few-shot examples, corrections
│   │   ├── models.py             # DB tables: scenario, scenario_run, few_shot_example
│   │   ├── assertions.py         # 10 pure assertion functions (tool_called, order_created, etc.)
│   │   ├── scenario_runner.py    # Orchestrate scenario: simulate customer + real bot
│   │   ├── simulated_customer.py # Cheap model plays the customer role
│   │   ├── few_shot_service.py   # Embed corrections, select top-k at runtime, inject into prompt
│   │   ├── scenario_service.py   # CRUD scenarios, draft vs. published comparison
│   │   ├── correction_router.py  # POST /api/admin/messages/{id}/correction
│   │   └── scenario_router.py    # /api/admin/training admin endpoints
│   ├── payments/                 # Order creation, VietQR, SePay webhook
│   │   ├── vietqr_service.py     # Generate QR code request for Gemini
│   │   ├── sepay_webhook.py      # HMAC verify, idempotency, audit log
│   │   └── reconciliation.py     # Match payment ↔ order
│   ├── config/                   # Config engine: draft → publish → rollback → audit
│   │   ├── sections.py           # All config schemas (LLM, budget, channels, training)
│   │   ├── config_service.py     # CRUD, publish, rollback, version history
│   │   └── config_resolver.py    # Redis cache, atomic load
│   ├── admin_api/                # Admin-only endpoints (auth, config, channels, users)
│   │   ├── auth_router.py        # Login, logout, change password
│   │   ├── config_router.py      # Draft, publish, rollback UI
│   │   ├── channel_router.py     # Test connection, subscribe, secondary-receivers
│   │   ├── conversation_router.py # List, transcript, rating, resume
│   │   ├── reconciliation_router.py # Payment matching, retry push
│   │   ├── user_router.py        # User CRUD (no delete, only lock)
│   │   ├── dashboard_router.py   # Cost breakdown by day/channel/purpose
│   │   └── kb_router.py          # Knowledge base CRUD, upload, estimate tokens
│   ├── core/                     # Shared: auth, models, errors, rate limit
│   │   ├── models.py             # SQLAlchemy ORM: workspace, user, conversation, etc.
│   │   ├── auth.py               # Session cookie, Argon2id, role-based access
│   │   ├── errors.py             # Error handler, validation error serialization
│   │   ├── rate_limit.py         # Redis counter, threshold from config
│   │   └── pagination.py         # Unified list response, cursor/offset, sort whitelist
│   ├── worker/                   # Taskiq async tasks, cron jobs
│   │   ├── tasks/
│   │   │   ├── run_scenarios.py  # Batch run scenarios, sweep stale runs (H8)
│   │   │   ├── retry_handoff_notify.py # Retry CSKH notification (H8)
│   │   │   ├── retry_unanswered.py # Sweep orphan inbound_event (H10)
│   │   │   ├── expire_reservations.py # Reservation TTL (H1)
│   │   │   ├── expire_orders.py  # Order TTL, alert pending payment (H5)
│   │   │   └── purge_preview_conversations.py # Old sandbox conversations (H7)
│   │   ├── processor.py          # Task dispatcher for inbound messages
│   │   └── scheduler.py          # APScheduler + Taskiq integration
│   ├── db/                       # SQLAlchemy session, connection pool
│   ├── migrations/               # Alembic: versioned DB schema
│   └── main.py                   # FastAPI app, middleware, error handlers, mount static
├── admin/                        # React SPA (TypeScript + Vite + Tailwind)
│   ├── src/
│   │   ├── pages/               # Login, Config, Dashboard, Conversations, Orders, etc.
│   │   ├── components/          # Tables, forms, SSE client, diff view
│   │   └── lib/                 # API client, SSE parser, type definitions
│   ├── vite.config.ts
│   └── tailwind.config.ts
├── widget/                       # Web widget (4.2 KB gzip, IIFE, no framework)
│   ├── index.html               # HTML scaffold
│   ├── src/index.ts             # TypeScript source
│   └── dist/                    # Built IIFE bundle
├── docker/                       # Dev + prod Compose, Caddy
├── migrations/                   # Alembic versions (0001–0006)
├── tests/                        # Pytest suite (~560 passing tests)
├── scripts/                      # Utility scripts (config seed, RAG golden set)
├── docs/                         # Technical documentation
└── plans/                        # Implementation plans + reports per phase
```

## Module chính

### 1. Agent Orchestrator (`src/agent/`)

**Mục đích:** Một đường code duy nhất phục vụ mọi kênh (Messenger, Instagram, Web widget, preview, scenario).

**Flow:**
```
input: user_message, conversation, config_version
↓
guard (check handoff/template/budget)
↓
RAG (search product + KB)
↓
LLM chat model (with 6 tools)
↓
Tool execution (reserve stock, create order, get payment QR, etc.)
↓
SSE events: token | tool | done | error
↓
Output handling: send_api (Messenger/Instagram/Web), handoff logic, notify CSKH
```

**Kiểm soát token:** Mỗi lần gọi snapshot đơn giá, ghi `llm_usage`, fail-fast nếu thiếu giá.

**Prompt engineering:**
- Hard rules: bản thân hệ thống (no credit, tín dụng từ chối)
- Static context: catalog, KB, payment rules
- Few-shot examples: top-k embeddings injected at runtime (Phase 06)
- User message + history

### 2. Channel Adapter Layer (`src/channels/`)

**Trừu tượng hóa** sự khác biệt giữa các kênh thành một `BaseAdapter` contract.

**Adapter registry:**
- `messenger`: Messenger adapter → `pass_thread_control`
- `instagram`: Instagram adapter → Conversation Routing or notify_only
- `web`: Web widget session + HMAC token verify
- `telegram`: Notifier only (outbound, không inbound)

**Inbound flow (MỘT transaction):**
1. Verify HMAC signature (constant-time)
2. Parse webhook payload
3. Dedup `inbound_event` by `message_id`
4. Link/create `conversation` (reopen if closed)
5. Insert `message`
6. Commit
7. Enqueue worker task

**Outbound:**
- Kiểm cửa sổ 24h (messaging_window)
- Gọi Send API
- Handoff: call `pass_thread_control` hoặc notify CSKH

### 3. RAG System (`src/catalog/search_service.py`, `search_queries.py`, `kb_service.py`)

**Đường tắt exact-match SKU** trước vector search.

**Vector search:**
- Embedding model: `text-embedding-3-small`
- Distance: cosine
- Min similarity threshold: 0.32 (calibrated from golden set, không phải đoán)
- Index: HNSW on `product_embedding.embedding` và `kb_chunk.embedding`

**Dedup:** Hash of (text + model + dim) → skip if already embedded.

**Cost control:**
- Free tier: fall back to one-by-one when batch fails 429
- Paid tier: batch embedding

### 4. Config Engine (`src/config/`)

**Lifecycle:** draft → publish → rollback → audit log

**Atomic load:** Redis cache + version resolver. Đổi config không cần deploy.

**Schema:**
- `llm.*`: model choice, provider, temperature, etc.
- `budget.*`: sandbox daily token budget, scenario budget per run
- `channels.*`: Meta API version, allowed message tags, graph base
- `handoff.*`: Messenger takeover app ID, Instagram mechanism, notify targets
- `training.*`: scenario budget (Phase 06)
- `limits.*`: rate limits, password min length, widget TTL, preview retention days
- `pricing.*`: per-model token costs

### 5. Training Module (`src/training/` — Phase 06)

**Scenario runner:**
- Simulated customer (cheap model plays customer)
- Real bot (production orchestrator)
- Per-run token + VND ceiling
- Abort if budget exceeded

**Assertions (10 pure functions):**
- `tool_called`, `tool_not_called`
- `order_created`, `order_count_equals`, `order_total_equals`
- `reply_contains`, `reply_not_contains`
- `max_sentences`
- `handoff_triggered`
- `no_price_outside_catalog`

**Few-shot examples:**
- Admin corrects bot reply → embed and store in `few_shot_example`
- At runtime: select top-k by embedding similarity
- Inject into prompt (DYNAMIC half, below hard rules, above catalog block)
- Fence with `<<<DATA ... DATA>>>` markers (same as catalog/KB)

**Scenario management:**
- CRUD: create, list, update, publish, delete
- Draft vs. published comparison
- Pre-publish config check + mandatory acknowledgement

**Correction UI:**
- `POST /api/admin/messages/{id}/correction`
- Store as `message.corrected_content`
- Optionally mark for few-shot training

### 6. Payment & Orders (`src/payments/`, order tools)

**Flow:**
1. Customer reserves stock (`FOR UPDATE` + TTL)
2. Create order (snapshot prices)
3. Generate VietQR code
4. Customer pays (SePay webhook)
5. Match payment ↔ order (idempotent)
6. Push to Haravan

**Stock management:**
- Available = Haravan quantity - reserved committed
- Committed = only if order hasn't pushed to Haravan yet

**SePay webhook:**
- HMAC-SHA256 verify
- `sepay_transaction_id` unique = idempotency key
- Callback always logged (even if unmatched)

**Reconciliation:**
- `is_overdue`: pending payment after threshold hours
- Admin can retry push to Haravan (only `failed`/`pending`)

### 7. Admin Portal (`admin/` + `src/admin_api/`)

**SPA:** React 19 + TypeScript + Vite + TanStack Query + Tailwind (116 KB gzip)

**Pages:**
- Login / Auth
- Dashboard (cost breakdown)
- Config (draft, publish, rollback, version history)
- Preview (chat with draft config)
- Conversations (list, search, transcript, rating, resume)
- Orders (detail, push to Haravan)
- Reconciliation (unmatched/partial, manual record)
- Products (sync log, re-embed)
- Channels (test, subscribe)
- Users (CRUD, password change)
- Training (scenarios, runs, few-shot examples) — Phase 06

**Config form:** Dynamically generated from schema — add a field in `sections.py`, UI picks it up.

**Cost dashboard:** Group by date/channel/purpose via SQL (respect user's timezone).

### 8. Web Widget (`widget/`)

**Size:** 4.2 KB gzip

**Features:**
- Session token HMAC + TTL verify
- Render QR code on handoff
- Collect phone number on handoff
- No `innerHTML` anywhere (safety)
- CORS by config (origin whitelist)

**Token:** Gắn cứng `conversation_id`, TTL from `limits.widget_session_ttl_minutes`.

### 9. Cron Jobs

| Job | File | Trigger | Purpose |
|-----|------|---------|---------|
| H1  | `expire_reservations` | Every 1 min | Reservation TTL cleanup |
| H5  | `expire_orders` | Every 5 min | Order TTL, alert pending payment |
| H7  | `purge_preview_conversations` | Daily | Remove old sandbox conversations |
| H8  | `retry_handoff_notify` | Every 5 min | Retry CSKH notification (24h timeout) |
| H8  | `run_scenarios` | Manual trigger | Batch run scenarios, sweep stale runs |
| H10 | `retry_unanswered` | Daily | Orphan inbound_event sweep (transaction failed mid-way) |

### 10. Database Schema

**Main tables:**

| Table | Purpose |
|-------|---------|
| `workspace` | Tenant (one shop per workspace) |
| `app_user` | Admin users |
| `user_session` | Admin login sessions |
| `agent_config_version` | Config versioning (draft, published, historical) |
| `channel` | Messenger, Instagram, Web widget connections |
| `conversation` | Thread-like entity per customer per channel |
| `message` | Chat messages (customer + bot + rating + corrected_content) |
| `inbound_event` | Webhook event (dedup key, orphan indicator) |
| `product` | Product catalog (from Haravan) |
| `product_variant` | SKU variants with stock |
| `product_embedding` | Vector embeddings for RAG |
| `kb_document` | Knowledge base documents |
| `kb_chunk` | KB chunks with embeddings |
| `order` | Customer orders (status, items, total) |
| `order_item` | Order line items with prices |
| `stock_reservation` | Hold stock (TTL) |
| `payment_transaction` | Payment callback from SePay |
| `handoff_event` | Handoff to CSKH (notify status) |
| `llm_usage` | Token usage log (cost accounting) |
| `sync_log` | Catalog sync history |
| `scenario` | Training scenario definition |
| `scenario_run` | Execution history of a scenario |
| `few_shot_example` | Corrected bot replies used as few-shot prompts |

---

## Quy ước & tiêu chí

### Kiến trúc

- **Một orchestrator:** Tất cả kênh dùng chung code path (C3)
- **Channel abstraction:** Adapter registry, base contract
- **Transaction safety:** Dedup inbound, link conversation atomically
- **Token accounting:** Snapshot prices, fail-fast on missing pricing
- **Config caching:** Redis resolver, atomic version load
- **No hardcoded business values:** Config-driven thresholds, budgets, templates

### Bảo mật

- **Webhook verify:** HMAC-SHA256, constant-time compare
- **Bad signature:** 403, không log payload (chặn log injection)
- **Credential encryption:** MultiFernet with rotatable key ring
- **Session:** HttpOnly cookie, Argon2id password hash
- **Sender ID:** Không dùng suy quyền — kênh xác định bằng `recipient_id`
- **Payment details:** Không đi vào thông báo (CSKH mở admin để đọc)
- **Tách quyền publish:** Config critical sections (payment, LLM model) chỉ `admin`
- **Rate limit:** Fail-closed, per-IP per-route, từ config

### Hiệu năng & chi phí

- **TTFT target:** < 2 giây (hiện tại ~10.3 giây từ độ trễ Google + prompt size)
- **Widget size:** 4.2 KB gzip
- **Admin SPA:** 116 KB gzip
- **Embedding dedup:** Zero token if text không đổi
- **Batch embedding:** Ưu tiên batch khi có, fall back to one-by-one on 429
- **Prompt caching:** Cache tĩnh rules trước động context
- **SSE encoding:** Đúng line ending (LF, không CRLF)

### Testing

- **560+ passing tests:** Unit + integration
- **No mocks for LLM:** Use `FunctionModel` from Pydantic AI (deterministic)
- **No network calls in CI:** All external dependencies mocked
- **Golden set for RAG:** 34 queries, measure hit-rate by category

### Deployment

- **Docker Compose:** Dev overlay (no Caddy), prod overlay (Caddy + SSL)
- **Zero-downtime config:** Publish new version, resolver picks up immediately
- **Migration:** Alembic versioning, can `--create-only` to review SQL first
- **Secrets:** `.env.example` committed, `.env` local only (not in git)

---

## Known Limitations

1. **E2E dev mode** — cần Meta app thật + HTTPS công khai (tunnel/VPS)
2. **Scope Conversation Routing (Instagram)** — chưa xác nhận từ tài liệu Meta
3. **Nhắc đơn ngoài cửa sổ 24h** — ghi nợ, cần Utility Template / Marketing Messages API
4. **Zalo OA / TikTok** — chỗ cắm adapter sẵn, chưa triển khai
5. **Payment details on handoff** — SePay HMAC chưa đối chứng với webhook thật
6. **TTFT < 2s** — phụ thuộc vào latency Google và model latency (hiện ~10.3s median)

---

## Reference Files

- **System architecture:** `docs/system-architecture.md`
- **Development roadmap:** `docs/development-roadmap.md`
- **Changelog:** `docs/project-changelog.md`
- **Code standards:** `docs/code-standards.md`
- **Phase plans:** `plans/*/phase-*.md`
