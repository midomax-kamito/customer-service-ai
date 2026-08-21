# Phase 04b (còn lại) — API Người dùng + 5 trang Admin

## Context Links

- Handoff: `plans/reports/handoff-260821-1404-phase-04b-continuation.md`
- Phase gốc: `phase-04-admin-portal-web-widget.md`
- Báo cáo P4a: `plans/reports/phase-04a-260821-1014-admin-portal-web-widget.md`

## Overview

- **Priority:** cao — P6 (vòng huấn luyện) chặn ở UI chấm điểm; H9 (đối soát tay) chặn ở trang Thanh toán.
- **Status:** done (2026-08-21). Báo cáo: `plans/reports/phase-04b-260821-1411-user-api-and-admin-pages.md`.
- **Mô tả:** hoàn tất mảnh backend cuối (quản lý người dùng) và toàn bộ 5 trang admin còn thiếu.

## Key Insights

- Backend cho hội thoại / đơn hàng / đối soát / catalog / kênh **đã có đủ**. Phần frontend chủ yếu là **lắp** vào nền dùng chung (`data-table`, `pagination-bar`, `confirm-dialog`, `ui-primitives`, `api-client`, `query-keys`).
- Năm bẫy trình duyệt ở mục 4 của handoff test tự động không bắt được. Bắt buộc chạy tay trên trình duyệt trước khi coi là xong.
- Đường dẫn route phải **tương đối với basename** (`/orders`, không phải `/admin/orders`).
- `DataTable` cố ý không lọc/sort phía client — mọi thay đổi sort/page là một request mới.

## Requirements

### Chức năng

1. **API Người dùng** (`admin` only): list (phân trang + tìm kiếm), tạo, sửa (tên/role/trạng thái), admin đặt lại mật khẩu, người dùng tự đổi mật khẩu.
2. **Trang Hội thoại**: list có lọc (kênh, trạng thái, khoảng ngày, sandbox) + tìm theo tên/SĐT; detail hiện transcript đủ, tool call, token, latency; nút 👍/👎 + ghi chú; nút chuyển tay (handoff).
3. **Trang Đơn hàng**: list có lọc trạng thái / trạng thái đẩy / đơn thử / quá hạn; detail có line item; nút đẩy lại Haravan (chỉ khi `failed`/`pending`).
4. **Trang Đối soát thanh toán**: list giao dịch, lọc `unmatched`/`partial`; detail (`raw_payload` chỉ admin thấy); nút ghi nhận thanh toán tay (H9).
5. **Trang Catalog**: bảng sản phẩm + nhật ký đồng bộ + nút "Đồng bộ ngay" và "Embed lại" (admin).
6. **Trang Kênh & Người dùng**: bật/tắt kênh, sửa credential (che, chỉ hiện 4 ký tự cuối), CRUD người dùng (admin).

### Phi chức năng

- Mỗi file code < 200 dòng; router phình thì tách `_schemas.py` / `_presenter.py`.
- Phân trang / lọc / sort **luôn ở server**.
- Menu ẩn mục admin-only là tiện nghi, **không phải kiểm soát** — backend vẫn kiểm `RequireAdmin`.

## Architecture

```
src/admin_api/user_router.py     - /api/admin/users (RequireAdmin)
src/admin_api/user_schemas.py    - UserCreate/UserUpdate/PasswordReset/UserPage
src/auth/router.py               - them POST /api/admin/auth/change-password (tu doi)
src/app/router.py                - mount user_router

admin/src/pages/conversations/   conversations-page.tsx, conversation-detail.tsx,
                                 conversation-columns.tsx, message-rating.tsx
admin/src/pages/orders/          orders-page.tsx, order-detail.tsx, order-columns.tsx
admin/src/pages/payments/        payments-page.tsx, manual-record-dialog.tsx,
                                 transaction-columns.tsx
admin/src/pages/catalog/         catalog-page.tsx, product-columns.tsx, sync-log-panel.tsx
admin/src/pages/channels/        channels-page.tsx, channel-editor.tsx
admin/src/pages/users/           users-page.tsx, user-editor.tsx
admin/src/routes.tsx             - them 6 route
admin/src/components/app-shell.tsx - them muc menu
admin/src/lib/types.ts           - kieu tra ve khop schema Pydantic
admin/src/lib/query-keys.ts      - key + scope moi
```

### Ràng buộc nghiệp vụ của API Người dùng

