# Red-team Review — Scope & Complexity Critic (YAGNI)

- Ngày: 2026-08-19
- Phạm vi đối chiếu: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (scope mode = HOLD)
- File plan đã đọc: plan.md + phase-01 → phase-07

Đã đối chiếu 4 hạng mục dễ bị cắt lén: config động (đủ), 4 tính năng training (đủ), 7 config tiết kiệm token (6/7 đủ — prompt caching là ngoại lệ, xem Finding 3), 10 dòng nợ kỹ thuật (đủ, có bảng đối chiếu từng phase + bước rà lại ở P7). Các finding dưới đây là chỗ plan lệch khỏi baseline hoặc tự phình phức tạp.

---

## Finding 1: Phase 4 phình gấp đôi phạm vi được duyệt nhưng giữ nguyên 40h — điểm nghẽn tiến độ của cả dự án
- **Severity:** High
- **Location:** Phase 4, section "Requirements / Functional" + "Overview (Effort)"
- **Flaw:** Brainstorm §9.4 chốt phase 4 gồm 4 hạng mục: "config editor + preview, KB manager, dashboard token/chi phí, widget embed". Phase file phình thành 9 khu vực chức năng admin (thêm: Catalog UI, Hội thoại + rating, Đơn hàng + đối soát payment, Kênh, Người dùng) + toàn bộ widget + 6 router backend + test — vẫn ước 40h, bằng đúng effort của P1 skeleton. 11 thư mục page trong cây thư mục `admin/src/pages/`. Các mục thêm vào đều có chỗ đứng trong thiết kế tổng (nên không phải creep so với toàn dự án), nhưng dồn hết vào 1 phase 5 ngày công là con số hư cấu. Kèm theo 2 chỗ rework giữa phase: (a) rating UI làm ở P4 req 7 rồi P6 "mở rộng" bằng `rate-and-correct.tsx`; (b) dashboard xây ở P4 bước 5 **không** loại dữ liệu preview, rồi P6 bước 13 phải "rà tất cả truy vấn dashboard" để retrofit điều kiện loại `channel_type in ('preview','scenario')` — nghĩa là dashboard P4 ship xong bị P6 sửa lại toàn bộ truy vấn.
- **Failure scenario:** P4 trễ 1.5–2× so với 40h → P5 (đang chạy đua với đồng hồ App Review đã nộp từ P2) bị đẩy lùi; hoặc team cắt góc ở phần bảo mật widget (bề mặt public duy nhất) để kịp hạn. Trong lúc đó, số liệu dashboard giai đoạn P4–P5 lẫn hội thoại preview vào KPI khách thật — đúng cái lỗi "ra quyết định sai" mà chính P6 liệt kê trong risk table.
- **Evidence:** Phase 4 Functional 1–14 (9 khu admin + 5 mục widget) vs brainstorm §9.4 (4 hạng mục); P6 "Sửa: `src/admin_api/dashboard_router.py` (loại `is_test` và `channel_type in ('preview','scenario')` khỏi số liệu kinh doanh)"; P6 Related Code Files: `admin/src/pages/conversations/rate-and-correct.tsx` "(mở rộng từ P4)".
- **Suggested fix:** Tách P4 thành 4a (đúng 4 hạng mục brainstorm: config editor + preview + KB + dashboard + widget) và 4b (Hội thoại/Đơn hàng/Đối soát/Kênh/User — chạy song song hoặc sau P5), ước effort lại từng nửa. Chuyển điều kiện loại preview khỏi dashboard về P4 bước 5 (viết đúng ngay từ đầu, đừng để P6 retrofit).

