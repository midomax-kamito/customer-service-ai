# Handoff — tiếp tục Phase 04 Track B

**Ngày:** 2026-08-21 · **Đang ở:** P4b (~40%) · **Branch:** `main`, 14 commit **local, chưa push**

Đọc file này là đủ để cook tiếp, không cần đọc lại lịch sử session.

---

## 1. Trạng thái dự án

| Phase | Trạng thái |
|---|---|
| P1, P2, P3 | done |
| **P4a** (Admin core + widget) | **done** — báo cáo: `phase-04a-260821-1014-admin-portal-web-widget.md` |
| **P4b** (Admin mở rộng) | **đang làm, ~40%** — backend xong, frontend chưa |
| P5, P6, P7 | chưa đụng |

P6 phụ thuộc P4b (UI chấm điểm). P5 mở khoá nhưng nghiệm thu cần Meta app + dev mode 25 tester + HTTPS công khai (việc vận hành, chưa xong).

---

## 2. P4b — đã xong

### Migration 0004 (`migrations/versions/0004_message_rating.py`)
Thêm `message.rating`, `rating_note`, `rated_by`, `rated_at`.

**Quyết định cần biết:** phase file Req 7 ghi "dùng cột `message.rating` đã có từ P1", nhưng red-team **M21 đã dời cột này sang migration P6**. Mà P6 lại cần UI chấm điểm của P4b → kẹt. Đã xử: thêm cột ngay lúc bắt đầu dùng thật (đúng tinh thần M21). `corrected_content` **vẫn để P6** vì chưa ai đọc/ghi.

### API Hội thoại (`src/admin_api/conversation_router.py` + `_schemas` + `_presenter`)
- `GET /api/admin/conversations` — lọc `channel_type`/`status`/`from`/`to`/`is_sandbox`, `q` tìm theo tên + SĐT, phân trang server-side
- `GET /api/admin/conversations/{id}` — transcript đủ, kèm tool call / token / latency
- `POST .../messages/{message_id}/rating` — 👍/👎 + ghi chú
- `POST .../{id}/handoff` — chuyển tay, đi qua đúng `set_handoff` mà guard dùng

**Luật đã cứng hoá (đừng nới ra):**
- `rating` là `Literal[-1, 1]`, **không phải** `ge=-1, le=1` — kiểu range lọt số 0, mà 0 là giá trị cột này tuyệt đối không được có. "Chưa chấm" = NULL, P6 phải phân biệt được với "đã xem, thấy tạm".
- Chỉ chấm được message `role='assistant'`.
- `rated_by` = SET NULL — xoá tài khoản người chấm **không** được xoá đánh giá.
- Sandbox **ẩn mặc định** nhưng vẫn tìm được bằng `is_sandbox=true` (khác dashboard: dashboard loại hẳn).

### API Đối soát (`src/admin_api/reconciliation_router.py` + `_schemas` + `_presenter`)
- `GET /api/admin/orders` — lọc `status_filter`/`push_status`/`include_test`/`overdue_only`, `q` theo mã đơn + SĐT + tên
- `GET /api/admin/orders/{order_code}` — chi tiết + line item (giá đóng băng lúc mua)
- `POST /api/admin/orders/{order_code}/push` — đẩy lại Haravan
- `GET /api/admin/payments/transactions` + `/{id}` — đối soát

**Luật đã cứng hoá:**
- `is_overdue` tính **ở server** theo `orders.pending_payment_alert_hours` (H9) — list với detail không được nói khác nhau.
- Đẩy lại Haravan **chỉ từ `failed`/`pending`**. `pushed` = xong, `skipped` = cố ý (sandbox hoặc tắt `push_to_haravan`). Đẩy lại đơn đã `pushed` là nhân đôi đơn bên shop.
- `raw_payload` chứa **số tài khoản người trả** (dữ liệu bên thứ ba) → **chỉ admin**, và **không bao giờ** nằm trong list response.
- Đã **xoá** `GET /api/orders` (list đơn cũ): có trước chuẩn phân trang chung, trả dict thô, không tìm kiếm/lọc ngày. `/api/orders/lookup` công khai thì giữ nguyên.

