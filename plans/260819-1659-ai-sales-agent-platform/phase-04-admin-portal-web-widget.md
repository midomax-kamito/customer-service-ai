# Phase 04 — Admin portal + web widget

## Context Links

- Phase trước: `phase-01-...md` (auth, config engine), `phase-02-...md` (catalog, KB), `phase-03-...md` (orchestrator, SSE contract, `llm_usage`)
- Thiết kế: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (§2.6 chọn React SPA, §7 draft→preview→publish, §11 success metrics)
- Research: `research/researcher-01-python-stack-report.md` §5 (sse-starlette; **không dùng chung với GZipMiddleware**)
- Quy tắc: `.claude/rules/development-rules.md` (mục "Search / list / grid — ưu tiên render server-side")

## Overview

- **Priority:** P1
- **Status:** Track A done (2026-08-21); **Track B done (2026-08-21)**. Báo cáo Track B: `plans/reports/phase-04b-260821-1411-user-api-and-admin-pages.md` (chi tiết phần còn lại ở `phase-04b-remaining-user-api-and-admin-pages.md`)
- **Effort:** 40h (~5 ngày công)
- **Mô tả:** Giao diện vận hành (React + Vite SPA) để cấu hình agent, xem trước ngay bằng chat thật chạy trên bản draft, quản lý kho kiến thức, theo dõi token/chi phí, hội thoại và đơn hàng. Song song: widget chat nhúng được vào website (1 file JS + SSE) — kênh khách thật đầu tiên.

### Nợ kỹ thuật đóng ở phase này (brainstorm §6)

| Nợ | Cách đóng ở P4 |
|---|---|
| Prompt/quy tắc chỉ sửa được bằng deploy | Editor config có diff, preview, publish, rollback — thao tác bằng UI |
| Không nhìn thấy chi phí | Dashboard token/chi phí theo ngày/kênh/mục đích, đọc từ `llm_usage` + `channel_daily_usage` |
| Đối soát thanh toán thủ công mù | Màn `payment_transaction` lọc theo `unmatched`/`partial` để đối soát |
| Sync thủ công bằng script | Nút "sync ngay" + lịch sử `sync_log` trên UI |
| History từ client | Widget chỉ gửi tin mới nhất + session token có ký; lịch sử server giữ |

## Key Insights

- **SPA là ngoại lệ có chủ đích** với quy tắc "ưu tiên render server-side": đây là tool nội bộ cần preview chat streaming song song với form config. **Bù lại: lọc/sắp xếp/phân trang vẫn làm ở server** qua API (`page`, `size`, `sort`, `q`, filter) — cấm tải hết dữ liệu về rồi lọc bằng JS.
- **Preview phải chạy đúng pipeline production**, chỉ khác ở chỗ đọc config từ **draft version**. Không được viết một đường xử lý riêng cho preview — đó là cách bảo đảm "thấy gì được nấy" (`config_version_id` truyền vào orchestrator P3).
- **Widget là bề mặt công khai duy nhất ở phase này** ⇒ phải có phiên ký HMAC, rate limit, CORS theo danh sách domain trong config, giới hạn độ dài tin nhắn. Không nhận history từ client.
- **SSE không đi cùng nén gzip** (researcher-01 §5) — cấu hình Caddy + FastAPI để loại trừ route stream.
- **Chi phí hiển thị bằng VND** quy đổi từ `config.pricing.usd_to_vnd` — không viết cứng tỷ giá ở frontend; frontend chỉ hiển thị số backend trả về.
- Giao diện tiếng Việt, không xưng hô cá nhân; thuật ngữ giữ nguyên tiếng Anh khi đã quen (draft, publish, rollback).

## Requirements

### Functional

**Admin SPA**