## Finding 2: Widget dùng kiến trúc "enqueue rồi stream theo message_id" — đường xử lý thứ hai chưa được thiết kế, vi phạm chính nguyên tắc "một pipeline" của plan
- **Severity:** High
- **Location:** Phase 4, section "Architecture / Luồng — widget" (bước 2–3) + "Related Code Files"
- **Flaw:** P3 chốt hợp đồng: orchestrator stream SSE **trong request** (`POST /api/internal/chat` — request-scoped, token chảy thẳng ra caller). P4 lại thiết kế widget theo mô hình khác hẳn: `POST /api/widget/messages` "ghi message rồi **enqueue** xử lý", sau đó client `GET /api/widget/stream?message_id=...` nhận token. Stream token LLM từ một tiến trình (worker?) sang một request SSE ở tiến trình API khác đòi hạ tầng relay (Redis pubsub per-message, buffer token, dọn kết nối) — **không có file, không có bước implementation, không có test nào** cho lớp relay này trong Related Code Files/Steps của P4. Đây vừa là phức tạp phát sinh ngoài thiết kế duyệt, vừa mâu thuẫn với chính Key Insight của P4: "Không được viết một đường xử lý riêng cho preview" — preview thì chung pipeline, còn kênh khách thật đầu tiên lại đi đường riêng chưa vẽ.
- **Failure scenario:** Tới lúc code, dev phát hiện không stream được từ enqueue → hoặc tự chế relay Redis giữa chừng phase (nở scope không kiểm soát), hoặc lặng lẽ chuyển widget sang trả lời trọn gói không streaming — khi đó preview (streaming) và production widget (không streaming) hành xử khác nhau, phá success metric "thấy gì được nấy".
- **Evidence:** P4 Luồng widget: "2. POST /api/widget/messages ... ghi message(role=user) rồi enqueue xử lý; 3. GET /api/widget/stream?message_id=... (SSE)". Related Code Files P4 chỉ có `widget_router.py`, `session_token.py`, `widget_service.py` — không có task worker xử lý tin widget, không có cơ chế relay token.
- **Suggested fix:** Bỏ mô hình enqueue cho kênh web. Widget gọi thẳng 1 endpoint SSE chạy orchestrator trong request (y hệt `/api/internal/chat` nhưng auth bằng session token widget) — KISS, một pipeline, xoá luôn endpoint `messages` thừa. Enqueue chỉ dành cho kênh không cần streaming (Meta, P5).

## Finding 3: Prompt caching — 1 trong 7 đòn bẩy tiết kiệm token của brainstorm §8 — bị suy biến thành cờ config không ai kiểm chứng
- **Severity:** High
- **Location:** Phase 3, section "Implementation Steps" bước 11 (đối chiếu bước verify 1–4) + Phase 1 "Cấu trúc payload"
- **Flaw:** Brainstorm §8 cam kết "Prompt caching | bật | Cache system prompt phía provider". Plan chỉ để lại đúng 1 mệnh đề: gateway "bật prompt caching nếu `config.llm.prompt_caching_enabled`". P3 có hẳn 4 bước verify bắt buộc (Pydantic AI history, giá, Haravan, SePay) nhưng **không có bước nào verify** provider/Pydantic AI có hỗ trợ prompt caching không và bật kiểu gì. Nghiêm trọng hơn: không có thiết kế cấu trúc prompt cho cacheability — trong khi hệ này chèn khối RAG + few-shot **thay đổi theo từng lượt** vào prompt; nếu phần biến thiên đứng trước phần tĩnh, cache hit ≈ 0 và cờ config thành no-op. Không success criterion, không test nào đụng tới `cached_tokens` (cột đã tạo ở `llm_usage` từ P1 rồi bỏ đó).
- **Failure scenario:** Hệ chạy thật, hoá đơn LLM cao hơn dự toán 20–40% vì system prompt + hard rules + few-shot bị tính full-price mỗi lượt; dashboard có cột `cached_tokens` = 0 mãi mãi mà không ai biết là bug hay là "chưa bật". Một hạng mục đã duyệt bị cắt lén mà giấy tờ vẫn ghi "có config".
- **Evidence:** P3 bước 11: "bật prompt caching nếu `config.llm.prompt_caching_enabled`" — toàn bộ nội dung về caching trong 7 file plan chỉ có vậy; P3 Todo List và Test matrix: 0 dòng về caching; P1 `llm_usage.cached_tokens` không có consumer nào được đặc tả.
- **Suggested fix:** Thêm vào P3 bước verify số 5: xác nhận cơ chế caching của provider đã chọn qua Pydantic AI; đặc tả thứ tự prompt "tĩnh trước – động sau" trong `context_builder.py`; thêm success criterion "lượt thứ 2 cùng hội thoại có `cached_tokens > 0`" (đo ở bước 22 cùng TTFT).

