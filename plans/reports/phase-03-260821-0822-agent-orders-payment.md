# Phase 03 — Lõi agent + đơn hàng + thanh toán (hoàn thành 2026-08-21)

Kết quả thực thi `plans/260819-1659-ai-sales-agent-platform/phase-03-agent-core-orders-payment.md`.
Báo cáo verify chi tiết tách riêng:
- `verify-260821-0822-pydantic-ai-llm-pricing.md` (bước 1, 2)
- `verify-260821-0822-haravan-orders-sepay.md` (bước 3, 4)

## Trạng thái

**22/22 bước code xong. Test: 313 pass (trước phase này là 173, thêm 140).**
`ruff check` sạch, `alembic check` không lệch, migration 0003 up/down chạy được cả hai chiều.

**MỘT yêu cầu phi chức năng KHÔNG đạt** — TTFT < 2s. Số đo thật ở §4. Không có cách nào
diễn giải cho nó thành đạt; chi tiết nguyên nhân và hướng xử lý cũng ở §4.

## 1. Bốn cổng verify (bắt buộc trước khi code) — 4/4 PASS

| Bước | Kết quả | Điểm phải nhớ |
|---|---|---|
| 1. Spike Pydantic AI (checklist H12, 4 mục) | PASS | `stream.usage` / `result.usage` là **property**, không phải method. Trường tên `input_tokens`/`output_tokens`/`cache_read_tokens`. Usage đọc được cả khi client ngắt stream giữa chừng ⇒ ghi `llm_usage` trong `finally` là an toàn. |
| 2. Model id + đơn giá | PASS | Giá đọc từ trang chính chủ 2026-08-21. `gemini-2.5-flash` **404 "no longer available to new users"** dù vẫn xuất hiện trong `GET /models`. |
| 3. Haravan `POST /orders` | PASS (2 đơn thật) | Thiếu `email` ⇒ Haravan **âm thầm vứt** tên/SĐT/địa chỉ khách. Chi tiết 4 luật map ở báo cáo verify. |
| 4. SePay QR + auth webhook | PASS (một phần) | `compact2` **không phải template hợp lệ** — SePay lặng lẽ trả ảnh mặc định. HMAC chưa đối chứng bằng webhook thật (chưa có tài khoản). |

## 2. Đã đóng những nợ nào

| Nợ | Cách đóng | Test chứng minh |
|---|---|---|
| Mã đơn đoán được | 10 ký tự base32 ngẫu nhiên, `ix_order_order_code` unique | `test_tools_create_order.py::test_order_starts_awaiting_payment_with_a_random_code` |
| History giả được | Client chỉ gửi tin mới; lịch sử dựng từ bảng `message` | `test_orchestrator_flow.py::test_history_is_rebuilt_from_the_database` |
| Bán trùng | Reservation + `FOR UPDATE` + công thức C1 3 thành phần | `test_reservation.py::test_committed_reservation_still_blocks_stock` |
| Đơn trùng | `idempotency_key` unique, chỉ chặn khi đơn còn hiệu lực (M24) | `test_a_closed_order_does_not_block_a_new_one` |
| LLM bịa giá | `create_order` không có trường giá; giá đọc trong transaction | `test_total_comes_from_the_catalogue`, `test_order_item_snapshots_survive_a_price_change` |
| Không đo được chi phí | `llm_usage` + `channel_daily_usage`, snapshot đơn giá | `test_usage_and_the_daily_counter_are_written` |

## 3. Bug tự tay tìm được trong lúc làm (không phải lý thuyết)

1. **Savepoint không cô lập** — `session.add()` để ngoài `begin_nested()` khiến webhook trùng làm
   hỏng cả transaction đang flip đơn sang `paid`. Test `test_the_same_callback_three_times_pays_once`
   bắt được. Sửa: `add` vào trong savepoint + `expunge` khi đụng unique.
2. **`idempotency_key` tràn cột** — chiêu "nhả khoá" bằng cách nối `:{id}` vượt `VARCHAR(64)`.
   Sửa: băm lại sha256 thay vì nối chuỗi.
