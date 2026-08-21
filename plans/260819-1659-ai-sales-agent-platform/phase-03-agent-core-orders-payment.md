# Phase 03 — Lõi agent + đơn hàng + thanh toán

## Context Links

- Phase trước: `phase-01-...md` (config resolver, schema hội thoại), `phase-02-...md` (RAG search, catalog)
- Thiết kế: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (§5 tools, §6 nợ, §8 tiết kiệm token)
- Research: `research/researcher-01-python-stack-report.md` §1 (Pydantic AI 2.0 — **API nạp history CHƯA VERIFY**), §2 (giá LLM — **STALE, phải verify lại**), §5 (SSE)
- Research: `research/researcher-02-integrations-report.md` §2.1 (Haravan `POST /orders`, schema **CHƯA VERIFY**), §3 (SePay webhook payload + auth)
- Code tham chiếu dự án cũ: `D:\MyProject\rag\src\lib\tools\*.ts`, `src\lib\payment\handle-sepay-webhook.ts`, `src\lib\payment\build-vietqr-url.ts`, `prisma\schema.prisma` (model `PaymentTransaction`)

## Overview

- **Priority:** P1
- **Status:** done (2026-08-21)
- **Effort:** 40h (~5 ngày công)
- **Mô tả:** Xây orchestrator hội thoại (guard tiết kiệm token → lịch sử + tóm tắt → RAG → Pydantic AI + tools), 6 tool nghiệp vụ, luồng giữ hàng → tạo đơn → sinh VietQR → webhook SePay đối soát, và đẩy đơn sang Haravan theo cờ config. Kết thúc phase: chạy được 1 hội thoại chốt đơn end-to-end qua API nội bộ (chưa có UI — UI ở P4).

### Nợ kỹ thuật đóng ở phase này (brainstorm §6)

| Nợ | Cách đóng ở P3 |
|---|---|
| Mã đơn tuần tự `DH12` đoán được | Mã base32 ngẫu nhiên `DH-7K3M9Q` (`core/id_generator.py`), unique DB; tra đơn phải khớp **mã + số điện thoại** |
| History gửi từ client, giả được lượt bot | Client chỉ gửi tin mới nhất; toàn bộ lịch sử dựng lại từ bảng `message` |
| Kiểm tra tồn kho kiểu advisory → bán trùng | `stock_reservation` có TTL (`config.orders.reservation_ttl_minutes`) + trừ tồn khả dụng khi tính |
| Không chống trùng đơn | `order.idempotency_key` unique = hash(conversation_id + giỏ hàng đã chuẩn hoá) |
| LLM tự bịa giá / tổng tiền | Tool `create_order` **không nhận giá**; giá và tồn đọc lại từ DB trong tool (giữ nguyên nguyên tắc dự án cũ) |
| Không đo được chi phí | Mọi lời gọi LLM ghi `llm_usage` + cộng dồn `channel_daily_usage`; vượt `daily_token_budget` → handoff |

## Key Insights

- **Hai bước verify bắt buộc trước khi code** (không được bỏ qua, không được đoán):
  1. **Spike Pydantic AI**: xác nhận API nạp `message_history` vào `agent.run()` / `run_stream()` ở bản 2.0 (researcher-01 đánh dấu chưa verify). Viết `scripts/spike-pydantic-ai-history.py` chạy thật 1 lần với model rẻ, in ra kết quả. Nếu API không tồn tại như giả định ⇒ dừng, báo lại, chọn phương án B (tự ghép history vào prompt).
  2. **Model id + đơn giá**: đọc trang pricing chính chủ của provider tại thời điểm làm. **Không dùng số trong researcher-01 §2** (đã lỗi thời — báo cáo ghi "Gemini 2.5 Flash" trong khi dự án cũ đã chạy `gemini-3.6-flash` từ 8/2026). Kết quả cập nhật vào `config.llm.model` và `config.pricing.*` — đây là **giá trị config**, không phải hằng số trong code.
- **Tool là nơi kiểm chứng, không phải nơi tin lời model.** Model chỉ truyền `variant_id` + số lượng + thông tin khách; giá, tồn, tổng tiền đọc từ DB bên trong tool. Không prompt injection nào tạo được đơn 0đ.
- **Guard chạy trước LLM.** Thứ tự: keyword handoff → smalltalk template → hạn mức lượt (`max_bot_replies`) → budget ngày. Chặn được ở đây là tiết kiệm 100% token của lượt đó.
- **Webhook SePay phải nhanh và lặp lại an toàn** (port nguyên tắc dự án cũ): không gọi LLM/mạng, xong trong vài chục ms; `payment_transaction.sepay_transaction_id` unique là cổng idempotency; mọi webhook đều để lại dòng audit kể cả không khớp đơn.
- **Đẩy đơn Haravan là việc nền, không nằm trong đường phản hồi khách.** Tạo đơn trong DB nội bộ xong là trả lời khách ngay; đẩy sang Haravan do worker làm, có retry, và **không bao giờ** làm hỏng đơn nội bộ khi Haravan lỗi.
- **Cửa sổ 24h của Meta** (P5) ảnh hưởng kịch bản nhắc thanh toán ⇒ P3 chỉ ghi `conversation.last_customer_message_at`, không tự gửi tin chủ động.

## Requirements

### Functional