- **Không tự hạ quyền / tự khoá chính mình** → tránh khoá cứng ngoài cửa.
- **Không hạ quyền / khoá admin cuối cùng còn hoạt động.**
- **Không xoá hẳn người dùng** — chỉ `is_active = false`. Đánh giá (`rated_by`) và nhật ký còn trỏ tới.
- **Đổi mật khẩu / hạ quyền / khoá → thu hồi toàn bộ phiên** của người đó ngay.
- Tự đổi mật khẩu **phải nhập mật khẩu hiện tại**; admin đặt lại thì không cần.
- Độ dài mật khẩu tối thiểu lấy theo nguồn cấu hình đang có, không fix cứng trong router.

## Related Code Files

**Tạo mới:** `src/admin_api/user_router.py`, `src/admin_api/user_schemas.py`, `tests/test_user_router.py`, và các thư mục trang dưới `admin/src/pages/`.

**Sửa:** `src/app/router.py`, `src/auth/router.py`, `src/auth/schemas.py`, `src/auth/service.py` (thu hồi phiên theo user), `admin/src/routes.tsx`, `admin/src/components/app-shell.tsx`, `admin/src/lib/types.ts`, `admin/src/lib/query-keys.ts`.

**Xoá:** không có.

## Implementation Steps

1. `user_schemas.py` + `user_router.py`; thêm `revoke_user_sessions()` vào `src/auth/service.py`; mount vào `src/app/router.py`.
2. `POST /api/admin/auth/change-password` trong auth router (mọi role, cần mật khẩu hiện tại).
3. `tests/test_user_router.py`: chặn editor, chặn tự hạ quyền, chặn hạ admin cuối, trùng email → 409, đổi mật khẩu thu hồi phiên, tự đổi sai mật khẩu cũ → 401.
4. Bổ sung kiểu + query key phía frontend.
5. Trang Hội thoại (list + detail + chấm điểm + handoff).
6. Trang Đơn hàng + Đối soát.
7. Trang Catalog.
8. Trang Kênh + Người dùng.
9. Thêm route + menu.
10. `ruff check` + `pytest` + `npm run build` (admin).
11. Chạy tay trên trình duyệt: đăng nhập, đi hết 6 trang, thử chấm điểm / handoff / đẩy lại / ghi nhận tay, kiểm cả role `editor`.
12. Cập nhật `plan.md`, `docs/project-changelog.md`, viết báo cáo phase.

## Todo List

- [x] 1. Backend API Người dùng + thu hồi phiên
- [x] 2. Tự đổi mật khẩu
- [x] 3. Test backend
- [x] 4. Kiểu + query key frontend
- [x] 5. Trang Hội thoại
- [x] 6. Trang Đơn hàng + Đối soát
- [x] 7. Trang Catalog
- [x] 8. Trang Kênh + Người dùng
- [x] 9. Route + menu
- [x] 10. Lint + test + build
- [x] 11. Kiểm tay trên trình duyệt
- [x] 12. Đồng bộ tài liệu + báo cáo

## Success Criteria

- `ruff check src/ tests/` sạch, `pytest -q` EXIT=0, `npm run build` trong `admin/` thành công.
- Sáu trang mở được từ menu, không trang trắng, không lỗi console.
- Chấm điểm một tin nhắn assistant rồi tải lại trang vẫn thấy điểm (đã ghi DB).
- Tài khoản `editor` không thấy và không gọi được API admin-only (kiểm bằng request trực tiếp, không chỉ bằng UI).

## Risk Assessment

| Rủi ro | Giảm thiểu |
|---|---|
| Tự khoá hết admin | Chặn ở server: không tự hạ quyền, không hạ admin cuối |
| Đẩy lại đơn đã `pushed` → nhân đôi đơn bên shop | Backend đã chặn; UI ẩn nút khi khác `failed`/`pending` |
| `raw_payload` lộ số tài khoản người trả | Chỉ admin, không bao giờ nằm trong list response (đã có) |
| Route ghi thừa `/admin` → trang trắng | Route tương đối với basename; kiểm tay từng mục menu |
| File phình > 200 dòng | Tách columns / editor / dialog thành file riêng ngay từ đầu |

## Security Considerations

- Mọi endpoint người dùng dùng `RequireAdmin`; tự đổi mật khẩu dùng `CurrentUser`.
- Mật khẩu băm qua `src/core/password.py`, không bao giờ trả về hash.
- Đổi mật khẩu / khoá tài khoản thu hồi phiên server-side ngay.
- Không log mật khẩu, không log `raw_payload`.

## Next Steps

- Mở khoá P6 (vòng huấn luyện) sau khi có UI chấm điểm.
- Việc treo cần chủ repo quyết (số tài khoản ngân hàng, chốt model LLM, remote git) giữ nguyên — không tự làm.