1. Đăng nhập/đăng xuất bằng cookie phiên (P1); hết phiên → điều hướng về trang login.
2. **Dashboard**: token in/out, chi phí VND theo ngày (chọn khoảng), tách theo kênh và theo `purpose`; số hội thoại, số đơn, tỷ lệ handoff.
3. **Config editor**: form theo từng nhóm (`persona`, `llm`, `rag`, `token_saving`, `budget`, `orders`, `payment`, `handoff`, `sync`, `limits`) + chế độ JSON thô cho người thạo; nút Lưu draft / Publish / Rollback; xem diff draft vs published; danh sách version có phân trang.
4. **Preview chat**: khung chat streaming chạy trên draft đang mở; hiển thị tool đã gọi, số token và chi phí ước tính của lượt.
5. **Knowledge base**: tạo/sửa/xoá document (dán text hoặc upload file text), xem trạng thái embed, nút re-embed, cảnh báo chi phí ước tính trước khi re-embed toàn bộ.
6. **Catalog**: danh sách sản phẩm (tìm theo tên/SKU, lọc `is_active`, sắp xếp), chi tiết biến thể + tồn, lịch sử `sync_log`, nút "sync ngay".
7. **Hội thoại**: danh sách (lọc theo kênh/trạng thái/khoảng thời gian), chi tiết hiển thị toàn bộ lượt + tool call; nút chuyển handoff thủ công; nút chấm điểm từng câu bot (👍/👎 + ghi chú) — **API chấm điểm dùng cột `message.rating` đã có từ P1**, phần "dạy lại" đầy đủ ở P6.
8. **Đơn hàng**: danh sách + chi tiết + trạng thái đẩy Haravan + nút thử đẩy lại; màn đối soát `payment_transaction` (lọc `unmatched`/`partial`).
9. **Kênh & người dùng**: bật/tắt kênh, nhập credential (ghi vào cột đã mã hoá, hiển thị lại dạng che), quản lý user + role (chỉ `admin`).

**Web widget**

10. 1 file JS nhúng bằng `<script src=".../widget.js" data-workspace="..." data-channel="web">`; tự tạo bong bóng chat + khung chat, không phụ thuộc framework của trang chủ.
11. `POST /api/widget/session` → tạo/khôi phục `conversation` cho kênh web, trả session token có ký (HMAC, TTL từ config) + lịch sử **do server trả** (giới hạn n lượt gần nhất).
12. `POST /api/widget/messages` gửi 1 tin → trả `message_id`; `GET /api/widget/stream?...` SSE nhận token phản hồi (event `token`, `tool`, `done`, `error` — thống nhất với P3).
13. Khi hội thoại chuyển handoff: widget hiện form xin số điện thoại để CSKH gọi lại (theo `config.handoff.web_widget_ask_phone`), lưu vào `conversation.customer_phone`.
14. Widget hiển thị QR thanh toán (ảnh) và mã đơn khi tool trả về.

### Non-functional

- Widget bundle gzip < 40KB, không kéo thư viện nặng; hoạt động trên Chrome/Safari/Firefox bản hiện hành và Safari iOS.
- Admin: mọi bảng phân trang server-side, mặc định 20 dòng; API list p95 < 300ms.
- Không đưa secret vào bundle frontend; widget chỉ biết `workspace`/`channel` công khai.
- Frontend không chứa giá trị nghiệp vụ (ngưỡng, tỷ giá, mẫu câu) — tất cả lấy từ API.
- Component React < 200 dòng/file; tách theo trang/feature.

## Architecture

### Cây thư mục thêm mới

```
admin/                          # React 19 + Vite + TypeScript
├─ index.html  vite.config.ts  package.json  tsconfig.json
└─ src/
   ├─ main.tsx  app.tsx  routes.tsx
   ├─ lib/{api-client.ts,query-keys.ts,format-vnd.ts,format-datetime.ts,sse-client.ts}
   ├─ components/{data-table.tsx,pagination-bar.tsx,json-editor.tsx,diff-view.tsx,
   │              chat-panel.tsx,confirm-dialog.tsx,app-shell.tsx}
   └─ pages/{login,dashboard,config,preview,knowledge-base,catalog,
             conversations,orders,payments,channels,users}/*.tsx
widget/
├─ package.json  vite.config.ts        # build IIFE 1 file, không code-splitting
└─ src/{index.ts,ui.ts,sse.ts,storage.ts,styles.css.ts}
src/admin_static.py                     # phục vụ file build (dev: Vite proxy; prod: Caddy)
```

### Luồng — sửa config và xem trước