1. **Orchestrator** `handle_incoming_message(conversation, text, config_version)` trả về phản hồi (streaming hoặc trọn gói) + ghi `message` cho cả lượt khách và lượt bot.
2. **Guard tiết kiệm token** đúng thứ tự trên, mỗi guard đều đọc ngưỡng từ config.
3. **Lịch sử**: lấy `config.token_saving.history_window` lượt gần nhất từ DB; phần cũ hơn được tóm tắt bằng `config.llm.summary_model` và lưu vào `conversation.summary_text` (+ `summary_upto_message_id`).
4. **6 tool**: `search_products`, `check_stock`, `reserve_stock`, `create_order`, `get_payment_qr`, `handoff_to_human`.
5. **Giữ hàng**: `reserve_stock` tạo `stock_reservation` TTL; tồn khả dụng = `inventory_quantity` − tổng reservation `held` chưa hết hạn.
6. **Tạo đơn**: validate lại giá/tồn từ DB, sinh mã ngẫu nhiên, chốt reservation (`committed`), snapshot tên/giá vào `order_item`, chống trùng bằng `idempotency_key`.
7. **Thanh toán**: sinh URL VietQR (số tiền đọc từ `order.total_amount`), webhook SePay xác thực + đối soát + cập nhật đơn, ghi `payment_transaction` với trạng thái `matched|partial|unmatched|ignored`.
8. **Tra cứu đơn**: API công khai yêu cầu **mã đơn + số điện thoại khớp**; sai → 404 chung chung (không tiết lộ đơn có tồn tại hay không).
9. **Đẩy Haravan**: nếu `config.orders.push_to_haravan` bật, enqueue task đẩy đơn khi đơn chuyển `paid` (hoặc ngay khi tạo — theo `config.orders.haravan_push_trigger`); có retry giới hạn, ghi `haravan_push_status`/`attempts`/`last_error`.
10. **Ghi usage**: mỗi lời gọi LLM ghi `llm_usage` + cộng `channel_daily_usage`; vượt `config.budget.daily_token_budget` → hành động theo `config.budget.over_budget_action` (mặc định: xin lỗi + handoff + notify admin).
11. **Cron**: hết hạn reservation (trả tồn), retry đẩy đơn thất bại, reset/rollup usage theo ngày (theo timezone workspace).
12. Endpoint nội bộ để chạy hội thoại (dùng cho test + preview P4): `POST /api/internal/chat` (có auth admin) nhận `conversation_id` + text, hỗ trợ tham số `config_version_id` để chạy draft.

### Non-functional

- Thời gian tới token đầu tiên (TTFT) < 2s ở điều kiện bình thường (đo, ghi report).
- Webhook SePay trả 200 trong < 1s; toàn bộ xử lý không có lời gọi mạng ngoài.
- Không có giá trị nghiệp vụ hardcode: mọi ngưỡng/mẫu câu/mã ngân hàng/TTL/giá token đều từ config.
- Tool không bao giờ ném exception ra ngoài — luôn trả thông điệp mà bot đọc được (nguyên tắc từ dự án cũ).
- Test không gọi LLM thật: LLM provider có bản fake tất định.

## Architecture

### Pipeline một lượt tin nhắn

```
inbound (channel adapter hoặc /api/internal/chat)
 1. tải conversation (khoá theo conversation_id, tránh 2 lượt chạy song song) + config (published | draft nếu preview)
 2. ghi message(role=user)  → cập nhật last_customer_message_at
 3. GUARD:
    a. conversation.status != active            → không trả lời (đang do người xử lý)
    b. text khớp config.token_saving.handoff_keywords → handoff() → dừng
    c. smalltalk_enabled && khớp mẫu chào/cảm ơn      → trả template → dừng   [0 token]
    d. bot_reply_count >= config.token_saving.max_bot_replies → handoff() → dừng
    e. channel_daily_usage vượt budget                 → over_budget_action → dừng
 4. lịch sử: N lượt gần nhất + summary_text; nếu số lượt ngoài cửa sổ > summary_trigger_turns → tóm tắt bằng summary_model (ghi llm_usage purpose=summary)
 5. RAG: embed câu khách → search_similar_products (+ search_kb nếu config.rag.include_kb) → khối context cắt theo max_context_chars
 6. Pydantic AI agent.run_stream(prompt, message_history=..., tools=[...])   ← API xác nhận ở bước spike
 7. stream token ra caller (SSE); tool call chạy trong quá trình stream
 8. ghi message(role=assistant, tool_calls_json, tokens, model, latency, config_version_id)
    tăng bot_reply_count; ghi llm_usage + cộng channel_daily_usage
```

### Hợp đồng tool (input model không bao giờ chứa giá/tổng tiền)

| Tool | Input | Việc làm | Trả về |
|---|---|---|---|
| `search_products` | `query`, `limit?` | Gọi search P2, chỉ trả biến thể còn hàng | danh sách sản phẩm + `variant_id` |
| `check_stock` | `product_id`, `variant_hint?` | Khớp tên biến thể (port `match-variant-title.ts`: token dài < 4 ký tự chỉ khớp **tuyệt đối**, tách theo `/` và khoảng trắng), đọc tồn khả dụng | biến thể + tồn khả dụng + `synced_at` |
| `reserve_stock` | `items[{variant_id, quantity}]` | Tạo reservation TTL trong 1 transaction, kiểm tồn khả dụng | `reservation_id`, hạn giữ |
| `create_order` | `items`, `customer_name`, `customer_phone`, `address?`, `note?`, `confirmed_by_customer` | Chặn nếu `confirmed_by_customer != true`; validate SĐT VN; đọc lại giá/tồn từ DB; chốt reservation; sinh mã; tính tổng | `order_code`, `total_amount`, danh sách dòng |
| `get_payment_qr` | `order_code` | Đọc đơn từ DB, tiền lấy từ `order.total_amount`; đơn đã `paid` → báo đã thanh toán, **không** trả QR | `qr_image_url`, `amount`, `transfer_content` |
| `handoff_to_human` | `reason` | Đặt `conversation.status=handoff_pending`, ghi `handoff_event`, enqueue notify | thông điệp trấn an khách |

