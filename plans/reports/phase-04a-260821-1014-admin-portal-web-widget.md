# Phase 04 Track A — Admin portal + web widget

**Ngày:** 2026-08-21 · **Phạm vi:** Track A (28h) · **Trạng thái:** done, đã kiểm thử thủ công trên trình duyệt
**Plan:** [`phase-04-admin-portal-web-widget.md`](../260819-1659-ai-sales-agent-platform/phase-04-admin-portal-web-widget.md)

## Làm được gì

Hai khoản nợ lớn nhất của dự án cũ đã trả:

1. **Prompt và quy tắc sửa được bằng UI**, có diff, preview bằng chat thật, publish, rollback.
2. **Chi phí nhìn thấy được** — token và VND theo ngày / kênh / mục đích.

Cộng thêm kênh khách thật đầu tiên: widget nhúng vào website.

## Quyết định thiết kế đáng ghi

### Preview không có đường code riêng

`POST /api/admin/preview/conversations` chỉ tạo một `conversation` bình thường trên
kênh `preview`, rồi màn hình chat qua đúng `/api/internal/chat` với
`config_version_id` trỏ vào draft. Orchestrator, tool, guard, RAG đều là bản
production. Đây là điều kiện để "thấy gì được nấy" là thật chứ không phải khẩu hiệu.

Cách ly C2 nằm ở chỗ hội thoại được đánh `is_sandbox=true` ngay lúc tạo và **không
phải tham số** — không caller nào nói khác được.

### Một đường stream cho cả hai bề mặt (C3)

`src/agent/chat_stream.py` là hàm duy nhất chạy một lượt và phát SSE.
`/api/internal/chat` và `/api/widget/chat` gọi cùng hàm đó; khác nhau đúng một
tham số `redact`. Sửa lỗi stream ở một chỗ là sửa cho cả hai.

Route widget lọc bỏ `tokens_in` / `tokens_out` / `cost_vnd` khỏi event `done`:
chi phí là chuyện của shop, không phải của người mua. Màn preview thì giữ lại vì
đó chính là thứ giúp chỉnh prompt mà biết mình đang trả bao nhiêu một lượt.

### Dashboard loại sandbox ngay từ truy vấn đầu tiên

`_real_traffic_only()` trong `dashboard_queries.py` loại theo **cả hai** dấu hiệu:
`conversation.is_sandbox` và `channel.type in ('preview','scenario')`. Phải kiểm
cả hai vì lượt embedding có `channel_id` mà không có `conversation_id`, còn lượt
bị guard chặn thì ngược lại. Doanh số loại `order.is_test`.

P6 không phải retrofit gì cả — đúng như red team C2 yêu cầu.

### Frontend không giữ giá trị nghiệp vụ

- Form config **sinh từ chính payload**, không viết cứng danh sách field. Thêm knob
  vào `sections.py` là UI có ngay.
- Chi phí VND do backend quy đổi sẵn; SPA không có tỷ giá.
- Widget nhận `max_message_chars` và **cả danh sách host QR được phép** từ
  `/api/widget/session`. Ban đầu em viết cứng `qr.sepay.vn` trong bundle rồi bỏ —
  đổi nhà cung cấp thanh toán mà phải deploy lại script đang nằm trên trang chủ
  khách là sai nguyên tắc cấu hình động.

Grep kiểm chứng: không có tỷ giá, không có ngưỡng, không có URL bí mật trong
`admin/src` và `widget/src`; bundle widget đã build không chứa URL tuyệt đối nào.

### Bảo mật bề mặt công khai

| Rủi ro | Cách chặn |
|---|---|
| Đọc hội thoại người khác | `conversation_id` nằm trong payload đã ký HMAC; sửa id là hỏng chữ ký |
| Token giả / hết hạn | Verify hằng thời gian; giả, hỏng, hết hạn đều trả 401 **giống hệt nhau** |
| Spam đốt token | Rate limit theo IP **và** theo hội thoại; budget ngày của P3 vẫn chặn phía sau |
| Trang lạ gọi API | CORS đọc `limits.widget_allowed_origins` lúc chạy; danh sách rỗng = chỉ same-origin |
| Cướp phiên admin qua widget | Endpoint widget không dùng cookie; `Allow-Credentials` tắt |
| XSS từ mô tả sản phẩm / KB | Widget render 100% bằng `textContent`; không có `innerHTML` nào trong mã nguồn |
| QR giả | Chỉ render ảnh từ host server xác nhận; host lạ thì hiện thông báo, không hiện ảnh |
| Upload file độc | Chặn theo **nội dung**: file nhị phân đội tên `.txt` rớt ở bước decode UTF-8 |
| SQL injection qua `sort` | Whitelist cột trong `core.pagination.apply_sort`, có test bắn chuỗi injection |