```
Admin mở trang Config
  GET /api/admin/config/versions?status=draft            → draft hiện có (hoặc tạo mới từ published)
  PUT /api/admin/config/versions/{id}                     → lưu draft (validate Pydantic, 422 chỉ rõ field sai)
  GET /api/admin/config/versions/{id}/diff?against=published → danh sách {path, old, new}
Preview:
  POST /api/admin/preview/conversations                   → tạo conversation tạm (channel_type='preview', không tính vào KPI khách thật)
  POST /api/internal/chat {conversation_id, text, config_version_id=<draft>}  → SSE
  → orchestrator P3 chạy y hệt production, chỉ khác nguồn config
Publish:
  POST /api/admin/config/versions/{id}/publish            → khách thật nhận config mới ngay (cache invalidate P1)
```

### Luồng — widget

```
Trang khách  →  widget.js
  1. POST /api/widget/session {workspace, channel_key}   → {session_token (HMAC, TTL), conversation_id, history[]}
     - session_token lưu localStorage; khách quay lại trong TTL thì nối tiếp hội thoại cũ
  2. POST /api/widget/messages  (header: session_token, body: {text})  → {message_id}
     - server validate token, rate limit theo IP + theo conversation, cắt độ dài theo config.limits.max_message_chars
     - ghi message(role=user) rồi enqueue xử lý
  3. GET /api/widget/stream?message_id=...   (SSE)
     - event token / tool / done / error;  ping giữ kết nối
  4. status=handoff_* → widget hiện form xin SĐT → POST /api/widget/contact
```

### Hợp đồng API admin dùng chung

- Query: `page` (1-based), `size` (max 100), `sort` (`field:asc|desc`), `q`, các filter theo trang.
- Response: `{ items: [...], total, page, size }`. Frontend **không** tự lọc/sắp xếp lại.

## Related Code Files

**Tạo mới (backend):**

- `src/admin_api/dashboard_router.py` (tổng hợp usage theo ngày/kênh/purpose — dùng SQL group by, không tính ở Python)
- `src/admin_api/conversation_router.py` (list/detail/rating/handoff thủ công)
- `src/admin_api/order_router.py`, `src/admin_api/payment_router.py` (đối soát, đẩy lại Haravan)
- `src/admin_api/preview_router.py` (tạo conversation preview + xoá dọn)
- `src/catalog/kb_router.py` (CRUD document + re-embed + ước tính chi phí)
- `src/channels/web/widget_router.py`, `src/channels/web/session_token.py` (ký/verify HMAC), `src/channels/web/widget_service.py`
- `src/admin_static.py`
- `tests/test_widget_session.py`, `tests/test_widget_flow.py`, `tests/test_admin_pagination.py`, `tests/test_dashboard_aggregation.py`, `tests/test_kb_router.py`

**Tạo mới (frontend):** toàn bộ `admin/**` và `widget/**` như cây thư mục trên.

**Sửa:** `src/app/main.py` (mount router mới, CORS cho widget theo `config.limits.widget_allowed_origins`, loại route SSE khỏi gzip), `src/config/defaults.py` (thêm `limits.widget_allowed_origins`, `limits.widget_session_ttl_minutes`, `handoff.web_widget_ask_phone`), `docker/Caddyfile` (phục vụ static admin + widget, tắt nén cho `/api/widget/stream` và `/api/internal/chat`), `docker-compose.yml` (service build frontend hoặc bước build trong Dockerfile), `README.md`.

**Xoá:** không có.

## Implementation Steps