3. **Lock hội thoại không nhả** — `fakeredis` (và vài bản Redis quản lý) không chạy `EVAL`, làm lock
   sống tới hết TTL và **đóng băng hội thoại**. Sửa: fallback get-compare-delete, có ghi rõ đánh đổi.
4. **Đổi `qr_template` thành `pattern=` làm chết app** — config đã publish mang `compact2` trở thành
   không load được, tức deploy lên là không boot. Sửa: `field_validator` ép về giá trị hợp lệ kèm
   WARNING, giữ payload cũ đọc được. **Bài học: siết ràng buộc trên dữ liệu đã lưu phải tương thích ngược.**
5. **Embed câu khách 2 lần mỗi lượt** — tìm sản phẩm và tìm KB dùng chung một câu nhưng gọi provider
   riêng. Sửa: embed một lần, truyền vector qua (`vector_out` / `query_vector`).

## 4. Đo thật — TTFT KHÔNG ĐẠT, chi phí cao hơn ước lượng

`scripts/measure-agent-turns.py`, 10 câu hỏi khác nhau, catalogue thật (74 sản phẩm / 937 biến thể).

| Model | Lượt thành công | TTFT trung vị | TTFT p90 | Token vào tb | Token ra tb | Chi phí tb/lượt |
|---|---|---|---|---|---|---|
| `gemini-3.6-flash` | 1/10 | — | — | — | — | ~163đ (3 lượt đo riêng) |
| `gemini-3.7-flash` | 1/10 | — | — | — | — | 172đ (1 lượt) |
| `gemini-3.1-flash-lite` | **10/10** | **10.28s** | 16.32s | 7.213 | 90 | **46,16đ** |

### 4.1 TTFT: yêu cầu < 2s, đo được 10,3s

Không đạt. Ba nguyên nhân đo được, không phải đoán:

1. **Provider chậm và chập chờn.** Đo trực tiếp một lời gọi model trần (không qua orchestrator) ra
   TTFT 1,14s ở lần tốt nhất và 5–6s ở trung vị — tức phần lớn độ trễ nằm ở phía Google, không phải
   ở code. Trong ngày đo, `gemini-3.6-flash` trả **HTTP 503 "experiencing high demand"** ở 2/3 lượt
   và `gemini-3.7-flash` ở 9/10 lượt.
2. **Prompt vào quá lớn:** 7.213 token/lượt. System prompt + hard rules chiếm phần cố định, khối RAG
   phần còn lại. Token vào càng nhiều thì thời gian tới token đầu càng lâu.
3. **Một vòng embedding nằm trước LLM.** Đã giảm từ 2 xuống 1 (§3.5); không bỏ hẳn được vì khối RAG
   phải có trước khi gọi model.

**Chưa làm, đề xuất cho P4/P7** (không tự ý làm vì đổi kiến trúc): stream khối "đang soạn" trước khi
gọi model; cắt `rag.max_context_chars`; hoặc bỏ khối RAG mặc định và để model tự gọi `search_products`
khi cần — đổi 1 vòng embedding lấy 1 vòng tool call, cần đo mới biết hơn hay kém.

### 4.2 Chi phí: brainstorm §10.6 đoán "vài chục đồng/lượt"

- `gemini-3.1-flash-lite`: **46đ/lượt** — đúng tầm "vài chục đồng".
- `gemini-3.x-flash`: **163–172đ/lượt** — gấp 3–4 lần ước lượng.

Lý do khác biệt: **token "suy nghĩ" ẩn.** Đo 2026-08-21 trên `gemini-3.7-flash`: 469 trong 538 token
đầu ra là `thoughts_tokens` — khách không thấy một chữ nào nhưng vẫn tính tiền theo giá output
($3,75/1M). Dòng lite không suy nghĩ nên không tốn khoản này.

`gemini-3.6-flash` **không cho tắt suy nghĩ** (`thinking_budget: 0` → HTTP 400).

### 4.3 Prompt caching có chạy trong pipeline thật