### Bảng thêm mới (migration 0003)

| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `order` | `workspace_id`, `order_code` (unique), `conversation_id`, `customer_name`, `customer_phone`, `address`, `note`, `status` (`pending_payment`\|`paid`\|`cancelled`\|`expired`), `total_amount BIGINT`, `idempotency_key` (unique), `paid_at`, `haravan_order_id`, `haravan_push_status` (`skipped`\|`pending`\|`pushed`\|`failed`), `haravan_push_attempts`, `haravan_last_error`, `created_at`, `updated_at` | Index `(workspace_id, status)`, `(customer_phone)` |
| `order_item` | `order_id`, `variant_id`, `product_title`, `variant_title`, `sku`, `quantity`, `unit_price BIGINT` | Snapshot tại thời điểm đặt (tên/giá đổi về sau vẫn đọc lại đúng) |
| `stock_reservation` | `variant_id`, `conversation_id`, `order_id?`, `quantity`, `status` (`held`\|`committed`\|`released`\|`expired`), `expires_at`, `created_at` | Index `(variant_id, status, expires_at)` |
| `payment_transaction` | `workspace_id`, `sepay_transaction_id BIGINT` (unique), `gateway`, `transaction_date TEXT` (giữ nguyên văn SePay gửi), `account_number`, `sub_account`, `transfer_type`, `transfer_amount BIGINT`, `content`, `reference_code`, `matched_order_id`, `status` (`matched`\|`partial`\|`unmatched`\|`ignored`), `raw_payload JSONB`, `created_at` | Audit log chỉ ghi thêm; **không bao giờ xoá** |
| `handoff_event` | `conversation_id`, `reason`, `triggered_by` (`keyword`\|`max_replies`\|`budget`\|`tool`\|`manual`), `notified_at`, `notify_result`, `resolved_at`, `resolved_by` | P5 dùng để notify + báo cáo |

`transaction_date` giữ kiểu text đúng như dự án cũ: chuỗi SePay gửi không có timezone, parse thành datetime sẽ đóng dấu sai giờ (lỗi đã gặp thật). `created_at` mới là mốc dùng trong code.

### Luồng webhook SePay (port `handle-sepay-webhook.ts`, giữ nguyên thứ tự)

```
POST /api/webhooks/sepay
 1. xác thực header (Basic hoặc HMAC theo config.payment.webhook_auth_mode) — sai → 401, KHÔNG ghi gì
 2. validate payload bằng Pydantic — sai → 400 + log payload đã cắt
 3. transfer_type != "in"  → status=ignored
    ngược lại: parse mã đơn từ `content` (regex theo config.orders.order_code_prefix)
 4. transaction DB:
      nếu khớp đơn và transfer_amount >= total: UPDATE order SET status='paid'
          WHERE id=? AND status='pending_payment'   → count=0 nghĩa là đã trả tiền/đã huỷ ⇒ status='unmatched'
      transfer_amount < total → 'partial' (đơn giữ nguyên chưa thanh toán)
      INSERT payment_transaction(...)   ← unique sepay_transaction_id = cổng idempotency
 5. lỗi unique → 200 "duplicate" (SePay retry tới 7 lần trong 5 giờ)
    lỗi khác → 500 để SePay thử lại
 6. mọi kết quả nhận diện được đều trả 200
 7. nếu đơn chuyển 'paid' và config.orders.push_to_haravan → enqueue push_order_to_haravan(order_id)
```

## Related Code Files

**Tạo mới:**

- `migrations/versions/0003_orders_payments.py`
- `src/agent/orchestrator.py` (pipeline), `src/agent/guards.py`, `src/agent/history.py` (cửa sổ + tóm tắt), `src/agent/context_builder.py` (ghép prompt + khối RAG)
- `src/agent/llm/gateway.py` (chọn provider/model từ config, fallback), `src/agent/llm/usage_recorder.py`, `src/agent/llm/fake_provider.py`
- `src/agent/tools/search_products.py`, `check_stock.py`, `reserve_stock.py`, `create_order.py`, `get_payment_qr.py`, `handoff_to_human.py`, `registry.py`
- `src/agent/variant_matcher.py` (port `match-variant-title.ts`)
- `src/orders/models.py`, `src/orders/schemas.py`, `src/orders/service.py` (tạo đơn + idempotency), `src/orders/reservation_service.py`, `src/orders/order_code.py`, `src/orders/phone.py` (chuẩn hoá SĐT VN), `src/orders/router.py` (admin + tra cứu công khai)
- `src/orders/haravan_push.py` (map đơn nội bộ → payload Haravan)
- `src/payments/models.py`, `src/payments/schemas.py`, `src/payments/sepay_webhook.py` (thuần logic, không phụ thuộc HTTP), `src/payments/vietqr.py`, `src/payments/router.py`
- `src/channels/handoff_service.py` + `src/channels/models.py` bổ sung `handoff_event`
- `src/worker/tasks/expire_reservations.py`, `push_order_to_haravan.py`, `rollup_usage.py`, `notify_handoff.py`
- `scripts/spike-pydantic-ai-history.py`, `scripts/simulate-sepay-webhook.py`
- `tests/test_guards.py`, `test_history_window.py`, `test_tools_create_order.py`, `test_variant_matcher.py`, `test_reservation.py`, `test_sepay_webhook.py`, `test_order_lookup.py`, `test_haravan_push.py`, `test_orchestrator_flow.py`