1. Khởi tạo `admin/` bằng Vite + React + TypeScript; thêm router (react-router), data layer (TanStack Query hoặc fetch wrapper tự viết — chọn 1, ghi lý do vào README), không thêm UI kit nặng.
2. `admin/src/lib/api-client.ts`: fetch wrapper luôn `credentials: 'include'`, xử lý 401 → chuyển trang login, chuẩn hoá lỗi `{error:{code,message}}`. `format-vnd.ts`/`format-datetime.ts`: hiển thị theo timezone workspace (lấy từ API `/me`), không tự đoán tỷ giá/định dạng.
3. `components/data-table.tsx` + `pagination-bar.tsx`: nhận `items/total/page/size` và callback đổi `page|size|sort|q`; **không** có logic lọc client. Dùng lại cho mọi bảng.
4. Trang Login + `app-shell.tsx` (menu theo role: `editor` không thấy mục Users).
5. Backend `dashboard_router.py`: `GET /api/admin/dashboard/usage?from&to&group_by=day|channel|purpose` — tổng hợp bằng SQL (`date_trunc` theo timezone workspace) trên `llm_usage`/`channel_daily_usage`; `GET /api/admin/dashboard/summary` (số hội thoại, đơn, doanh số, tỷ lệ handoff). Trang Dashboard vẽ biểu đồ đường + bảng.
6. Trang Config: form nhóm theo section, mỗi field có mô tả ngắn + giá trị mặc định; validate phía server là nguồn sự thật (hiển thị lỗi 422 theo `path`). Nút "Tạo draft từ bản đang chạy" nếu chưa có draft.
7. `components/diff-view.tsx`: hiển thị danh sách `{path, old, new}` từ API diff (P1), làm nổi các thay đổi rủi ro cao (`llm.model`, `pricing.*`, `orders.push_to_haravan`, `payment.account_number`) — cần xác nhận thêm 1 bước khi publish.
8. Backend `preview_router.py`: tạo `conversation` với `channel_type='preview'`, gắn `config_version_id` = draft; API xoá hội thoại preview cũ (dọn định kỳ bằng cron để không lẫn vào thống kê).
9. `components/chat-panel.tsx` + `lib/sse-client.ts`: kết nối SSE tới `/api/internal/chat`, render token dần, hiển thị badge tool đã gọi, cuối lượt hiện token + chi phí ước tính (số do backend trả).
10. Trang Preview ghép: cột trái form config draft, cột phải chat panel; sửa → lưu draft → chat lại thấy hiệu lực ngay (không cần publish).
11. `kb_router.py` + trang Knowledge base: CRUD document, upload file text (giới hạn kích thước, chỉ nhận `text/plain`, `text/markdown`, `text/csv`), hiển thị số chunk + trạng thái embed; nút re-embed hiển thị **ước tính token và chi phí VND trước khi chạy** (dùng `config.pricing`), có bước xác nhận.
12. Trang Catalog: bảng sản phẩm (server-side), chi tiết biến thể/tồn, bảng `sync_log`, nút "sync ngay" (disable trong khi đang chạy, poll trạng thái).
13. `conversation_router.py` + trang Hội thoại: list có filter kênh/trạng thái/ngày; detail render theo thứ tự thời gian, phân biệt `user|assistant|tool|note`; `POST /messages/{id}/rating {rating, note}`; `POST /conversations/{id}/handoff` (chuyển tay).
14. `order_router.py` + `payment_router.py` + trang Đơn hàng/Đối soát: list + detail, hiển thị `haravan_push_status` + nút đẩy lại (enqueue task P3), bảng `payment_transaction` lọc theo trạng thái, hiển thị `raw_payload` chỉ cho role `admin`.
15. Trang Kênh + Người dùng: bật/tắt kênh, nhập credential (POST plaintext qua HTTPS, server mã hoá; GET chỉ trả 4 ký tự cuối), CRUD user + đổi mật khẩu (role `admin`).
16. Widget backend: `session_token.py` ký payload `{conversation_id, channel_id, exp}` bằng HMAC-SHA256 với `APP_SECRET_KEY`, verify hằng thời gian; `widget_router.py` 4 endpoint (`session`, `messages`, `stream`, `contact`) đều có rate limit riêng và giới hạn độ dài body.
17. Widget frontend `widget/src/index.ts`: build IIFE 1 file, style inject bằng CSS-in-JS đơn giản có tiền tố class (`csai-`) để không đụng CSS trang chủ; giao diện: bong bóng, khung chat, ô nhập, khu hiển thị QR/mã đơn, form SĐT khi handoff. Lưu session token vào `localStorage`, hết hạn thì xin phiên mới.
18. CORS + bảo mật widget: chỉ cho phép origin trong `config.limits.widget_allowed_origins`; endpoint widget không dùng cookie phiên admin; header `X-Frame-Options` không áp cho script nhúng nhưng áp cho trang admin.
19. Build & deploy: `admin` build ra `admin/dist`, `widget` build ra `widget/dist/widget.js`; Caddy phục vụ static + proxy `/api`; **tắt nén cho route SSE**. Bổ sung bước build frontend vào Dockerfile (multi-stage) để `docker compose up` ở prod có sẵn UI.
20. Tests backend (widget session hợp lệ/hết hạn/giả mạo, phân trang + sort injection, tổng hợp dashboard đúng số, KB upload sai định dạng bị chặn) + kiểm thử thủ công widget trên 1 trang HTML mẫu (`widget/demo.html`).
21. Dọn dẹp: cron xoá hội thoại preview quá n ngày (`config.limits.preview_retention_days`).