## Finding 4: Resolver config 3 tầng cache (cache tiến trình + Redis + pubsub invalidate) cho deployment 1 instance — và bài test đa-instance được hứa thì P7 làm rơi mất
- **Severity:** Medium
- **Location:** Phase 1, section "Luồng dữ liệu / Đọc config" + bước 16, 18; đối chiếu Phase 7 Todo/Test matrix
- **Flaw:** Kiến trúc duyệt là modular monolith 1 shop, compose dev/prod chạy 1 container api + 1 worker. Plan vẫn xây: cache tiến trình + cache Redis TTL + kênh Redis pubsub `config:invalidate:{ws}` mà mọi instance phải subscribe lúc startup và đóng sạch lúc shutdown. Lớp cache tiến trình chính là thứ đẻ ra nhu cầu pubsub — bỏ nó đi (đọc Redis mỗi lượt, publish thì DELETE key) vẫn đạt success criterion "≤ 1s không restart" với chi phí gần 0 (1 GET Redis / tin nhắn là muỗi so với 1 lời gọi LLM). Tệ hơn: chính P1 thừa nhận rủi ro "cache stale giữa nhiều instance" và hứa "test đa-instance ở P7" — nhưng P7 Todo List (15 mục) và Test matrix **không có** bài test này. Vậy là ôm độ phức tạp của hệ phân tán mà không ôm luôn bài kiểm chứng của nó.
- **Failure scenario:** Bug lifecycle subscriber (reconnect Redis, task nền chết im) khiến 1 instance giữ config cũ trong TTL 300s; admin publish sửa giá/prompt khẩn cấp, khách vẫn nhận bản cũ 5 phút — đúng sự cố mà pubsub sinh ra để tránh, do chính pubsub + local cache gây ra, và không bài test nào bắt được vì P7 đã bỏ rơi.
- **Evidence:** P1 bước 16: "`get_active_config(ws)` (cache Redis + cache tiến trình)... publish Redis pubsub"; P1 Risk: "Cache config stale giữa nhiều instance api/worker... test đa-instance ở P7"; P7: không dòng nào nhắc multi-instance/cache staleness.
- **Suggested fix:** Cắt cache tiến trình + pubsub ở P1; chỉ Redis cache + xoá key trong transaction publish. Nếu tương lai scale nhiều replica thì thêm pubsub lúc đó (đã có sẵn điểm nối). Nếu vẫn giữ 3 tầng: bắt buộc thêm bài test đa-instance vào P7 Todo, không được hứa suông.