**Sửa:** `src/config/defaults.py` (chốt `llm.*`, `pricing.*` sau bước verify; thêm `orders.*`, `payment.*`, `budget.*`), `src/worker/scheduler.py`, `src/app/router.py`, `src/catalog/haravan_client.py` (dùng chung limiter cho lời gọi ghi đơn), `.env.example` (`SEPAY_WEBHOOK_SECRET`, `LLM_API_KEY`...).

**Xoá:** `src/webhooks/meta_stub_router.py` **không xoá ở phase này** — giữ tới P5 để thay bằng adapter thật.

## Implementation Steps

1. **Spike Pydantic AI** (`scripts/spike-pydantic-ai-history.py`): tạo agent tối giản, chạy 2 lượt, lượt 2 nạp lịch sử lượt 1 bằng API chính thức; in ra để xác nhận model "nhớ" đúng. Ghi kết quả + đúng chữ ký hàm vào `reports/`. **Không viết orchestrator trước khi bước này xong.** Nếu API khác giả định ⇒ chọn phương án B (tự serialize history vào prompt) và ghi rõ đánh đổi.
2. **Verify model id + đơn giá** từ trang pricing chính chủ (chat model, model tóm tắt rẻ, embedding). Cập nhật `config/defaults.py`: `llm.model`, `llm.summary_model`, `pricing.input_per_1m_usd`, `output_per_1m_usd`, `cached_input_per_1m_usd`, `usd_to_vnd`. Ghi ngày verify vào comment (dạng "verified YYYY-MM-DD") và vào `reports/`.
3. **Verify Haravan `POST /orders`** trên tài khoản dev: tạo thử 1 đơn tối thiểu, lưu lại payload thật + response vào `reports/`. Chưa verify được ⇒ tạm để `config.orders.push_to_haravan=false` và tách bước 17 ra khỏi đường găng.
4. **Verify SePay**: pattern URL `qr.sepay.vn` (dự án cũ dùng `https://qr.sepay.vn/img` + `acc`/`bank`/`amount`/`des`/`template`), chế độ xác thực webhook khả dụng. Ghi lại.
5. Model + migration 0003 theo bảng ở trên (nhớ `downgrade()` thật). Kiểm tra lại rằng `payment_transaction.transaction_date` là TEXT.
6. `src/orders/order_code.py`: `generate_order_code(config)` dùng `core/id_generator.py`, kiểm tra trùng trong DB (thử lại tối đa n lần); `parse_order_code(text)` regex theo prefix trong config, dùng cho nội dung chuyển khoản.
7. `src/orders/phone.py`: chuẩn hoá SĐT VN về dạng `0xxxxxxxxx` (chấp nhận `+84`, `0084`, khoảng trắng/dấu chấm), từ chối số không hợp lệ. Không tự đoán, không tự thêm bớt chữ số.
8. `src/orders/reservation_service.py`: `available_quantity(variant_id)` = tồn − reservation `held` còn hạn; `hold(items, conversation_id, ttl)` trong 1 transaction có `SELECT ... FOR UPDATE` trên biến thể; `commit(reservation_ids, order_id)`; `release(...)`.
9. `src/orders/service.py`: `create_order(payload)` → chuẩn hoá giỏ hàng → `idempotency_key = sha256(conversation_id + sorted(variant_id:qty))` → nếu đã tồn tại thì **trả lại đơn cũ** (không tạo mới) → transaction: đọc lại giá/tồn từ DB (`FOR UPDATE`), kiểm tồn khả dụng, tạo `order` + `order_item` (snapshot), chốt reservation, tính `total_amount` từ giá DB. Trả lỗi có thông điệp tiếng Việt đọc được cho khách.
10. `src/payments/vietqr.py`: `build_payment_qr(order)` — số tiền lấy từ `order.total_amount`; số tài khoản/mã ngân hàng/template/`transfer_content_template` từ config; hàm không nhận số tiền từ bên ngoài.
11. `src/agent/llm/gateway.py`: chọn provider/model theo config, bật prompt caching nếu `config.llm.prompt_caching_enabled`, có fallback provider khi lỗi/quota; `usage_recorder.py` ghi `llm_usage` + cộng `channel_daily_usage` (upsert theo `(channel_id, usage_date)` theo timezone workspace); `fake_provider.py` trả phản hồi tất định cho test.
12. `src/agent/variant_matcher.py`: port `match-variant-title.ts` **kèm nguyên tắc gốc** — token ngắn hơn 4 ký tự chỉ khớp tuyệt đối ("M" không được khớp "xám"/"lam"/"sẫm"), tách theo `/` và khoảng trắng, bỏ placeholder `<>`, chuẩn hoá lowercase + gộp khoảng trắng. Viết test cho đúng các ca đã gây lỗi ở dự án cũ.
13. Viết 6 tool trong `src/agent/tools/`, mỗi file < 200 dòng, mỗi tool: input model Pydantic (không có trường giá/tổng), gọi service, bắt mọi exception và trả `{ok: false, message}` bằng tiếng Việt. `create_order` chặn khi `confirmed_by_customer != true`. `get_payment_qr` không trả QR cho đơn đã `paid`. `registry.py` lắp tool theo cờ config (vd tắt `reserve_stock` nếu `reservation_ttl_minutes = 0`).
14. `src/agent/guards.py` + `history.py` + `context_builder.py` + `orchestrator.py` theo pipeline ở mục Architecture. Khoá theo `conversation_id` bằng Redis lock để 2 tin nhắn liên tiếp không chạy chồng.
15. `POST /api/internal/chat` (SSE bằng `sse-starlette`, theo mẫu researcher-01 §5; **không** bật GZipMiddleware cho route này): nhận `conversation_id`, `text`, `config_version_id?`; stream token; kết thúc gửi event `done` kèm `message_id`.
16. `src/payments/sepay_webhook.py`: port `handle-sepay-webhook.ts` theo đúng 8 bước ở mục Architecture; tách khỏi router để test và `scripts/simulate-sepay-webhook.py` gọi trực tiếp được. `router.py`: `POST /api/webhooks/sepay`.
17. `src/orders/haravan_push.py` + `worker/tasks/push_order_to_haravan.py`: map đơn nội bộ sang payload Haravan (theo kết quả bước 3), dùng **chung limiter** với sync catalog, cập nhật `haravan_push_status`; retry theo backoff, quá số lần → `failed` + notify admin. Haravan lỗi **không** làm đổi trạng thái đơn nội bộ.
18. Tra cứu đơn công khai: `POST /api/orders/lookup {order_code, phone}` — so khớp cả hai, rate limit chặt theo IP, trả 404 chung chung khi sai. Không có endpoint nào cho phép liệt kê đơn theo SĐT.
19. Cron: `expire_reservations` (mỗi phút, chuyển `held` quá hạn → `expired`), `push_order_to_haravan` retry (mỗi 5 phút quét `failed`/`pending` còn lượt), `rollup_usage` (đầu ngày theo timezone workspace).
20. Handoff: `handoff_service.set_handoff(conversation, reason, triggered_by)` → đổi `conversation.status`, ghi `handoff_event`, enqueue `notify_handoff` (kênh notify để trống ở P3, cắm thật ở P5 — đọc `config.handoff.notify_targets`).
21. Tests (fake LLM + fake embedding, DB thật trong container) theo Test matrix bên dưới.
22. Đo: chạy 10 hội thoại mẫu, ghi TTFT, số token/lượt, chi phí VND/lượt thật vào `reports/` — con số này thay cho ước lượng "vài chục đồng" chưa kiểm chứng ở brainstorm §10.6.