### Test
`tests/test_conversation_router.py` (13) + `tests/test_reconciliation_router.py` (13). Toàn bộ suite: ruff sạch, pytest EXIT=0.

---

## 3. P4b — còn phải làm

### Backend
- [ ] **API Người dùng** — chưa có gì (auth router mới chỉ có login/logout/me). Cần: list/create/update role/đổi mật khẩu, **chỉ `admin`**. Đặt ở `src/admin_api/user_router.py`.

### Đã có sẵn, khỏi viết
- Kênh + credential: `src/channels/router.py` (CRUD + `PUT /{id}/credentials`, GET chỉ trả 4 ký tự cuối) — từ P1
- Catalog: `src/catalog/router.py` (products, sync-logs, sync, re-embed) — từ P2
- Ghi nhận thanh toán tay: `POST /api/admin/payments/manual-record` — từ P3 (H9)

### Frontend — 5 trang, chưa làm gì
- [ ] `admin/src/pages/conversations/` — list + detail + nút 👍/👎 + nút handoff tay
- [ ] `admin/src/pages/orders/` — list + detail + nút đẩy lại Haravan
- [ ] `admin/src/pages/payments/` — đối soát: lọc `unmatched`/`partial`, đơn quá hạn, nút ghi nhận thanh toán tay (H9)
- [ ] `admin/src/pages/catalog/` — bảng sản phẩm + sync log + nút "sync ngay"
- [ ] `admin/src/pages/channels/` + `users/` — bật/tắt kênh, credential che, CRUD user (role `admin`)

Thêm route vào `admin/src/routes.tsx` và menu trong `components/app-shell.tsx`.

**Nền dùng chung đã có sẵn hết:** `components/data-table.tsx`, `pagination-bar.tsx`, `confirm-dialog.tsx`, `ui-primitives.tsx`, `app-shell.tsx`, `lib/api-client.ts`, `lib/query-keys.ts`, `lib/format.ts`. Phần frontend chủ yếu là **lắp**, không phải dựng mới.

---

## 4. Bẫy đã dính — đừng dính lại

Năm cái này **test tự động không bắt được**, phải mở trình duyệt thật mới thấy. Đã sửa hết ở P4a, nhưng viết trang mới thì nhớ:

1. **SSE dùng CRLF.** `sse-starlette` ngăn khung bằng `\r\n\r\n`. Tách khung bằng `"\n\n"` là **không khớp bao giờ** → không event nào chạy → chat trắng bóc. Đã có `tests/test_sse_wire_format.py` chốt ở mức **byte**. Đừng viết parser SSE mới; dùng lại `admin/src/lib/sse-client.ts`.
2. **Đường dẫn trong router phải tương đối với `basename`** (`/config`, không phải `/admin/config`). Ghi thừa `/admin` → `/admin/admin/config` → rơi catch-all → **trang trắng dưới sidebar trông vẫn bình thường**. Chỗ duy nhất ghi đầy đủ là `api-client.ts` vì nó `location.assign` cả trang.
3. **Đừng lấy baseline của form từ cache React Query.** Dùng `useDraftEditor` (trong `pages/config/use-config-draft.ts`) — giữ baseline trong state component. Lấy từ cache thì lưu xong form vẫn hiện giá trị cũ, người vận hành tưởng sửa hụt rồi sửa lại lần hai.
4. **Trình duyệt có gửi `Origin` cho POST cùng origin.** "Không có header = same-origin" là sai.
5. **File > 200 dòng là vi phạm quy tắc repo.** Router nào phình thì tách `_presenter.py` / `_schemas.py` ra (đã làm vậy cho conversation và reconciliation).