## Finding 5: Migration 0001 nhồi trước cột của P5/P6 — mâu thuẫn với chính quy tắc "bảng phase nào phase đó tạo", đổi ceremony lấy rủi ro thiết kế mù
- **Severity:** Medium
- **Location:** Phase 1, section "Key Insights" + "Cross-check schema cho P5–P6" + bảng schema migration 0001
- **Flaw:** Plan tự đặt nguyên tắc đúng đắn ở dòng ngay dưới bảng schema: bảng của P2/P3/P5/P6 "tạo ở migration riêng của phase tương ứng — không dồn vào 0001". Nhưng **cột** của P5/P6 thì lại dồn hết vào 0001: `message.rating/rating_note/rating_by_user_id/rating_at/corrected_content` (P6), `conversation.handoff_reason/handoff_at/last_customer_message_at` (P5), `handoff.messenger_takeover_app_id` trong AgentConfig (P5) — kèm 1 checklist cross-check 8 mục "bắt buộc rà trước khi merge". Lý do nêu ra là "migration đau về sau", nhưng cả stack được chọn (Alembic) tồn tại chính là để ADD COLUMN nullable không đau. Trong khi đó các cột này được thiết kế **trước** bước verify của phase tiêu thụ: P5 bước 2 mới verify Conversation Routing của Instagram (cơ chế handoff vừa đổi 8/2026, plan tự ghi nhận "khả năng còn đổi tiếp") — thiết kế cột handoff/hằng số takeover app trước khi biết cơ chế thật là đoán mò có giấy tờ.
- **Failure scenario:** P5 verify xong phát hiện Conversation Routing cần cấu trúc khác (vd không có khái niệm takeover app id cho IG) → vẫn phải viết migration 0004 sửa/thêm cột — tức là trả đủ chi phí migration mà checklist 0001 định né, cộng thêm chi phí đã rà 8 mục và chở cột chết suốt P1–P4.
- **Evidence:** P1: "Bảng của P2..., P5 (handoff_event), P6 (scenario...) tạo ở migration riêng... **không dồn vào 0001**" đứng cạnh bảng 0001 chứa đầy đủ cột rating/handoff/24h-window; P5 Risk: "Instagram Conversation Routing khác tài liệu/đòi scope mới — Trung bình".
- **Suggested fix:** Giữ 0001 đúng phần P1–P4 cần (conversation/message lõi + `last_customer_message_at` vì rẻ và chắc chắn); cột rating/corrected (P6) và cột handoff chi tiết (P5) chuyển sang migration của phase đó, **sau** bước verify. Xoá checklist cross-check 8 mục — ADD COLUMN bằng Alembic là chi phí chuẩn, không phải tai nạn cần phòng.

## Finding 6: Tự động failover LLM provider — vượt scope "đổi provider bằng config" đã duyệt
- **Severity:** Medium
- **Location:** Phase 1 "Cấu trúc payload" (llm.fallback_provider/fallback_model) + Phase 3 bước 11
- **Flaw:** Brainstorm §2.4 duyệt "multi-provider **đổi bằng config DB**" — nghĩa là admin chuyển provider bằng cách sửa config, không cần deploy. Plan nâng thành failover tự động lúc runtime: "có fallback provider khi lỗi/quota". Đây là scope expansion trong chế độ HOLD: đòi provision + trả tiền 2 provider từ ngày đầu, nhân đôi bề mặt tích hợp của gateway (2 bộ format tool-call, 2 bảng giá trong usage_recorder, hành vi streaming khác nhau), và P3 Test matrix **không có** một dòng nào test đường failover — đường code chỉ chạy khi provider chính đang cháy, tức là chỗ tệ nhất để có code chưa từng chạy.
- **Failure scenario:** Provider chính quota-out lúc 8 giờ tối; failover kích hoạt lần đầu tiên trong đời trên traffic thật; fallback model format tool-call khác → `create_order` fail hàng loạt hoặc token accounting ghi sai giá → dashboard chi phí (success metric §11) sai số liệu đúng ngày cần nó nhất.
- **Evidence:** P1 payload: `llm: {..., fallback_provider, fallback_model, ...}`; P3 bước 11: "có fallback provider khi lỗi/quota"; P3 Test matrix: không có ca test failover; brainstorm §2.4: "multi-provider đổi bằng config DB".
- **Suggested fix:** Cắt fallback tự động khỏi P3. Hành vi khi provider lỗi = trả lời xin lỗi + handoff (cơ chế đã có). "Multi-provider" giữ đúng nghĩa đã duyệt: interface gateway sạch để admin đổi `llm.provider` bằng publish config. Failover tự động nếu muốn thì là đề xuất mới sau khi chạy thật, kèm test riêng.