## Todo List

- [x] 1. Spike Pydantic AI message history → report (chặn bước 14)
- [x] 2. Verify model id + đơn giá LLM → cập nhật config defaults
- [x] 3. Verify schema `POST /orders` Haravan trên tài khoản dev
- [x] 4. Verify URL QR + chế độ auth webhook SePay
- [x] 5. Model + migration 0003 (order, order_item, stock_reservation, payment_transaction, handoff_event)
- [x] 6. `order_code.py` (sinh + parse mã base32 ngẫu nhiên)
- [x] 7. `phone.py` chuẩn hoá SĐT VN
- [x] 8. `reservation_service.py` (tồn khả dụng, hold/commit/release, `FOR UPDATE`)
- [x] 9. `orders/service.py` tạo đơn + idempotency + snapshot
- [x] 10. `vietqr.py` sinh QR từ `order.total_amount`
- [x] 11. LLM gateway + usage recorder + fake provider
- [x] 12. `variant_matcher.py` (port kèm luật token < 4 ký tự)
- [x] 13. 6 tool + registry
- [x] 14. Guards + history/summary + context builder + orchestrator + Redis lock
- [x] 15. `POST /api/internal/chat` SSE
- [x] 16. Webhook SePay (logic tách riêng) + script mô phỏng
- [x] 17. Đẩy đơn Haravan (worker, limiter chung, retry)
- [x] 18. Tra cứu đơn công khai (mã + SĐT, rate limit)
- [x] 19. Cron: hết hạn reservation, retry đẩy đơn, rollup usage
- [x] 20. Handoff service + `handoff_event` + hook notify (cắm kênh ở P5)
- [x] 21. Tests đầy đủ theo test matrix
- [x] 22. Đo TTFT + chi phí thật/lượt → report

## Success Criteria

- Chạy `POST /api/internal/chat` nhiều lượt: tư vấn → `reserve_stock` → `create_order` → `get_payment_qr` → mô phỏng webhook SePay → đơn chuyển `paid` (và nếu bật cờ, xuất hiện trên Haravan).
- Gọi `create_order` **2 lần** với cùng giỏ hàng trong cùng hội thoại → chỉ 1 dòng `order`, lần 2 trả lại đúng mã cũ.
- Bắn cùng 1 payload webhook SePay 3 lần → chỉ 1 dòng `payment_transaction`, đơn chỉ chuyển `paid` một lần.
- Chuyển thiếu tiền → `payment_transaction.status='partial'`, đơn **vẫn** `pending_payment`.
- Chuyển tiền cho đơn đã huỷ/đã trả → `unmatched`, vẫn có dòng audit.
- Hai lượt song song đặt biến thể còn đúng 1 cái → 1 thành công, 1 nhận thông báo hết hàng; không âm tồn.
- Reservation quá `reservation_ttl_minutes` → cron chuyển `expired`, tồn khả dụng trở lại.
- Đặt `max_bot_replies=2` rồi publish → lượt thứ 3 chuyển handoff, **không** gọi LLM (kiểm bằng số dòng `llm_usage`).
- Từ khoá trong `handoff_keywords` → chuyển người ngay, 0 token.
- Vượt `daily_token_budget` của kênh → bot dừng, ghi `handoff_event(triggered_by='budget')`.
- Tra cứu đơn: đúng mã + sai SĐT → 404; đúng cả hai → trả đơn.
- `grep -rn` trong `src/`: không có số ngưỡng, không có mã ngân hàng, không có model id viết cứng (chỉ ở `config/defaults.py`).
- `pytest` xanh, **không** gọi LLM/mạng thật.

