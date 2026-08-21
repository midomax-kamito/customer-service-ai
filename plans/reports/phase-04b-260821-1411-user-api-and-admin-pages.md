# Phase 04b (phần còn lại) — API Người dùng + 6 trang Admin

**Ngày:** 2026-08-21 · **Branch:** `main` (local, chưa có remote) · **Trạng thái:** done

Tiếp nối `handoff-260821-1404-phase-04b-continuation.md`. Phần backend hội thoại và
đối soát đã có từ trước; báo cáo này ghi phần còn lại.

---

## 1. Đã làm

### Backend — quản lý người dùng

| Endpoint | Quyền | Ghi chú |
|---|---|---|
| `GET /api/admin/users` | admin | phân trang server-side, tìm theo email + họ tên |
| `POST /api/admin/users` | admin | email chuẩn hoá lowercase, trùng → 409 |
| `PUT /api/admin/users/{id}` | admin | sửa họ tên / vai trò / trạng thái |
| `POST /api/admin/users/{id}/password` | admin | đặt lại mật khẩu cho người khác |
| `POST /api/admin/auth/change-password` | mọi vai trò | tự đổi, phải nhập mật khẩu hiện tại |

**Không có endpoint xoá.** `message.rated_by` và nhật ký thao tác còn trỏ tới tài khoản;
`is_active = false` đã chặn mọi lần đăng nhập và thu hồi mọi phiên, tức là đạt đúng hiệu
quả an toàn của việc xoá mà không cắt lìa lịch sử.

**Ba luật cứng hoá ở server (đừng nới ra):**

1. **Không tự hạ quyền / tự khoá chính mình.** Một cú nhấp không được phép lấy đi đường
   quay lại của chính người vừa nhấp.
2. **Quản trị viên hoạt động cuối cùng là bất khả xâm phạm** — từ chối hẳn, không phải
   cảnh báo. Workspace không còn admin nào thì không tự tạo lại được, phải vào thẳng DB.
3. **Đổi vai trò / khoá / đổi mật khẩu → thu hồi phiên ngay trong cùng transaction.**
   Kể cả khi *nâng* quyền: quyền mới đi kèm một lần đăng nhập lại, không hiện ra giữa
   phiên đang mở.

Ngoại lệ duy nhất: tự đổi mật khẩu giữ lại đúng phiên đang thao tác
(`revoke_all_for_user(..., keep_token=...)`). Đá người ta về màn hình đăng nhập như phần
thưởng cho việc tự xoay mật khẩu là cách dạy người ta đừng xoay nữa.

**Không fix cứng:** độ dài mật khẩu tối thiểu nằm ở `limits.admin_password_min_length`
(mặc định 10, trần 72 vì bcrypt cắt sau 72 byte). Siết chính sách không cần deploy lại.

### Backend — bootstrap múi giờ

`GET /api/admin/auth/me` trả thêm `timezone` (từ `general.timezone`). Trước đó chỉ
dashboard biết múi giờ workspace; sáu trang mới đều hiển thị thời gian, và nếu không có
nguồn chung thì mỗi trang sẽ âm thầm rơi về giờ máy người xem — trái M23. Một request
lúc khởi động, dùng chung cho cả SPA.

### Frontend — 6 trang

| Trang | Đường dẫn | Điểm chính |
|---|---|---|
| Hội thoại | `/conversations` | transcript đủ + tool call/token/latency, 👍/👎 + ghi chú, chuyển người thật |
| Đơn hàng | `/orders` | lọc trạng thái / đẩy Haravan / quá hạn / đơn thử, chi tiết + line item, đẩy lại |
| Đối soát | `/payments` | lọc chưa khớp / thiếu tiền, `raw_payload` chỉ admin, ghi nhận thanh toán tay (H9) |
| Sản phẩm | `/catalog` | bảng sản phẩm + nhật ký đồng bộ (tự làm mới khi đang chạy), đồng bộ / embed |
| Kênh | `/channels` | bật tắt một nhấp, sửa credential (chỉ hiện 4 ký tự cuối) |
| Người dùng | `/users` | CRUD, chỉ `admin` |

**Nền dùng chung thêm mới:** `components/detail-drawer.tsx`, `components/filter-controls.tsx`,
`lib/use-list-state.ts`, `lib/use-session.ts`, `lib/status-labels.ts`.

Drawer thay vì route riêng cho phần chi tiết: người vận hành đang *xử lý một danh sách*
— đối soát tiền, đọc transcript — và mất trang / bộ lọc / vị trí cuộn ở mỗi dòng là thứ
làm việc đó chậm lại.