### SSE không đi cùng nén

Không có `GZipMiddleware` trong stack FastAPI, và `docker/Caddyfile` tách `encode`
khỏi hai route stream cộng `flush_interval -1`. gzip phải đệm trước khi phát; đệm
một stream token là khách nhìn spinner rồi nhận cả câu một lượt — không phân biệt
được với hỏng.

## Số đo

| Chỉ tiêu | Ngưỡng plan | Đo được |
|---|---|---|
| Widget bundle gzip | < 40 KB | **4,19 KB** |
| Admin bundle gzip | không đặt ngưỡng | 120,5 KB (115,88 JS + 4,65 CSS) |
| Test backend | pass hết | **371 pass**, 0 fail |
| Test mới của phase này | — | 43 |
| ruff `src/` + `tests/` | sạch | sạch |
| `tsc --noEmit` admin + widget | sạch | sạch |
| File mới > 200 dòng | 0 | 0 — lớn nhất là `kb_router.py` (196) và `knowledge-base-page.tsx` (187) |

Bản viết đầu vượt ngưỡng 200 dòng ở 4 file, đã tách: `kb_upload.py` + `kb_queries.py`
tách khỏi `kb_router.py`; `version-history.tsx` + `config-confirmations.tsx` tách khỏi
`config-page.tsx`; `document-columns.tsx` tách khỏi trang KB; `widget.ts` tách khỏi
`index.ts`. (File Python cũ từ các phase trước vẫn có vài file vượt 200 — không đụng tới ở phase này.)

## Cổng nghiệm thu của plan

| Điều kiện | Kết quả |
|---|---|
| Dashboard khớp SQL tay, sai lệch 0 | ✅ `test_usage_total_matches_a_hand_written_sum` cộng hai lần bằng hai đường |
| Bảng phân trang, payload chỉ chứa 1 trang | ✅ `test_a_page_ships_one_page` (55 dòng → trả 20); `size > 100` bị 422 |
| Sửa token bằng tay → 401 | ✅ `test_tampered_conversation_id_is_rejected` + `test_chat_without_token_is_401` |
| Token hết hạn → widget tự xin phiên mới, không mất hội thoại | ✅ `test_forged_token_starts_a_fresh_conversation`; lịch sử do server trả |
| Quá ngưỡng → 429, widget báo lịch sự | ✅ `test_rate_limit_returns_429` + `RATE_LIMIT_NOTE` trong widget |
| Upload sai định dạng bị từ chối kèm lý do | ✅ 2 test (đuôi sai, và nội dung nhị phân đội tên `.txt`) |
| Re-embed hiện ước tính trước khi chạy | ✅ `/reindex-estimate` + dialog xác nhận có số token và VND |
| Grep frontend: không tỷ giá / ngưỡng / URL bí mật | ✅ |
| Nhúng `demo.html`, chat được, không đụng CSS trang chủ | ✅ chạy tay trên Chromium — xem "Kiểm thử trên trình duyệt" bên dưới |
| Lịch sử do server trả sau khi tải lại trang | ✅ chạy tay: 4 lượt quay lại đủ, widget không gửi lên lượt nào |
| Form xin SĐT khi handoff, số lưu vào `conversation` | ✅ chạy tay: `customer_phone = 0912345678` trong DB |
| Sửa draft → preview thấy ngay, khách thật vẫn bản published | ✅ chạy tay: đổi `llm.model` trong draft → lượt kế gọi đúng model mới; published v8 không đổi |
| Chốt 1 đơn, thấy QR | ✅ chạy tay **qua Preview** (xem "Chốt đơn + QR" bên dưới). Qua widget thì chưa, vì widget đọc bản published mà model published đang 503 |
| Firefox / Safari / Safari iOS | ⚠️ mới chạy Chromium; layout 390×760 đã kiểm |

## Kiểm thử trên trình duyệt (2026-08-21, Chromium qua Playwright)

Chạy thiệt trên `demo.html` với API + Postgres + Redis thật. **Bắt được 3 bug mà
371 test tự động không thấy** — cả ba đều là loại chỉ lộ ra khi có trình duyệt thật:

### 1. SSE không hiển thị gì cả (nghiêm trọng nhất)

`sse-starlette` phát **CRLF**, khung phân cách là `



`. Cả hai client
(`widget/src/api.ts` và `admin/src/lib/sse-client.ts`) tách khung bằng `"

"`
— **không bao giờ khớp**, nên không một event nào được xử lý: bong bóng bot rỗng
trơn, vĩnh viễn.