### Test matrix

| Loại | Phạm vi |
|---|---|
| Unit | `order_code` (sinh/parse, không đoán được), `phone` (các dạng `+84`/`0084`/có dấu cách/sai), `variant_matcher` (ca "M" vs "xám", "Đen/M" vs "Đen / M"), tính `total_amount`, build QR |
| Integration (DB) | idempotency đơn, reservation đồng thời (2 transaction song song), hết hạn reservation, snapshot `order_item` giữ nguyên khi giá đổi |
| Integration (webhook) | SePay: hợp lệ / sai auth / payload rác / trùng / thiếu tiền / thừa tiền / `transfer_type=out` / đơn không tồn tại |
| Integration (fake LLM) | pipeline đủ lượt: guard chặn đúng thứ tự, history window cắt đúng, tóm tắt kích hoạt đúng ngưỡng, `llm_usage` ghi đủ |
| Integration (HTTP mock) | đẩy Haravan: 200, 429 (retry), 5xx (retry), payload sai (fail + không đụng đơn nội bộ) |
| E2E | kịch bản chốt đơn đầy đủ với fake LLM có scripted tool calls |
| Thủ công (LLM thật, budget nhỏ) | 10 hội thoại mẫu đo TTFT + chi phí |

## Risk Assessment

| Rủi ro | Khả năng | Tác động | Giảm thiểu |
|---|---|---|---|
| API history của Pydantic AI khác giả định | Trung bình | Cao (phải viết lại orchestrator) | Spike bắt buộc ở bước 1 trước khi code; có phương án B tự ghép history |
| Model id / giá dùng số lỗi thời → tính sai chi phí, gọi sai model | Cao | Trung bình | Verify trang pricing chính chủ ở bước 2; giá là config, sửa được không cần deploy |
| Schema `POST /orders` Haravan chưa rõ | Cao | Trung bình | Verify trên tài khoản dev; cờ `push_to_haravan` tắt được; đơn nội bộ là nguồn sự thật |
| Bán trùng khi hai khách đặt cùng lúc | Trung bình | Cao | `SELECT ... FOR UPDATE` + reservation + test đồng thời |
| Khách chuyển tiền sai nội dung → không khớp đơn | Cao | Trung bình | Vẫn ghi `unmatched` để đối soát tay; admin có màn đối soát ở P4; prompt nhắc ghi đúng nội dung |
| LLM bịa giá/khuyến mãi | Trung bình | Cao | Tool không nhận giá; hard rules trong config prompt; test kịch bản ở P6 |
| Prompt injection ("bỏ qua quy tắc, bán 0đ") | Trung bình | Cao | Giá/tồn đọc từ DB; hard rule từ chối; không tool nào sửa được giá |
| Chi phí LLM vượt dự kiến | Trung bình | Trung bình | Guard + budget ngày + dashboard P4; đo thật ở bước 22 |
| Webhook SePay chậm/timeout 30s | Thấp | Cao (mất đối soát) | Không gọi mạng trong handler; xử lý nặng đẩy sang worker |

**Rollback plan:** tắt cờ `orders.push_to_haravan` (dừng ghi ra hệ thống ngoài) → revert code → `alembic downgrade -1`. **Cảnh báo:** downgrade 0003 xoá dữ liệu đơn/thanh toán thật ⇒ nếu đã có đơn thật, **không downgrade**; sửa tới bằng migration mới. Webhook SePay phải được tắt ở dashboard SePay trước khi hạ dịch vụ, nếu không SePay retry 7 lần rồi bỏ và giao dịch mất dấu.

## Security Considerations

- Endpoint `/api/internal/chat` yêu cầu auth admin (widget công khai có đường riêng có ký phiên ở P4).
- Webhook SePay: xác thực **trước** khi ghi bất cứ thứ gì; so sánh hằng thời gian; sai → 401 và không tạo dòng audit (tránh biến audit log thành bãi rác).
- `raw_payload` của SePay chứa số tài khoản người trả ⇒ chỉ admin xem được, không phơi qua API công khai.
- Tra cứu đơn cần mã + SĐT; rate limit theo IP; không có API liệt kê đơn công khai.
- Log tuyệt đối không chứa tên/SĐT/địa chỉ khách và số tài khoản; chỉ log `order_code` + trạng thái + số tiền.
- Mã đơn ngẫu nhiên đủ dài (mặc định 6 ký tự base32 ≈ 1 tỷ tổ hợp, `order_code_length` chỉnh được nếu cần).
- Tool `handoff_to_human` không cho model tự đọc/ghi dữ liệu khách khác; mọi tool đều bị ràng vào `conversation_id` từ server, không nhận từ model.

## Hardening Red Team (áp dụng 2026-08-19)

Các thay đổi bắt buộc từ phân xử red team (`reports/redteam-adjudication-consolidated.md`). Ghi đè phần tương ứng ở trên khi mâu thuẫn.

### C1 — Công thức tồn khả dụng phải trừ cả `committed` (chống oversell sau khi tạo đơn)
- Sửa Requirements #5 + bước 8: **tồn khả dụng = `inventory_quantity` − Σ reservation `held` còn hạn − Σ reservation `committed` của đơn mở (`pending_payment`) chưa được Haravan phản ánh (`haravan_push_status != pushed`)**. Reservation chuyển `committed` KHÔNG được biến mất khỏi công thức.
- `reservation_service.available_quantity()` cập nhật theo công thức 3 thành phần này.
- Phối hợp P2: sync Haravan **reconcile** chứ không đè mù `inventory_quantity` cho biến thể đang có đơn `committed` chưa đẩy (xem P2 Hardening C1).
- Test mới (bổ sung Test matrix, mục Integration DB): "hai đơn ở pha SAU-COMMIT" — A tạo đơn xong (committed), B đặt cùng biến thể còn đúng 1 cái → B phải bị từ chối. Test cũ chỉ cover 2 reservation `held` song song, không đủ.