`cache_read_tokens` > 0 xuất hiện ở 1–2 trong 10 lượt đo. Xác nhận thứ tự tĩnh-trước-động-sau của
`context_builder` ăn được implicit cache của Gemini. **Sửa success criterion của H12**: không ép
"lượt thứ 2 phải có cache", vì cache cần warm-up và không nằm trong tay mình.

### 4.4 Model mặc định đã đổi

`config.llm.model` từ `gemini-3.6-flash` → **`gemini-3.7-flash`** (cùng giá, chạy được khi 3.6 thì không).
Đây là **giá trị config**, đổi bằng publish chứ không cần deploy — xem §7 để chốt lại.

## 5. Khác biệt so với plan (và vì sao)

| Plan viết | Thực tế làm | Lý do |
|---|---|---|
| `rollup_usage` cron | Đổi tên `reconcile_usage`, **chỉ so sánh + cảnh báo**, không ghi đè | M22 đã chốt: một nguồn ghi duy nhất |
| `payment.qr_template` giá trị tự do | Ép về `compact`\|`qronly`, coerce giá trị lạ kèm WARNING | Đo được `compact2` không tồn tại; nhưng không dùng `pattern=` vì phá payload đã publish |
| `handoff_event` trong `channels/models.py` | Tách file `channels/handoff_models.py` | `models.py` sát trần 200 dòng |
| Fake LLM provider tự viết | Dùng `FunctionModel` của Pydantic AI | Test đi đúng code path production, thay vì chứng minh cái fake chạy được |
| `MAX_VARIANTS_RETURNED`, cap tóm tắt viết cứng | Chuyển thành `rag.max_variants_in_tool_reply`, `token_saving.summary_max_input_chars` | Luật "không fix cứng giá trị nghiệp vụ" |

## 6. Kiểm tiêu chí "không fix cứng"

`grep -rn` trên `src/`: không có mã ngân hàng, không có số tài khoản, không có model id nào ngoài
`config/defaults.py` (hai chỗ còn lại trong `sections.py` là **comment** ghi lại ngày hiệu chỉnh).

## 7. Việc phải làm bằng tay / cần chốt

1. **Huỷ 2 đơn test trên Haravan**: `#10155` (đơn hỏng, mất thông tin khách) và `#10156`, mỗi đơn
   850.000đ, đang giữ tồn của biến thể `KMVH260121.M`.
2. **Chốt model chạy thật.** Chênh lệch ~3,5 lần chi phí giữa `gemini-3.7-flash` (163đ/lượt, trả lời
   dài hơn, có suy luận) và `gemini-3.1-flash-lite` (46đ/lượt, trả lời ngắn hơn). Chất lượng chưa đo
   được — bộ kịch bản chấm điểm là P6. Đề xuất: chạy `gemini-3.7-flash` tới khi P6 có số, rồi quyết.
3. **`SEPAY_WEBHOOK_SECRET` + `payment.account_number` / `bank_code`** chưa có ⇒ tool `get_payment_qr`
   hiện **không được nạp** (registry bỏ tool khi thiếu tài khoản), tức bot chưa đưa QR được.
4. **Xác thực HMAC của SePay phải bắn thử một lần bằng webhook thật** trước khi lên production.
5. **`pricing.usd_to_vnd = 25000`** vẫn là số ước lượng, chưa tra tỷ giá.
6. **Trước 2027-01-01**: giá `gemini-3.x-flash` tăng gấp đôi, phải publish lại `pricing`.

## Chưa giải quyết

- TTFT < 2s (§4.1). Cần quyết định kiến trúc ở P4/P7.
- Chất lượng trả lời chưa đo được — không có bộ kịch bản chấm điểm tới P6.
- Đẩy đơn Haravan đã viết đủ (mapper, worker, retry, limiter chung) và test bằng HTTP mock, nhưng
  **chưa chạy end-to-end với `push_to_haravan=true`** trên đơn thật do cờ đang tắt.
- Kênh notify handoff để trống có chủ ý (P5).