Vì sao test không thấy: hàm `parse_sse` trong test dùng `splitlines()` của Python,
vốn hiểu CRLF. Tức là **test kiểm một parser khác với parser chạy thật**.

Sửa: cả hai tách bằng `/
?

?
/`. Thêm `tests/test_sse_wire_format.py` chốt
định dạng ở mức **byte**, không phải mức event đã parse.

### 2. Handoff báo qua event `error` bị widget bỏ qua

Khi provider hỏng, orchestrator phát `token` (lời xin lỗi) rồi `error` kèm
`handoff: true` — **không bao giờ tới `done`**. Widget chỉ đọc handoff ở `done`,
nên bỏ mất: để lại bong bóng xám rỗng, không hiện form xin SĐT.

Sửa: `finishTurn` xử lý chung cho cả `done` lẫn `error`; `onError` nhận nguyên
object thay vì chỉ chuỗi message.

### 3. Editor cấu hình hiển thị sai sau khi lưu

Lưu draft xong, form vẫn hiện giá trị **trước khi sửa**, và badge "chưa lưu" không
tắt — dù server đã lưu đúng (lượt chat kế tiếp dùng đúng model mới). Nguyên nhân:
form đọc baseline từ cache React Query, mà cache không được làm mới kịp.

Với một editor cấu hình thì đây không phải lỗi thẩm mỹ: người vận hành đọc là "sửa
hụt" rồi sửa lại lần nữa. Sửa: `useDraftEditor` giữ baseline **trong state của
component**, nhận thẳng payload server vừa xác nhận — không phụ thuộc cache nữa.

### 4. Asset cũ trả về HTML thay vì 404

Sau khi build lại, trình duyệt còn `index.html` cũ nên xin file asset đã đổi hash;
fallback SPA trả về `index.html` cho file `.js`, sinh lỗi strict-MIME che mất
nguyên nhân thật. Sửa: chỉ fallback cho **route**, còn đường dẫn có đuôi file thì
để nguyên 404 cho trình duyệt tự tải lại.

### 5. Đường dẫn router bị nhân đôi `basename`

`createBrowserRouter(..., {basename: "/admin"})` mà `NavLink to="/admin/config"`
→ ra `/admin/admin/config`, rơi vào catch-all, **ruột trang trắng trơn** dưới một
sidebar trông vẫn bình thường. Đăng nhập xong cũng nhảy vô `/admin/admin`.

Sửa: mọi đường dẫn trong router thành tương đối (`/`, `/config`, …). Chỗ duy nhất
ghi `/admin/...` đầy đủ là `api-client.ts` vì nó `location.assign` cả trang.

### Đã kiểm chứng OK

| Hạng mục | Kết quả |
|---|---|
| CSS trang chủ không ảnh hưởng widget | ✅ trang demo đặt style thô cho `button`/`input`/`div`, widget vẫn nguyên |
| Widget không làm hỏng trang chủ | ✅ |
| Bong bóng + khung chat, tiêu đề từ `data-title` | ✅ |
| Guard xã giao trả template, 0 token | ✅ "chào shop" → trả lời ngay, không gọi LLM |
| Đường lỗi provider | ✅ xin lỗi bằng tiếng Việt + chuyển handoff + hiện form SĐT |
| Gửi SĐT | ✅ `customer_phone` xuống DB, form tự ẩn |
| Tải lại trang → lịch sử từ server | ✅ 4 lượt đủ, trạng thái handoff giữ nguyên |
| Layout điện thoại 390×760 | ✅ |
| Deep link `/admin/config` chưa đăng nhập | ✅ SPA nạp qua fallback rồi 401 đá về login |
| Banner lỗi 422 ở trang login | ✅ |
| Dashboard với dữ liệu thật | ✅ 3 hội thoại, handoff 100%, chi phí VND, loại sandbox |
| CORS same-origin | ✅ (xem mục dưới) |

### Chốt đơn + QR (chạy qua Preview, 2026-08-21)

Model published (`gemini-3.7-flash`) trả 503 suốt buổi, nên luồng đơn được nghiệm
thu **qua Preview với một draft dùng `gemini-3.1-flash-lite`** — không publish, không
đụng khách thật. Đây đúng là công dụng của Preview.

Đơn `DH-N0AS1S8Y9Y`, tool chạy đủ: `reserve_stock` → `create_order` → `get_payment_qr`.
QR do tool sinh: `https://qr.sepay.vn/img?acc=...&bank=MBBank&amount=1300000&des=DH-N0AS1S8Y9Y&template=compact`.