> **Track B ghi chú (2026-08-21):** cột `message.rating` KHÔNG có sẵn từ P1 như Req 7 ghi —
> red-team M21 đã dời sang migration P6. Đã thêm ở **migration 0004** ngay lúc bắt đầu dùng
> thật, đúng tinh thần M21; `corrected_content` vẫn để P6.
>
> **Track A hoàn tất 2026-08-21.** Mục 20 làm phần test backend (43 test tự động);
> phần kiểm thử thủ công widget trên trình duyệt thật vẫn chưa chạy — xem "Còn treo"
> trong báo cáo `plans/reports/phase-04a-260821-1014-admin-portal-web-widget.md`.
>
> **Track B hoàn tất 2026-08-21.** Mục 12–15 xong, đã kiểm tay trên Chromium với dữ
> liệu thật (cả vai trò `editor`). Req 9 chốt tách **hai trang riêng** `/channels` và
> `/users` thay vì một trang gộp: mỗi file giữ dưới 200 dòng và hai mối quan tâm không
> trộn vào nhau. Chưa bấm thật được nút đẩy lại Haravan và ghi nhận thanh toán tay —
> DB dev không có đơn `failed`/`pending` nào và không có giao dịch nào; hai nút đó mới
> chỉ verify ở tầng API bằng test tự động.

## Todo List

- [x] 1. Khởi tạo Vite + React + router + data layer
- [x] 2. `api-client` + format VND/datetime theo timezone workspace
- [x] 3. `data-table` + `pagination-bar` dùng chung (server-side)
- [x] 4. Login + app shell phân quyền menu
- [x] 5. API dashboard (SQL group by) + trang Dashboard
- [x] 6. Trang Config (form theo section + JSON thô)
- [x] 7. Diff view + cảnh báo field rủi ro cao khi publish
- [x] 8. API preview conversation
- [x] 9. `chat-panel` + `sse-client` (event token/tool/done/error)
- [x] 10. Trang Preview (config draft + chat song song)
- [x] 11. KB router + trang Knowledge base (upload, re-embed, ước tính chi phí)
- [x] 12. Trang Catalog + sync log + nút sync ngay
- [x] 13. API Hội thoại + trang React (transcript, 👍/👎 kèm ghi chú, chuyển tay)
- [x] 14. API + trang Đơn hàng và Đối soát (H9: cờ quá hạn, lọc unmatched/partial, đẩy lại Haravan, ghi nhận thanh toán tay, raw_payload chỉ admin)
- [x] 15. Trang Kênh + trang Người dùng (tách riêng); API user mới viết ở `src/admin_api/user_router.py`, chỉ `admin`
- [x] 16. Widget backend: session token HMAC + 4 endpoint + rate limit
- [x] 17. Widget frontend 1 file IIFE (chat, QR, form SĐT)
- [x] 18. CORS theo config + rà bảo mật bề mặt public
- [x] 19. Build pipeline (Vite → Caddy) + tắt nén cho SSE
- [~] 20. Tests backend xong (43 test); kiểm thử thủ công widget trên trình duyệt thật chưa chạy
- [x] 21. Cron dọn hội thoại preview

## Success Criteria