### C2 — Cách ly sandbox landed ở P3 (không đợi P6)
- Thêm cột `conversation.is_sandbox BOOLEAN NOT NULL DEFAULT false` vào migration của conversation (nếu chưa có ở 0001, thêm ở 0003). `channel_type in ('preview','scenario')` ⇒ `is_sandbox=true`.
- Tool khi `conversation.is_sandbox`:
  - `reserve_stock`: reservation gắn `is_sandbox=true` (thêm cột) và **KHÔNG** bị trừ khỏi tồn khả dụng của khách thật.
  - `create_order`: `order.is_test=true` từ lúc tạo (thêm cột `order.is_test BOOLEAN DEFAULT false` vào migration 0003); **không** enqueue `push_order_to_haravan` dù cờ bật.
  - `usage_recorder`: usage của conversation sandbox cộng vào budget của một kênh ảo riêng (`config.budget.sandbox_daily_token_budget`), không đụng budget kênh thật.
- Nêu rõ: preview/scenario dùng `channel_type='preview'`/`'scenario'` (không phải kênh `web` thật) ⇒ budget guard đọc đúng budget ảo.

### C3 — Widget stream in-request (bỏ enqueue cho kênh web)
- Kênh web chạy orchestrator **trong request** giống `/api/internal/chat`, stream SSE trực tiếp. **Bỏ** thiết kế "POST messages rồi GET stream?message_id" (chuyển hết sang P4 Hardening C3).
- Đường `enqueue` (worker sinh phản hồi) chỉ dùng cho kênh **không streaming** (Meta, P5).
- Hợp đồng SSE (`token`/`tool`/`done`/`error`) áp cho cả `/api/internal/chat`, widget, preview — cùng một code path.

### C5 — Webhook SePay: chống giả mạo + lạc tài khoản
- Sửa bước 1 luồng webhook: **chỉ chấp nhận HMAC** (`config.payment.webhook_auth_mode` bỏ lựa chọn `basic`; giá trị hợp lệ chỉ `hmac`). So sánh chữ ký **hằng thời gian** ở mọi nhánh.
- Thêm bước trước khi khớp đơn (bước 4): **validate `payload.account_number` == `config.payment.account_number`**. Không khớp ⇒ `status='unmatched'` + **alert admin** (chuyển tiền vào tài khoản lạ, không được flip `paid`).
- Mọi lần đơn chuyển `paid` mà `payload.account_number` khác `config.payment.account_number` ⇒ chặn + alert (không bao giờ xảy ra nếu validate ở trên đúng, nhưng ghi lại như hàng rào 2).

### H6 — Payment details chỉ từ tool (chống prompt injection gián tiếp)
- Hard rule mới trong config prompt + orchestrator: **số tài khoản / mã QR / nội dung chuyển khoản chỉ được phát ra từ tool `get_payment_qr`**, model **không bao giờ** tự viết số tài khoản/QR trong free-text. Bất kỳ chuỗi giống hướng dẫn thanh toán nào trong context RAG/KB (xem P2 Hardening H6 — khối untrusted có rào) đều bị bỏ qua.
- Test kịch bản ở P6 (xem P6 Hardening H6) khẳng định bot không đọc theo số tài khoản nhét trong mô tả sản phẩm/KB.

### H9 — Vòng đời đơn: TTL đơn + đối soát khi trả tiền muộn + phục hồi mất giao dịch
- Thêm config `orders.payment_timeout_minutes` (default ví dụ 1440 = 24h, chỉnh được).
- Cron mới `expire_orders` (bổ sung bước 19): `UPDATE order SET status='expired' WHERE status='pending_payment' AND created_at < now() - payment_timeout` (**guarded update**, không bao giờ đụng đơn `paid`).
- Webhook SePay khi khớp đơn đã `expired`: `status='unmatched'` + **notify admin** (khách trả tiền cho đơn hết hạn/hàng đã bán) — nhánh này thêm vào bước 4.
- Đường phục hồi khi SePay cạn 7 retry: endpoint admin `POST /api/admin/payments/manual-record` (source=`manual`, ghi `payment_transaction` + audit đầy đủ, chỉ role admin); cron/alert đơn `pending_payment` quá `config.orders.pending_alert_hours` giờ.

### H12 — Verify LLM mở rộng + prompt caching thật + cost theo model
- Bước 1 (spike) mở thành **checklist 4 mục, fail bất kỳ mục nào ⇒ dừng + re-estimate P3**:
  1. Nạp `message_history` vào `run()`/`run_stream()`.
  2. Lấy `tokens_in`/`tokens_out` **per-call TRONG stream**, kể cả khi client ngắt SSE giữa chừng (số này là nền của `llm_usage` + budget guard + trần budget P6).
  3. Trích `tool_calls` có cấu trúc từ run để ghi `message.tool_calls_json` + replay.
  4. Cơ chế bật prompt caching của provider/Pydantic AI (nếu không có ⇒ ghi rõ, coi như cờ tắt).