## Finding 7: `order.status='expired'` là trạng thái chết — không có job, không có config nào tạo ra nó
- **Severity:** Medium
- **Location:** Phase 3, section "Bảng thêm mới (migration 0003)" + bước 19 (cron)
- **Flaw:** Enum trạng thái đơn có `expired` nhưng toàn bộ plan không có đường nào đi tới đó: cron P3 chỉ có `expire_reservations`, `push_order_to_haravan` retry, `rollup_usage`; không có task hết hạn đơn `pending_payment`, không có config kiểu `orders.payment_timeout_minutes` trong AgentConfig (vi phạm luôn nguyên tắc "mọi ngưỡng là config" của chính plan — vì ngưỡng này không tồn tại). Hệ quả kéo theo: reservation nhả sau 15 phút nhưng đơn + QR sống vô hạn; webhook SePay xử lý "đơn đã huỷ/đã trả" nhưng nhánh "khách chuyển tiền cho đơn treo 3 ngày, hàng đã hết" không được đặc tả.
- **Failure scenario:** Sau 1 tháng chạy, hàng trăm đơn `pending_payment` vĩnh viễn chất đống trong màn admin; khách chuyển khoản cho QR 2 ngày tuổi → đơn nhảy `paid` trong khi reservation đã `expired` và hàng đã bán cho người khác → CSKH xử lý tay đúng loại sự cố mà `stock_reservation` sinh ra để diệt.
- **Evidence:** P3 bảng `order`: "status (`pending_payment`|`paid`|`cancelled`|`expired`)"; P3 bước 19 liệt kê đúng 3 cron, không có expiry đơn; AgentConfig section `orders` không có TTL đơn.
- **Suggested fix:** Hoặc cắt hẳn trạng thái `expired` khỏi enum (YAGNI — nếu chưa cần thì đừng khai), hoặc thêm đủ bộ: config `orders.payment_timeout_minutes`, cron chuyển `pending_payment` quá hạn → `expired`, webhook SePay gặp đơn `expired` → `unmatched` + notify. Chọn một, đừng để trạng thái mồ côi.

## Finding 8: Hai cơ chế chồng nhau cho cùng một con số: upsert realtime `channel_daily_usage` VÀ cron `rollup_usage`
- **Severity:** Medium
- **Location:** Phase 3, bước 11 vs bước 19 + Requirements Functional 10–11
- **Flaw:** Bước 11: `usage_recorder` ghi `llm_usage` **và cộng dồn** `channel_daily_usage` (upsert theo `(channel_id, usage_date)`) ngay lúc gọi LLM. Bước 19 lại có cron `rollup_usage` "reset/rollup usage theo ngày (theo timezone workspace)". Nếu đã upsert realtime thì cron rollup làm gì — tính lại từ `llm_usage` (đè? cộng thêm = double count?) hay "reset" (xoá gì, tại sao)? Không đặc tả. Guard budget (đường chặn tiền realtime) đọc `channel_daily_usage`, nghĩa là bug ở bất kỳ cơ chế nào trong hai cái đều làm budget chặn sai — chặn nhầm khách (mất đơn) hoặc thả cửa (cháy tiền). DRY: một aggregate, một chủ sở hữu.
- **Failure scenario:** Cron rollup chạy 0h theo timezone workspace, cộng lại số liệu đã được upsert realtime → `channel_daily_usage` gấp đôi thực tế → sáng hôm sau mọi kênh "vượt budget" từ tin nhắn đầu tiên, bot đồng loạt handoff, CSKH ngập notify — sự cố toàn hệ thống từ một cron thừa.
- **Evidence:** P3 bước 11: "`usage_recorder.py` ghi `llm_usage` + cộng `channel_daily_usage` (upsert theo `(channel_id, usage_date)`...)"; P3 Requirements 11 + bước 19: "`rollup_usage` (đầu ngày theo timezone workspace)" — không định nghĩa reset/rollup nghĩa là gì khi đã có upsert.
- **Suggested fix:** Chọn 1: (a) upsert realtime là nguồn duy nhất, xoá cron rollup, budget đọc trực tiếp; hoặc (b) nếu cần đối chiếu, đổi cron thành job **reconcile** so `channel_daily_usage` với SUM(`llm_usage`) và chỉ cảnh báo khi lệch, không ghi đè. Ghi rõ vào plan cơ chế nào own con số.