- Sửa `persona.system_prompt` trong draft → chat ở khung Preview **thấy hành vi mới ngay**, khách thật (widget) **vẫn** nhận bản published. Publish xong widget đổi theo trong ≤ 1s.
- Rollback từ UI → bot quay về hành vi version trước, lịch sử version vẫn đủ.
- Dashboard: tổng chi phí VND trong khoảng ngày khớp với tổng `llm_usage` truy vấn tay bằng SQL (sai lệch 0).
- Bảng bất kỳ với 5.000 dòng: đổi trang/sắp xếp/tìm kiếm đều gửi request mới; DevTools cho thấy payload chỉ chứa số dòng của trang (không tải hết).
- Nhúng `widget.js` vào `demo.html` → chat được, chốt được 1 đơn, thấy QR, mô phỏng webhook → widget hiển thị đã thanh toán (hoặc khách hỏi lại thì bot báo đã nhận).
- Sửa session token bằng tay → server trả 401; token hết hạn → widget tự xin phiên mới, không mất hội thoại.
- Bắn quá ngưỡng tin nhắn/phút từ 1 IP → 429, widget hiển thị thông báo lịch sự.
- Upload file KB không phải text → bị từ chối kèm lý do; re-embed toàn bộ hiển thị ước tính chi phí trước khi chạy.
- `grep -rn` trong `admin/src` và `widget/src`: không có URL bí mật, không có tỷ giá, không có ngưỡng nghiệp vụ.

### Test matrix

| Loại | Phạm vi |
|---|---|
| Unit (BE) | ký/verify session token (đúng, hết hạn, sửa payload, sai khoá), parser tham số `sort` (chặn SQL injection qua tên cột — whitelist) |
| Integration (BE) | phân trang/sort/filter trả đúng `total`; dashboard group by đúng theo timezone; KB upload sai loại bị chặn; rating ghi đúng cột |
| Integration (SSE) | stream trả đủ event `token`→`done`; client ngắt giữa chừng thì server dọn tài nguyên; không bị nén |
| E2E (thủ công) | đăng nhập → sửa config → preview → publish → widget đổi hành vi; chốt đơn qua widget |
| Trình duyệt | widget trên Chrome/Firefox/Safari + Safari iOS; kiểm tra không xung đột CSS với trang chủ |
| Bảo mật | CORS origin lạ bị chặn; endpoint admin không cookie → 401; `raw_payload` không lộ với role `editor` |

## Risk Assessment

| Rủi ro | Khả năng | Tác động | Giảm thiểu |
|---|---|---|---|
| Preview chạy khác production (2 đường code) | Trung bình | Cao (config đúng preview, sai thật) | Preview **bắt buộc** gọi cùng orchestrator, chỉ khác `config_version_id`; test khẳng định |
| SSE bị proxy/nén làm treo | Trung bình | Cao | Tắt nén cho route stream ở cả FastAPI và Caddy; có ping keepalive; test qua Caddy trước khi đóng phase |
| Widget bị lạm dụng (spam, đốt token) | Cao | Cao | Session token có ký + TTL, rate limit IP + conversation, budget ngày P3, CORS whitelist |
| CSS/JS widget xung đột trang chủ | Trung bình | Trung bình | Tiền tố `csai-`, không đụng global, không polyfill nặng |
| Publish nhầm config sai (vd đổi `payment.account_number`) | Trung bình | Rất cao | Diff bắt buộc xem trước, cảnh báo field rủi ro cao, xác nhận 2 bước, rollback 1 nút |
| Bảng lớn làm chậm admin | Thấp | Trung bình | Phân trang server-side + index đã có; giới hạn `size` ≤ 100 |
| Lộ `raw_payload` chứa số tài khoản người trả | Thấp | Cao | Chỉ role `admin`, không đưa vào list API |

**Rollback plan:** frontend là static asset ⇒ rollback = deploy lại thư mục build trước đó (giữ 2 bản gần nhất trong volume). Backend router mới độc lập, revert commit là đủ. Không có migration ở phase này (trừ cột phụ nếu phát sinh — nếu có thì tách migration riêng và downgrade được). Widget có cờ `channel.is_enabled` để tắt ngay khi sự cố mà không cần deploy.

## Security Considerations

- Endpoint widget **không** dùng cookie phiên admin; dùng session token HMAC riêng, TTL ngắn, gắn cứng `conversation_id` (khách không đọc được hội thoại khác).
- CORS: chỉ origin trong config; `Access-Control-Allow-Credentials` **tắt** cho route widget.
- Chống XSS trong widget: mọi nội dung render bằng `textContent`, không `innerHTML` (trừ khối QR dùng thẻ `img` với URL đã kiểm tra whitelist host).
- Admin API: kiểm role ở backend cho từng endpoint, không dựa vào việc ẩn menu.
- Upload KB: giới hạn kích thước + loại MIME + quét ký tự điều khiển; lưu text đã chuẩn hoá, không lưu file thô lên đĩa nếu không cần.
- Tham số `sort`/`filter` chỉ nhận tên cột trong whitelist (chống SQL injection).
- Không log nội dung tin nhắn khách ở mức INFO; chi tiết chỉ có trong DB, xem qua UI có phân quyền.