---

## 2. Bug tìm được khi chạy trình duyệt thật

**DB dev còn nợ migration 0004.** Mở transcript → 500,
`column message.rating does not exist`. Bộ test tự chạy alembic trên DB test nên xanh
tuyệt đối; DB dev đứng ở `0003`.

Đã xử: `alembic upgrade head` trên `localhost:5433/csai` (đã xin xác nhận trước khi chạy).
Migration 0004 chỉ THÊM 4 cột nullable, không đụng dữ liệu cũ.

**Bài học — thêm vào danh sách bẫy của handoff:** thêm migration xong thì phải nâng cả
DB dev. "Test xanh" không nói gì về schema của DB đang chạy.

---

## 3. Kiểm chứng

**Tự động:** `ruff check src/ tests/` sạch · `pytest -q` 419 test PASS (thêm 16 test mới)
· `npm run build` trong `admin/` thành công.

**Tay, trên Chromium, với dữ liệu thật của DB dev:**

| Kiểm | Kết quả |
|---|---|
| Sáu mục menu mở đúng trang, không trang trắng | đạt — đường dẫn tương đối với basename, không dính `/admin` thừa |
| Danh sách hội thoại | 3 hội thoại thật, lọc + phân trang server-side chạy |
| Transcript + chấm 👎 | ghi vào DB: `message 75`, `rating=-1`, `rated_by=6`, có `rated_at` |
| `rated_by` SET NULL | xoá tài khoản người chấm → đánh giá `-1` còn nguyên, `rated_by` thành NULL |
| Sản phẩm | 74 sản phẩm thật, 4 trang, nhật ký đồng bộ hiện đủ số liệu |
| Đối soát, Kênh, Người dùng | render đúng, dòng của chính mình không có nút "Khoá" |
| Vai trò `editor` | menu ẩn "Người dùng"; gõ thẳng URL → API trả **403**, banner "Chức năng này cần quyền admin"; nút ghi nhận thanh toán tay bị ẩn |

Tài khoản QA tạm đã xoá sau khi kiểm; điểm chấm thử cũng đã xoá khỏi DB dev.

**Chưa kiểm:** đẩy lại Haravan và ghi nhận thanh toán tay chưa bấm thật — DB dev không có
đơn nào ở trạng thái `failed`/`pending` và không có giao dịch thanh toán nào. Hai nút này
mới chỉ được xác nhận ở tầng API bằng test tự động.

---

## 4. Còn treo — cần chủ repo quyết

Không đổi so với handoff trước, **không tự làm**:

1. **Số tài khoản ngân hàng** `payment.bank_code` / `payment.account_number` vẫn RỖNG →
   khách thật chưa nhận được QR. Cần nạp vào draft rồi chủ repo tự bấm Publish (C4).
2. **Chốt model LLM**: `gemini-3.7-flash` (163đ/lượt, đang trả 503) hay
   `gemini-3.1-flash-lite` (33–137đ/lượt, chạy ổn).
3. **Chưa có remote git** — nay là 14 commit cũ + phần việc này, vẫn nằm local. Cần chốt
   account (`midomax-hoa` hay `nhonhoatran`), tên repo, private/public.
4. Chốt đơn qua chính widget (mới qua Preview) — làm được ngay sau mục 1 + 2.
5. Khung chat Preview chưa hiện ảnh QR; nút "Chat mới" chưa xoá transcript cũ.
6. Mới test Chromium; Firefox / Safari / Safari iOS chưa.
7. TTFT < 2s của P3 chưa đạt (đo 10,3s) — treo cho P7.

---

## 5. Tiếp theo

P4b đóng lại. **P6 (vòng huấn luyện) hết bị chặn** — UI chấm điểm đã chạy và ghi đúng
`rating` / `rating_note` / `rated_by` / `rated_at`; `corrected_content` vẫn để P6 thêm.

P5 (Meta) mở khoá về mặt code nhưng nghiệm thu cần Meta app + dev mode 25 tester +
HTTPS công khai — phần vận hành đó chưa xong.

---

## Câu hỏi chưa giải quyết

- Ba việc treo ở mục 4.1–4.3 (số tài khoản, model LLM, remote git) vẫn chờ quyết định.
- Có cần nút "bỏ chấm điểm" (đưa `rating` về NULL) trên UI không? Hiện chỉ đổi được
  👍 ↔ 👎, không gỡ hẳn được. Chưa rõ P6 có cần thao tác đó không.