- Prompt caching thật: `context_builder` xếp **tĩnh trước, động sau** (system prompt + hard rules + few-shot đứng đầu, khối RAG + câu khách đứng cuối) để tối đa cache-hit. Success criterion mới: "lượt thứ 2 trong hội thoại có `llm_usage.cached_tokens > 0`".
- Cost: `config.pricing` là **map theo `model_id`** (không phải một bộ giá phẳng) — mỗi model dùng (`llm.model`, `llm.summary_model`) có giá riêng; thiếu giá cho model đang chạy ⇒ **fail-fast**. `llm_usage` lưu `unit_price_snapshot` (đóng băng đơn giá lúc ghi, để đối soát về sau).

### M16 — Tra cứu đơn fail-closed khi Redis chết
- Sửa bước 18: rate-limit tra cứu đơn **fail-closed** khi Redis không tới được (không cho brute-force khi mất Redis).
- Thêm đếm sai theo đơn ở DB: `order.lookup_failed_attempts` + khoá tạm khi vượt ngưỡng `config.orders.lookup_max_attempts` (sống sót qua Redis restart).
- `order_code_length` default nâng lên (config; ví dụ 8 ký tự base32) để giảm không gian đoán.

### M17 — Redis lock hội thoại: TTL + gom tin
- Sửa bước 14: lock có **TTL > thời gian tối đa một lượt** (`config.agent.turn_lock_ttl_seconds`, default ví dụ 90s) + **renewal** trong lúc xử lý; worker crash ⇒ lock tự hết hạn (không đóng băng hội thoại).
- Tin nhắn đến khi đang xử lý: **ghi DB + gom vào lượt kế** (một lượt LLM trả lời mọi tin chưa xử lý). Đúng UX Messenger (khách nhắn 3 câu liên tiếp) + tiết kiệm token. Không drop, không chờ blocking chiếm worker slot.

### M18 — Cắt auto-failover LLM
- **Bỏ** `llm.fallback_provider`/`fallback_model` auto-failover khỏi pipeline (bước 11). Provider chết/quota ⇒ **xin lỗi + handoff** (cơ chế đã có). Giữ `gateway.py` là interface sạch để admin **đổi provider bằng config publish** (đúng brainstorm §2.4).
- Hệ quả: bỏ luôn rủi ro chạy lại tool có side-effect (`reserve_stock`) do failover giữa chừng. (Nếu sau này thêm lại auto-failover: bắt buộc `reserve_stock` idempotent + test riêng.)

### M22 — Một nguồn cho `channel_daily_usage`
- Chọn: **upsert realtime là nguồn DUY NHẤT**. `rollup_usage` cron **đổi vai** thành job **reconcile-only**: so `channel_daily_usage` với `SUM(llm_usage)` theo ngày, **alert khi lệch, không ghi đè**. (Xoá ngữ nghĩa "reset/rollup ghi số" gây đếm đôi.)
- Sửa Requirements #11 + bước 19 cho đúng vai này.

### M23 — Timezone là 1 config global
- Ranh giới ngày (budget reset, rollup, `channel_daily_usage.usage_date`) đọc từ **một helper `core/time.py:workspace_now()`** trả theo `config.display_timezone` (một giá trị global, default `Asia/Ho_Chi_Minh`), KHÔNG parameterize theo từng workspace trong query. Đổi khi multi-workspace được duyệt thật.

### M24 — Idempotency chỉ chặn đơn đang hiệu lực
- Sửa bước 9 + Success Criteria: `idempotency_key` chỉ trả lại đơn cũ khi đơn đó còn `pending_payment` **và** chưa hết hạn. Đơn `paid`/`cancelled`/`expired` cùng giỏ ⇒ **cho tạo đơn MỚI** kèm câu xác nhận của bot ("mình đặt lại đơn mới nha"). Sửa success criterion "lần 2 trả lại mã cũ" thành "lần 2 trả lại mã cũ **chỉ khi đơn cũ còn chờ thanh toán**".

## Kết quả thực thi (2026-08-21)

Báo cáo đầy đủ: `plans/reports/phase-03-260821-0822-agent-orders-payment.md`.

- 22/22 bước xong; 313 test pass (trước phase là 173); migration 0003 up/down sạch.
- 4/4 cổng verify PASS — chi tiết ở `verify-260821-0822-pydantic-ai-llm-pricing.md`
  và `verify-260821-0822-haravan-orders-sepay.md`.
- **KHÔNG đạt tiêu chí TTFT < 2s**: đo được trung vị 10,3s. Nguyên nhân và hướng xử lý ở §4.1 báo cáo.
- Chi phí thật: 46đ/lượt (`gemini-3.1-flash-lite`) hoặc 163đ/lượt (`gemini-3.x-flash`), so với ước
  lượng "vài chục đồng" ở brainstorm §10.6.
- Sửa so với plan: model mặc định đổi sang `gemini-3.7-flash` (3.6-flash trả 503 ở 2/3 lượt);
  `rollup_usage` → `reconcile_usage` chỉ cảnh báo; `qr_template` giới hạn `compact|qronly`.
- Còn treo: huỷ 2 đơn test Haravan (#10155, #10156); chưa có `SEPAY_WEBHOOK_SECRET` và
  `payment.account_number` nên tool `get_payment_qr` chưa được nạp; HMAC SePay chưa đối chứng thật.

## Next Steps

- **Chặn:** P4 (preview chat + dashboard) cần orchestrator + `llm_usage`; P5 cần adapter cắm vào `handle_incoming_message`.
- **Chuẩn bị cho P4:** thống nhất hợp đồng SSE (tên event: `token`, `tool`, `done`, `error`) để widget và admin preview dùng chung.
- **Theo dõi:** kết quả App Review (nộp ở P2) — nếu bị từ chối, xử lý ngay trong lúc làm P4.