## Hardening Red Team (áp dụng 2026-08-19)

Từ phân xử `reports/redteam-adjudication-consolidated.md`. **Phase 4 tách 2 track** (plan.md đã cập nhật effort).

### H15 — Tách Track A / Track B (chống nhồi 40h)
- **Track A (28h) — cốt lõi đã duyệt (brainstorm §9.4):** Config editor + preview (Req 3,4), Knowledge base (Req 5), Dashboard token/chi phí (Req 2, **đã loại preview/scenario ngay từ đầu** — xem C2), Widget embed (Req 10–14). Đây là phần chặn P5/P6.
- **Track B (36h) — admin mở rộng:** Hội thoại + rating (Req 7), Đơn hàng + đối soát (Req 8), Catalog UI (Req 6), Kênh & user (Req 9). Có thể chạy **song song hoặc sau P5**.
- Danh mục được phép cắt nếu trượt tiến độ (ghi rõ): Catalog UI (dùng psql/script tạm), JSON-editor thô (chỉ giữ form), diff-view nâng cao. **Không cắt:** widget security, preview-đúng-pipeline, dashboard loại preview.

### C2 — Cách ly preview/scenario landed ở Track A (không đợi P6)
- Dùng cờ `conversation.is_sandbox`/`order.is_test` do **P3 đã tạo** (P3 Hardening C2). Track A phải bảo đảm ngay khi ship:
  - Preview **không** tạo reservation tính vào tồn khách thật, **không** đẩy Haravan (P3 tool đã chặn theo `is_sandbox`).
  - **Dashboard (Req 2) loại `channel_type in ('preview','scenario')` và `order.is_test=true` ngay từ query đầu tiên** — P6 KHÔNG phải retrofit lại. Sửa luồng "sửa config và xem trước": ghi rõ preview conversation gắn `is_sandbox=true`.

### C3 — Widget stream in-request (bỏ đường enqueue+message_id)
- **Bỏ** Req 12 dạng "POST /api/widget/messages → message_id, rồi GET /api/widget/stream?message_id". Thay bằng **một endpoint SSE chạy orchestrator trong request** giống `/api/internal/chat`, xác thực bằng widget session token: `POST /api/widget/chat` (SSE trả token trực tiếp).
- Sửa "Luồng — widget" bước 2–3 cho khớp: 1 request, không chuyển token xuyên process worker→API.
- Test mới: "client mở SSE trễ 2s vẫn nhận đủ token" + "reconnect giữa chừng không mất câu"; widget kênh web KHÔNG dùng worker.

### H9 — Màn đối soát có hành động phục hồi (Track B)
- Màn `payment_transaction` (Req 8) bổ sung: lọc **đơn `pending_payment` quá `config.orders.pending_alert_hours`** + nút **ghi nhận thanh toán thủ công** (gọi `POST /api/admin/payments/manual-record` của P3 Hardening H9) + hiển thị đơn `expired`.

### M16 — Order-lookup + fail-closed
- Trang/endpoint tra cứu đơn công khai: rate-limit **fail-closed khi Redis chết** (đồng bộ P3 Hardening M16); `order_code_length` default lớn hơn (config).

### M23 — Dashboard dùng timezone helper global
- Dashboard `date_trunc`/gom theo ngày dùng **helper timezone global** (`core/time.py`, P3 Hardening M23), không đọc timezone theo từng workspace.

## Next Steps

- **Chặn:** P6 cần trang Hội thoại + API rating làm nền cho "chấm & dạy lại".
- **Chuẩn bị cho P5:** thống nhất chỗ hiển thị trạng thái handoff và nơi CSKH nhận thông báo; kiểm tra kết quả App Review; chuẩn bị Page + IG account thật để cắm.
- **Ghi nhận:** đo chi phí thật/lượt từ dashboard sau vài ngày chạy widget nội bộ → dùng để chốt `daily_token_budget` mặc định.