Thêm: **`data-table.tsx` cố ý KHÔNG có logic lọc.** Đổi sort thì gọi ngược lên để fetch lại với tham số `sort` mới. Bảng 5.000 dòng browser không được giữ quá 1 trang.

---

## 5. Việc treo — cần chủ repo quyết, KHÔNG tự làm

1. **Số tài khoản ngân hàng.** `payment.bank_code` và `payment.account_number` đang **RỖNG** trong config đang chạy → **khách thật không nhận được QR**. Code đã chứng minh chạy đúng (đơn `DH-N0AS1S8Y9Y` với số giả, đã reset). Cần: nạp số thật vào **draft**, rồi **chủ repo tự bấm Publish** — đây là field rủi ro cao (C4), cần admin duyệt.
2. **Chốt model LLM.** `gemini-3.7-flash` (163đ/lượt) trả **503 "high demand"** suốt buổi 2026-08-21. `gemini-3.1-flash-lite` chạy ổn, đo được 33–137đ/lượt. Đây là câu hỏi treo số 1 trong `plan.md`.
3. **Chưa có remote git.** 14 commit nằm local. Muốn push phải hỏi: account nào (`midomax-hoa` công ty / `nhonhoatran` cá nhân), tên repo, private hay public. **Không tự chọn.**
4. Chưa chốt đơn qua **chính widget** (mới qua Preview), vì widget đọc bản published — làm được ngay khi xong mục 1 + 2.
5. Khung chat Preview **chưa hiện ảnh QR** (widget thì có); nút "Chat mới" **chưa xoá transcript cũ**. Hai cái nhỏ, hợp với P4b.
6. Mới test Chromium. Firefox / Safari / Safari iOS chưa.
7. TTFT < 2s của P3 vẫn chưa đạt (đo 10,3s) — treo cho P7.

---

## 6. Cách chạy

```bash
# Hạ tầng: Postgres 5433 + Redis 6380 (docker desktop, CLI docker không có trong PATH)
.venv\Scripts\python.exe -m pytest -q          # tự tạo DB csai_test, chạy alembic, Redis giả
.venv\Scripts\python.exe -m ruff check src/ tests/

# Chạy thật (DB dev localhost:5433/csai)
$env:PYTHONPATH = "D:\MyProject\customer-service-ai"
.venv\Scripts\python.exe -m uvicorn src.app.main:app --host 127.0.0.1 --port 8000

cd admin  && npm run build    # → http://localhost:8000/admin
cd widget && npm run build    # → http://localhost:8000/widget/demo.html
```

**Lưu ý:** `DATABASE_URL` trong `.env` trỏ `localhost:5433/csai` (DB dev). Đừng tự truyền `DATABASE_URL` khác. Chat thật sẽ **tốn tiền LLM thật** và ghi vào DB dev.

**Test admin trên trình duyệt:** không có tài khoản QA sẵn (đã xoá sau khi test). Tạo tạm bằng script rồi xoá sau, **đừng dùng mật khẩu của chủ repo**.

---

## 7. Đề xuất thứ tự làm tiếp

1. API Người dùng (`user_router.py`) + test — mảnh backend cuối
2. Trang Hội thoại (P6 cần nhất)
3. Trang Đơn hàng + Đối soát (đóng nợ H9)
4. Trang Catalog + Kênh & User
5. Chạy tay trên trình duyệt như P4a đã làm — **đừng tin mỗi test tự động**
6. Cập nhật `plan.md`, `docs/project-changelog.md`, viết báo cáo phase

---

## Câu hỏi chưa giải quyết

- Nạp số tài khoản ngân hàng thật vào config: chờ chủ repo cung cấp.
- Chốt model `gemini-3.7-flash` hay `gemini-3.1-flash-lite`: chờ chủ repo.
- Push code lên GitHub account nào: chờ chủ repo.