## Finding 9: Timezone theo từng workspace — máy móc multi-tenant vượt quá "1 cột workspace_id" đã duyệt
- **Severity:** Medium
- **Location:** Phase 1 bảng `workspace` (cột `timezone`); Phase 3 bước 11, 19; Phase 4 bước 2, 5
- **Flaw:** Quyết định duyệt (brainstorm §2.1) là "chừa **cột** `workspace_id` default 1 để mở multi-workspace sau với chi phí thấp" — plan.md cũng chốt "Timezone dữ liệu: UTC, hiển thị Asia/Saigon". Cột workspace_id là hợp lệ; nhưng plan còn xây cả bảng `workspace` mang cột `timezone` rồi cho nó **tham số hoá logic nghiệp vụ xuyên 3 phase**: upsert `channel_daily_usage` theo "usage_date theo timezone workspace" (P3.11), cron rollup theo timezone workspace (P3.19), dashboard `date_trunc` theo timezone workspace (P4.5), format datetime frontend lấy timezone từ `/me` (P4.2). Với đúng 1 shop Việt Nam, mọi chỗ này là 1 hằng config `Asia/Ho_Chi_Minh` — biến nó thành thuộc tính per-tenant nghĩa là mọi truy vấn ngày tháng + mọi test ranh giới ngày phải viết dạng tham số hoá, phục vụ tenant thứ hai chưa được duyệt vào roadmap.
- **Failure scenario:** Ranh giới "ngày" giờ phụ thuộc dữ liệu runtime thay vì hằng số: một bug đọc nhầm timezone (hoặc seed để default khác) làm budget ngày reset lệch 7 tiếng — khách nhắn 6h sáng bị chặn budget của "hôm qua"; test không bắt được vì fixture test set timezone khác production.
- **Evidence:** Brainstorm §2.1: "chừa cột `workspace_id` default 1"; plan.md: "hiển thị Asia/Saigon"; P1 bảng `workspace`: "`timezone` (default `Asia/Ho_Chi_Minh`)"; P3.11 "theo timezone workspace"; P4.5 "`date_trunc` theo timezone workspace".
- **Suggested fix:** Giữ cột `workspace_id` (đã duyệt). Timezone hiển thị/rollup = 1 giá trị config toàn cục (`AgentConfig` hoặc env), hardcode điểm truy cập qua 1 helper duy nhất. Khi nào multi-workspace được duyệt thật thì dời giá trị từ config sang bảng workspace — đổi 1 helper, không đổi truy vấn.

---

## Tổng kết mức độ

| # | Finding | Severity |
|---|---|---|
| 1 | P4 phình 9 khu chức năng giữ nguyên 40h + rework dashboard/rating với P6 | High |
| 2 | Widget đi pipeline enqueue+stream thứ hai chưa thiết kế | High |
| 3 | Prompt caching (cam kết §8) không verify, không thiết kế, không test | High |
| 4 | Cache config 3 tầng cho 1 instance; test đa-instance hứa ở P7 bị rơi | Medium |
| 5 | Cột P5/P6 nhồi vào migration 0001, mâu thuẫn quy tắc của chính plan | Medium |
| 6 | Failover LLM tự động vượt scope "đổi bằng config" | Medium |
| 7 | `order.status='expired'` không có đường nào tạo ra | Medium |
| 8 | Upsert realtime + cron rollup chồng nhau trên `channel_daily_usage` | Medium |
| 9 | Timezone per-workspace vượt quá "1 cột workspace_id" đã duyệt | Medium |

## Unresolved questions

1. Widget có bắt buộc streaming không? Nếu chấp nhận trả lời trọn gói cho widget thì Finding 2 đổi hướng xử lý (nhưng phải quyết định công khai, không để tự phát sinh lúc code).
2. `rollup_usage` (P3.19) chủ đích là gì — rollup, reset hay reconcile? Cần tác giả plan trả lời trước khi xử Finding 8.
3. Trạng thái đơn `expired` là chủ đích để dành hay sót? (Finding 7)
