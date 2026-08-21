# Verify 2026-08-21 — Pydantic AI + model id + đơn giá LLM

Đóng bước 1 và bước 2 của `plans/260819-1659-ai-sales-agent-platform/phase-03-agent-core-orders-payment.md`.
Mọi số dưới đây là **chạy thật**, không lấy từ `research/researcher-01-python-stack-report.md` (báo cáo đó đã lỗi thời).

## 1. Spike Pydantic AI — checklist H12 (4/4 PASS)

- Thư viện: `pydantic-ai-slim[google] == 2.32.1`, provider `GoogleModel` + `GoogleProvider`.
- Script: `scripts/spike-pydantic-ai-history.py`, chạy 2026-08-21 với `gemini-3.6-flash`.

| Mục | Kết quả | Bằng chứng |
|---|---|---|
| 1. Nạp `message_history` | PASS | `Agent.run(..., message_history=first.all_messages())` — lượt 2 trả đúng `DH-7K3M9Q` do lượt 1 nói. `message_history` có mặt trên `run`, `run_stream`, `run_stream_events`, `iter`, `run_sync`. |
| 2. Token in/out per-call trong stream | PASS | `in=116 out=249` đọc được **ngay sau khi ngắt stream giữa chừng**, và giữ nguyên sau khi drain nốt. `requests=1`. |
| 3. `tool_calls` có cấu trúc | PASS | `[{'tool': 'check_stock', 'args': {'variant_id': 4242}, 'id': 'call_1427343'}]` lọc từ `ToolCallPart` trong `result.all_messages()`. |
| 4. Prompt caching | PASS (có điều kiện) | Xem mục 1.2. |

### 1.1 Khác biệt API so với giả định trong plan — BẮT BUỘC nhớ khi viết orchestrator

- `StreamedRunResult.usage` và `AgentRunResult.usage` là **property**, KHÔNG phải method.
  `stream.usage()` ném `TypeError: 'RunUsage' object is not callable`.
- Trường token tên là `input_tokens` / `output_tokens` / `cache_read_tokens` / `cache_write_tokens`
  (`pydantic_ai.usage.RequestUsage`), không phải `tokens_in`/`tokens_out`. Gateway phải map lại
  sang tên cột của `llm_usage`.
- Ngắt stream giữa chừng vẫn đọc được usage đầy đủ ⇒ ghi `llm_usage` trong `finally` là an toàn,
  khách đóng tab không làm mất số liệu tính budget.

### 1.2 Prompt caching — implicit, có warm-up

Gemini không cần bật gì cả: caching là **implicit**. Đo với prefix tĩnh ~30.000 token lặp lại 3 lượt
(`gemini-3.6-flash`):

```
call0: in=30096 cache_read=0
call1: in=30096 cache_read=0
call2: in=30096 cache_read=24546   details={'cached_content_tokens': 24546, 'text_cache_tokens': 24546}
```

Kết luận:
- Cache **có chạy**, nhưng **không đảm bảo hit ngay lượt thứ 2**. Success criterion của H12
  ("lượt thứ 2 trong hội thoại có `llm_usage.cached_tokens > 0`") phải sửa thành
  **"có ít nhất một lượt trong hội thoại nhiều lượt ghi được `cached_tokens > 0`"** — đo được, còn
  ép đúng lượt 2 là ép một hành vi không nằm trong tay mình.
- Không có knob bật/tắt implicit caching. `GoogleModelSettings` chỉ có `google_cached_content`, đó là
  **explicit context caching** (phải tạo tài nguyên `CachedContent` trước) — không dùng ở P3.
- Vì vậy `config.llm.prompt_caching_enabled` mang nghĩa: *`context_builder` xếp tĩnh-trước-động-sau để
  ăn implicit cache*. Đặt default `true`.

## 2. Model id + đơn giá — verify 2026-08-21

### 2.1 Model có thật trên tài khoản (GET /v1beta/models)

`gemini-3.6-flash`, `gemini-3.7-flash`, `gemini-3.5-flash`, `gemini-3.5-flash-lite`,
`gemini-3.1-flash-lite`, `gemini-3-flash-preview`, `gemini-3.1-pro-preview`, `gemini-embedding-2`
— tất cả `generateContent` + `createCachedContent`, cửa sổ 1.048.576 token vào / 65.536 ra.

**Cảnh báo:** `gemini-2.5-flash` **404** khi gọi thật:
`"This model models/gemini-2.5-flash is no longer available to new users"`.
Model này vẫn xuất hiện trong danh sách `GET /models` nhưng gọi là chết ⇒ không được chọn làm default,
và `researcher-01 §2` (đề xuất Gemini 2.5 Flash) chính thức bỏ.

### 2.2 Đơn giá paid tier (ai.google.dev/gemini-api/docs/pricing, đọc 2026-08-21)

USD / 1M token:

| Model | Input | Output | Cached input | Ghi chú |
|---|---|---|---|---|
| `gemini-3.6-flash` | 0.75 | 3.75 | 0.075 | Giá khuyến mãi **tới 31-12-2026**; từ 01-01-2027 tăng gấp đôi (1.50 / 7.50 / 0.15) |
| `gemini-3.7-flash` | 0.75 | 3.75 | 0.075 | Cùng lịch tăng giá như trên |
| `gemini-3.5-flash` | 1.50 | 9.00 | 0.15 | |
| `gemini-3.5-flash-lite` | 0.30 | 2.50 | — | Không có context caching |
| `gemini-3.1-flash-lite` | 0.25 | 1.50 | 0.025 | Rẻ nhất còn dùng được |
| `gemini-embedding-2` | 0.20 | — | — | Khớp số phase 02 đã publish |

### 2.3 Chọn gì cho config version mặc định

- `llm.model = gemini-3.6-flash` — giữ nguyên model dự án cũ đã chạy thật, tránh đổi cùng lúc hai biến
  (model mới + kiến trúc mới) khi chưa có bộ kịch bản đo chất lượng (P6).
- `llm.summary_model = gemini-3.1-flash-lite` — tóm tắt là việc dễ, rẻ hơn 3× input và 2,5× output.
- `pricing.models` seed đủ giá cho **cả hai** model trên (H12 bắt fail-fast khi thiếu giá của model
  đang chạy).

### 2.4 Việc phải làm trước 01-01-2027

Giá `gemini-3.x-flash` tăng gấp đôi. `pricing` là config nên chỉ cần admin publish lại, **không cần
deploy**. Đưa vào lịch nhắc P7.

## Chưa giải quyết

- `pricing.usd_to_vnd = 25000` vẫn là số ước lượng, chưa tra tỷ giá thật. Là config, admin sửa được;
  cần chốt trước khi lên số tiền thật cho dashboard P4.
- Chi phí thật/lượt (bước 22) chưa đo — cần orchestrator chạy được trước.