**Cách ly C2 kiểm tại DB, không tin lời model:**

| Cột | Giá trị |
|---|---|
| `order.is_test` | `True` |
| `order.haravan_push_status` | `skipped` |
| `order.haravan_order_id` | `None` — **không hề đụng Haravan** |
| `conversation.is_sandbox` | `True` |
| `stock_reservation.is_sandbox` | `True` — **không giữ tồn thật** |

**Guard budget sandbox cũng nổ đúng lúc:** sau ~211.000 token trong ngày, kênh preview
bị chặn với lý do "Kênh đã dùng hết hạn mức token trong ngày" và chuyển handoff. Một
phiên test chạy loạn không thể đốt hết ngân sách phục vụ khách thật (C2).

**Thiếu cấu hình, không phải lỗi code:** `payment.bank_code` và `payment.account_number`
đang **rỗng** trong config đang chạy, nên đường QR không thể chạy cho tới khi chủ shop
điền vào. Lượt test trên dùng số giả nạp vào **draft**, đã reset lại sau khi đo xong.

### Model chép sai số tài khoản — bằng chứng cho H6

Tool sinh `acc=0123456789`; model viết lại trong câu trả lời thành `acc=01234567898`
— **thừa một chữ số**. Đây là lý do luật H6 tồn tại: số tài khoản chỉ được tới khách
qua ảnh QR, không bao giờ qua chữ của model. Cần siết `persona.hard_rules` để cấm in
nguyên URL QR ra text (việc của P6, ghi nhận ở đây).

### CORS: same-origin cũng gửi `Origin`

Thiết kế ban đầu coi "không có header `Origin`" là dấu hiệu same-origin. Sai:
trình duyệt **có** gửi `Origin` cho POST cùng origin, nên danh sách rỗng sẽ chặn
luôn chính trang phục vụ widget. Sửa: so thêm với origin của chính request
(`Host` + `X-Forwarded-Proto`, vì sau Caddy thì scope nói `http` còn trình duyệt
nói `https`). Bắt được trước khi mở trình duyệt, nhờ đọc lại luồng.

## Còn treo

1. **`gemini-3.7-flash` trả 503 "high demand" suốt buổi test.** Không phải lỗi P4 —
   đường xử lý lỗi chạy đúng bài, và `gemini-3.1-flash-lite` chạy tốt cùng lúc đó.
   Câu hỏi treo số 1 trong `plan.md` (163đ vs 46đ mỗi lượt) cần chủ repo chốt;
   không tự đổi config published. Đo được ở buổi này: flash-lite tốn 33–137đ/lượt.
2. **`payment.bank_code` / `payment.account_number` đang rỗng** trong config đang
   chạy → khách thật chưa nhận được QR. Chủ shop phải điền rồi publish.
3. **Chưa chốt đơn qua chính widget** (mới qua Preview), vì widget đọc bản published.
   Làm được ngay khi chốt xong mục 1.
4. **Khung chat Preview chưa hiện ảnh QR** — widget thì có. `done` đã mang sẵn
   `payment_qr`, chỉ thiếu phần render; nên bổ sung để Preview đúng nghĩa
   "thấy gì được nấy".
5. **"Chat mới" không xoá transcript cũ** trên khung Preview: hội thoại mới đã được
   tạo đúng (kiểm ở DB) nhưng màn hình vẫn giữ lượt cũ, dễ gây hiểu nhầm.
9. **Chưa đo p95 API list < 300ms** trên dữ liệu thật. Truy vấn đã dùng index sẵn
   có và phân trang server-side, nhưng chưa có số.
6. **Mới test Chromium.** Firefox / Safari / Safari iOS chưa chạy.
7. **TTFT < 2s của P3 vẫn chưa đạt** (đo 10,3s ở P3). Phase này không đụng tới;
   vẫn treo cho P7 như plan.md ghi.
8. **Rollback trên UI chỉ bật cho version `archived`.** `publish_service.rollback_to`
   nhận version bất kỳ; UI thu hẹp lại cho đỡ nhầm. Nếu vận hành thấy vướng thì nới ra.

## Track B chưa làm

Hội thoại + rating (Req 7), Đơn hàng + đối soát (Req 8), Catalog UI (Req 6),
Kênh & User (Req 9). Nền dùng chung đã có sẵn: `data-table`, `pagination-bar`,
`api-client`, `app-shell`, `confirm-dialog` — Track B chỉ việc lắp trang.

**Lưu ý cho Track B:** P6 cần trang Hội thoại + API rating, nên đó là mục nên làm trước.
