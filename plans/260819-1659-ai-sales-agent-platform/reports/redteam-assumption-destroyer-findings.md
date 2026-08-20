# Red Team — Assumption Destroyer Findings

- Ngày review: 2026-08-19
- Phạm vi: `plan.md` + phase-01 → phase-07 (plan dir `plans/260819-1659-ai-sales-agent-platform/`)
- Góc nhìn: skeptic — phá giả định ngầm, đường lỗi thiếu, giả định scale/tích hợp
- Ràng buộc: không tấn công quyết định thiết kế đã duyệt trong brainstorm; chỉ tấn công cách plan thực thi

---

## Finding 1: Preview/scenario "chạy pipeline thật" nhưng cách ly tác dụng phụ vừa thiếu vừa trễ

- **Severity:** Critical
- **Location:** Phase 4, section "Luồng — sửa config và xem trước"; Phase 6, section "Requirements #10" + "Implementation Steps #9"
- **Flaw:** P4 tuyên bố preview "orchestrator P3 chạy y hệt production, chỉ khác nguồn config" — nghĩa là tool `reserve_stock` tạo `stock_reservation` THẬT trên tồn kho thật, `create_order` tạo dòng `order` THẬT. Cột `order.is_test` và toàn bộ cơ chế cách ly chỉ xuất hiện ở migration 0005 của **P6** (một phase sau). Ngay cả ở P6, bước 9 chỉ chặn: gắn `is_test` cho order, bỏ qua Haravan push, không gọi adapter kênh thật — **không có dòng nào chặn `reserve_stock` giữ tồn kho thật** cho conversation `preview`/`scenario`. Ngoài ra, `conversation.channel_id` trong schema P1 không ghi nullable, và guard budget (P3 bước 3e) đọc `channel_daily_usage` theo channel — preview conversation gắn vào channel nào? Token preview sẽ ăn vào budget của kênh `web` thật hoặc crash vì thiếu channel; plan không nói.
- **Failure scenario:** Trong suốt giai đoạn P4→P6 chạy thật: admin mở Preview, test draft config bằng kịch bản "đặt 2 đôi giày size 42, xác nhận đặt" → hệ thống giữ 2 đơn vị tồn cuối cùng (`stock_reservation` TTL thật) → khách thật trên widget hỏi đúng món đó, bot báo hết hàng → mất đơn thật. Đồng thời đơn preview (chưa có `is_test`) lọt vào dashboard doanh số P4 và, nếu ai mô phỏng webhook SePay trúng mã đơn, có thể bị đẩy sang Haravan. Ở P6, chạy bộ 20 kịch bản mặc định vẫn giữ tồn thật cho tới khi reservation hết TTL — mỗi lần chạy regression là một lần "khoá kho ảo" với khách thật.
- **Evidence:** P4: "orchestrator P3 chạy y hệt production, chỉ khác nguồn config"; P6 migration 0005 mới thêm "`order.is_test BOOLEAN DEFAULT false`"; P6 bước 9 liệt kê 3 chốt chặn (`is_test`, Haravan, adapter) — không nhắc `stock_reservation`; P4 không có bất kỳ mục nào về side effect của tool trong preview.
- **Suggested fix:** Đưa cờ cách ly vào **P3** (ví dụ `conversation.is_sandbox` hoặc dựa trên `channel_type in ('preview','scenario')` ngay trong `reservation_service` + `orders/service`): sandbox conversation → reservation không tính vào tồn khả dụng của khách thật (hoặc dùng "shadow reservation"), order sinh ra gắn cờ test từ đầu, usage ghi vào channel ảo riêng có budget riêng. Test khẳng định ở P4 chứ không đợi P6.

---

## Finding 2: Vòng lặp tồn kho hở — bán nội bộ không bao giờ trừ ngược, sync Haravan phục hồi tồn đã bán → oversell có hệ thống

- **Severity:** Critical
- **Location:** Phase 3, section "Nợ kỹ thuật... / Requirements #5, #9" + Phase 2, section "Luồng dữ liệu — sync"
- **Flaw:** Tồn khả dụng được định nghĩa: "tồn khả dụng = `inventory_quantity` − tổng reservation **`held`** chưa hết hạn". Khi `create_order` chạy, reservation chuyển `committed` → **không còn được trừ** khỏi tồn khả dụng. Không có bước nào trong P3 trừ `product_variant.inventory_quantity` cục bộ khi đơn được tạo/thanh toán. Haravan chỉ biết đơn khi push — mà push (a) mặc định trigger khi `paid`, (b) có thể bị tắt hẳn (`push_to_haravan=false` chính là fallback được plan chỉ định khi chưa verify schema `POST /orders` — P3 bước 3). Trong khi đó cron sync P2 upsert `inventory_quantity` từ Haravan đè lên liên tục.
- **Failure scenario:** Variant còn 1 cái. Khách A: reserve → create_order (`committed`) → đơn `pending_payment`, chờ chuyển khoản 30 phút. Ngay sau `create_order`, tồn khả dụng quay về 1 (committed không trừ). Khách B đặt cùng món → cũng thành công → bán trùng, đúng cái lỗi "advisory check → bán trùng" mà plan tuyên bố đã đóng. Tệ hơn: nếu `push_to_haravan=false` (fallback chính thức của plan), đơn đã `paid` cũng không bao giờ trừ kho ở đâu cả — mỗi chu kỳ sync lại "hồi máu" tồn kho, bot bán mãi món đã hết.
- **Evidence:** P3: "tồn khả dụng = inventory_quantity − tổng reservation `held` chưa hết hạn"; P3 bước 3: "Chưa verify được ⇒ tạm để `config.orders.push_to_haravan=false`"; P2 sync: "upsert_product() → product + product_variant" không loại trừ trường tồn kho của variant có đơn nội bộ đang mở. Không tìm thấy bất kỳ bước "trừ tồn cục bộ khi tạo đơn / khi paid" nào trong P3.
- **Suggested fix:** Định nghĩa lại tồn khả dụng = `inventory_quantity` − (`held` chưa hết hạn) − (`committed` của đơn `pending_payment`/`paid` **chưa được Haravan xác nhận trừ kho**). Kèm quy tắc reconcile ở sync: không đè `inventory_quantity` một cách mù — hoặc trừ bù số committed local chưa đẩy. Thêm test đồng thời cho ca "đơn pending_payment chiếm chỗ" (test hiện có chỉ cover 2 reservation `held` song song).

---

## Finding 3: Spike Pydantic AI scoped quá hẹp — blast radius nếu fail lớn hơn nhiều so với "phương án B ghép history"

- **Severity:** High
- **Location:** Phase 3, section "Key Insights #1" + "Implementation Steps #1"; research/researcher-01 §1
- **Flaw:** Researcher-01 chỉ flag "message history injection — not confirmed", và plan chỉ spike đúng câu hỏi đó. Nhưng orchestrator P3 phụ thuộc vào **ít nhất 4 API surface chưa verify** của Pydantic AI 2.0: (1) nạp history; (2) lấy `tokens_in/tokens_out` **per-call ở chế độ streaming** — toàn bộ `llm_usage`, guard budget (3e), trần budget kịch bản P6 đều đứng trên con số này, trong khi researcher chỉ verify "OpenTelemetry-native usage" (không phải per-run trong `run_stream`); (3) trích `tool_calls_json` từ run để lưu vào `message` và replay; (4) fallback provider giữa chừng. Code sketch trong researcher-01 còn có mùi hallucination (`await stream.get_result()` gọi **sau khi** thoát `async with` — pattern không chạy được), tức nguồn tham chiếu duy nhất về API đã không đáng tin. "Phương án B tự ghép history vào prompt" không giải quyết được (2)–(4), nhưng plan trình bày như một đánh đổi nhỏ, và 40h của P3 + lịch P4/P6 đều mặc định spike pass.
- **Failure scenario:** Spike history pass, team code tiếp; đến bước 11/14 mới phát hiện `run_stream` không trả usage per-call (hoặc chỉ trả khi stream kết thúc sạch — client ngắt SSE giữa chừng là mất số token) → guard budget và dashboard chi phí (success metric §11) hỏng nền; hoặc không lấy được tool_calls có cấu trúc → bảng `message.tool_calls_json`, UI hội thoại P4, assertion `tool_called(name)` P6 dây chuyền vỡ theo. Lúc đó đã ở giữa P3, không còn buffer.
- **Evidence:** P3 bước 1 chỉ yêu cầu spike "nạp lịch sử lượt 1 bằng API chính thức... xác nhận model 'nhớ' đúng"; P3 bước 8 pipeline yêu cầu "ghi message(..., tool_calls_json, tokens, ...)"; researcher-01: "explicit history injection API not confirmed in current docs" + sketch code sai ngữ nghĩa context manager.
- **Suggested fix:** Mở rộng spike thành checklist 4 mục: history, usage-trong-stream (kể cả khi client disconnect), trích tool calls, fallback provider — spike fail bất kỳ mục nào ⇒ dừng và re-estimate P3 trước khi code. Ghi rõ vào Todo #1 của P3.

---

## Finding 4: Track Meta App Review thiếu điều kiện tiên quyết cứng: HTTPS công khai trước P7, privacy policy, data deletion callback — và screencast từ stub echo khó qua duyệt

- **Severity:** High
- **Location:** Phase 1, section "Implementation Steps #20"; Phase 2, section "Implementation Steps #18"; plan.md "Phụ thuộc chính"
- **Flaw:** (a) Meta phải verify webhook challenge và reviewer phải test được app trên một **endpoint HTTPS công khai** — nhưng deploy VPS + Caddy + tên miền là việc của **P7**; P1/P2 chạy docker localhost. Plan không có dòng nào về tunnel/subdomain tạm cho track Meta. (b) App Review với `pages_messaging` / `instagram_business_manage_messages` đòi **Privacy Policy URL** và **Data Deletion callback/instructions URL** — không xuất hiện ở bất kỳ phase nào. (c) Screencast quay từ stub "verify challenge + HMAC + echo" chỉ chứng minh webhook sống; reviewer thường đòi thấy **use case thật của permission** (bot trả lời nội dung có nghĩa cho user) — agent thật chỉ có sau P3, tức là rủi ro cao bị reject → vòng resubmit "weeks to months" (chữ của researcher-02 §1.4) lặp lại, ăn thẳng vào điều kiện tiên quyết của P5.
- **Failure scenario:** Nộp review ở P2 với screencast echo → reject vì "unable to verify use case" / thiếu privacy policy → resubmit sau khi P3 xong (thêm 2–3 tuần) → duyệt xong sau khi P5 đã phải đóng → P5 chỉ nghiệm thu được ở dev mode, launch thật trượt vô hạn định mà không phase nào "own" việc đó.
- **Evidence:** P1 bước 20: stub "chỉ để quay screencast App Review — không có logic agent"; P7 mới có "Caddy: tên miền thật, HTTPS tự động"; grep toàn bộ 8 file plan: không có "privacy policy", không có "data deletion".
- **Suggested fix:** Thêm vào track Meta ở P1: (1) subdomain + tunnel/VPS mini để webhook công khai từ tuần 1; (2) task tạo trang privacy policy + endpoint/URL data deletion; (3) dời mốc nộp review sang "ngay khi P3 chạy được hội thoại thật" và ghi rõ đó là đường găng của P5 launch (dev mode chỉ là nghiệm thu kỹ thuật).

---

## Finding 5: Kiến trúc SSE của widget mâu thuẫn với P3 — enqueue rồi stream ở process khác nhưng không có thiết kế vận chuyển token

- **Severity:** High
- **Location:** Phase 4, section "Luồng — widget" (bước 2–3) đối chiếu Phase 3 "Implementation Steps #15"
- **Flaw:** P3 xây `/api/internal/chat`: orchestrator chạy **trong request**, stream SSE trực tiếp. P4 widget lại tách: `POST /api/widget/messages` → "ghi message(role=user) rồi **enqueue** xử lý", sau đó client `GET /api/widget/stream?message_id=...` nhận token. Nếu generation chạy ở worker (đúng nghĩa enqueue) thì token phải đi xuyên process worker → api → SSE; không có thiết kế Redis stream/pubsub, không buffer, không `Last-Event-ID`/resume nào được nhắc. Nếu generation thực ra chạy trong api process thì chữ "enqueue" sai và 2 endpoint có race: token sinh ra **trước khi** client kịp mở `GET /stream` sẽ rơi mất. P5 có cron `retry_unanswered` cứu tin cho kênh Meta, nhưng widget không có cơ chế tương đương.
- **Failure scenario:** Khách trên Safari iOS (mạng 4G chập chờn) gửi tin; giữa POST và GET stream mất 700ms vì reconnect; LLM đã stream xong 15 token đầu → khách nhận câu trả lời cụt hoặc màn hình trống vĩnh viễn; DB thì ghi nhận bot đã trả lời (message đã lưu) nên không hệ thống nào phát hiện khách chưa nhận được gì.
- **Evidence:** P4: "POST /api/widget/messages ... ghi message(role=user) rồi enqueue xử lý" + "GET /api/widget/stream?message_id=... (SSE)"; P3 bước 15: SSE trả trực tiếp từ orchestrator trong request. Hai mô hình thực thi khác nhau, không có mục nào hoà giải.
- **Suggested fix:** Chốt một mô hình ngay ở đầu P4: hoặc widget stream in-request y như `/api/internal/chat` (bỏ enqueue), hoặc thiết kế tường minh kênh token qua Redis Streams với buffer + replay theo `message_id` + xử lý reconnect. Thêm test "client mở stream trễ 2s vẫn nhận đủ token".

---

## Finding 6: Chất lượng RAG tiếng Việt không có cổng đánh giá — success criteria hiện tại pass kể cả khi kết quả sai hoàn toàn

- **Severity:** High
- **Location:** Phase 2, section "Success Criteria" + "Luồng dữ liệu — tìm kiếm"
- **Flaw:** Tiêu chí nghiệm thu retrieval duy nhất là: `search_similar_products("giày chạy bộ nam")` trả "≤ top_k sản phẩm, tất cả có ít nhất 1 biến thể còn hàng, độ dài context ≤ max_context_chars" — một hàm trả về 5 sản phẩm **bất kỳ** cũng pass. Không có golden set truy vấn tiếng Việt, không đo recall/precision. Các ca đặc thù tiếng Việt/e-commerce bị bỏ trống hoàn toàn: khách gõ **không dấu** ("giay chay bo nam"), gõ **SKU/mã sản phẩm** nguyên văn (vector search rất yếu với mã), teencode/viết tắt ("ao thun nam sz L"). `min_similarity` là config nhưng không có bước calibrate — phân bố cosine score phụ thuộc model embedding; đặt mù thì hoặc lọc sạch kết quả hợp lệ (bot bảo "không có" món đang bán) hoặc không lọc gì.
- **Failure scenario:** Model embedding X cho cặp câu tiếng Việt không dấu vs có dấu similarity ~0.55, `min_similarity` default 0.6 → 40% khách gõ không dấu nhận "shop không có sản phẩm này" dù hàng đầy kho. Không test nào bắt được vì suite chỉ kiểm "trả ≤ top_k và còn hàng". Phát hiện ra khi đơn thật sụt — tức là sau khi lên production.
- **Evidence:** P2 Success Criteria nguyên văn ở trên; Test matrix P2 chỉ có "search (min_similarity lọc đúng, biến thể hết hàng bị loại, cắt max_context_chars)" — toàn kiểm cơ học, không kiểm relevance; không dòng nào chứa "không dấu"/"SKU"/"golden".
- **Suggested fix:** Thêm vào P2 bước 19: bộ ~30 truy vấn vàng tiếng Việt (có dấu, không dấu, SKU, tên gọi dân dã) chạy trên catalog thật, đo hit-rate top-k, và dùng phân bố score thật để chọn `min_similarity` default. Cân nhắc đường tắt exact-match SKU/title trước khi rơi vào vector search.

---

## Finding 7: Ước lượng 216h một dev là phi thực tế — riêng P4 nhét 11 trang SPA + widget + 7 router backend + test đa trình duyệt vào 40h; lịch không có giờ chờ bên thứ ba

- **Severity:** High
- **Location:** plan.md frontmatter `effort: 216h`; Phase 4, section "Overview/Effort" + "Related Code Files"
- **Flaw:** P4 40h (~5 ngày) phải giao: 11 nhóm trang admin (login, dashboard có biểu đồ, config editor form+JSON, preview 2 cột với SSE chat, KB upload + ước tính chi phí, catalog, hội thoại + rating, đơn hàng, đối soát, kênh + credential, user), diff-view với cảnh báo field rủi ro, widget IIFE < 40KB test trên 4 trình duyệt kể cả Safari iOS, 7 router backend mới, 5 file test backend, build pipeline multi-stage + Caddy. Chia thô: ~2h/trang đã hết 22h, chưa tính widget, backend, test, debug SSE qua proxy. Cùng lúc, các bước verify/lead-time bên thứ ba (Haravan scope `com.write_orders` — plan.md Q7 ghi "lead time do bên thứ ba"; Meta business verification "nhiều tuần") **không được cộng vào bất kỳ giờ nào** và không có buffer giữa các phase. Cộng thêm chi phí tuân thủ tự đặt (file < 200 dòng, test matrix mỗi phase, report sau mỗi bước verify) thì 216h là con số của kịch bản mọi thứ đúng ngay lần đầu.
- **Failure scenario:** P4 trượt 2–2.5x (thực tế điển hình cho khối UI này) → toàn chuỗi P5–P7 dồn toa; dev bắt đầu cắt góc đúng ở chỗ nguy hiểm nhất (test widget Safari iOS, test SSE qua Caddy, diễn tập restore backup P7) — chính là những mục plan tự nhận là "bắt buộc".
- **Evidence:** P4 "Effort: 40h (~5 ngày công)" đối chiếu danh sách "Related Code Files" ~40 file tạo mới; plan.md Q7: "cần xin com.read_orders + com.write_orders trước P3" không có dòng effort/buffer nào tương ứng.
- **Suggested fix:** Re-estimate P4 (tối thiểu 60–70h hoặc cắt phạm vi UI v1: gộp đơn hàng+đối soát, bỏ JSON editor, hoãn trang user), thêm cột "chờ bên thứ ba" vào lịch tổng, và định nghĩa trước danh mục được phép cắt nếu trượt (đừng để dev tự cắt lúc bí).

---

## Finding 8: Instagram Conversation Routing — success criteria P5 viết như chắc chắn trong khi chính plan thừa nhận chưa biết scope, và scope mới sẽ kích hoạt lại vòng App Review

- **Severity:** Medium
- **Location:** Phase 5, section "Success Criteria" + "Risk Assessment"; plan.md Unresolved #5
- **Flaw:** Risk table P5 thừa nhận fallback: "nếu vướng, tạm handoff kiểu 'bot im + gắn nhãn + notify' (không chuyển quyền)". Nhưng Success Criteria viết vô điều kiện: "Chốt được 1 đơn end-to-end trên Messenger **và 1 trên Instagram**", "quyền chuyển sang inbox Meta (CSKH trả lời được trong Business Suite)" — tức phase không thể "pass" bằng chính fallback của nó. Nghiêm trọng hơn về trình tự: hồ sơ App Review nộp ở P2 chỉ gồm `pages_messaging` + `instagram_business_manage_messages`; nếu Conversation Routing đòi scope/permission mới (câu hỏi Q5 chưa ai trả lời), việc phát hiện ở P5 bước 2 nghĩa là **nộp bổ sung một vòng review mới** ngay giữa phase 24h — trong khi plan chỉ ghi nhẹ "Kiểm tra xem... có đòi scope thêm không" ở P2 bước 18 mà không có hành động nếu câu trả lời là "có". Plan cũng nói cứng "Instagram đã ngừng Handover Protocol từ 8/2026" trong khi researcher-02 ghi "Existing Handover Protocol calls will continue to function" — nuance bị đánh rơi, làm mất một phương án đệm khả dụng.
- **Failure scenario:** P5 bước 2 phát hiện Conversation Routing cần permission mới → nộp review bổ sung, chờ 3 tuần → P5 kết thúc với fallback "bot im + notify" → theo đúng chữ của Success Criteria, phase fail; hoặc tệ hơn, tiêu chí bị lặng lẽ hạ xuống lúc nghiệm thu mà không ai quyết định tường minh.
- **Evidence:** P5 Success Criteria vs Risk row "Instagram Conversation Routing khác tài liệu/đòi scope mới"; researcher-02 §1.5: "backward compatible... will continue to function"; P2 bước 18 chỉ "kiểm tra", không có nhánh xử lý.
- **Suggested fix:** (1) Trả lời Q5 ở **P2** (đọc docs Conversation Routing khi soạn hồ sơ review) và nộp luôn scope nếu cần; (2) viết Success Criteria P5 dạng bậc thang: bậc A = chuyển quyền qua Routing, bậc B (chấp nhận được, ghi nợ) = bot im + notify; (3) sửa câu "đã ngừng" thành đúng nuance để giữ Handover làm phương án đệm nếu Meta còn cho chạy.

---

## Finding 9: `idempotency_key = hash(conversation_id + giỏ hàng)` chặn luôn nhu cầu mua lặp hợp lệ — trả về đơn cũ đã paid/cancelled như thể vừa tạo

- **Severity:** Medium
- **Location:** Phase 3, section "Implementation Steps #9" + "Success Criteria"
- **Flaw:** Key không có thành phần thời gian/trạng thái: "nếu đã tồn tại thì **trả lại đơn cũ** (không tạo mới)". Không giới hạn vào đơn `pending_payment`. Khách trong cùng hội thoại (widget giữ conversation theo TTL session — có thể sống nhiều ngày) muốn mua lại đúng giỏ hàng đó lần 2 → `create_order` trả về đơn cũ đã `paid`; `get_payment_qr` theo thiết kế "đơn đã paid → báo đã thanh toán, không trả QR" → bot nói với khách "đơn của bạn đã thanh toán rồi" trong khi khách đang muốn đặt đơn mới. Với đơn `cancelled` cũng vậy: khách huỷ rồi đổi ý đặt lại y nguyên → nhận lại mã đơn đã huỷ.
- **Failure scenario:** Khách quen quay lại widget sau 3 ngày (session token TTL dài, hội thoại nối tiếp — chính là feature của P4 bước 11.1), đặt lại đúng combo cũ → bot khẳng định "đơn đã thanh toán" → khách bỏ đi hoặc CSKH phải xử lý tay. Success Criteria P3 còn khoá cứng hành vi sai này thành tiêu chí pass: "Gọi create_order 2 lần với cùng giỏ hàng trong cùng hội thoại → chỉ 1 dòng order".
- **Evidence:** P3 bước 9 nguyên văn; P3 Success Criteria: "chỉ 1 dòng `order`, lần 2 trả lại đúng mã cũ" — không có ngoại lệ theo trạng thái đơn.
- **Suggested fix:** Idempotency chỉ áp cho đơn `pending_payment` còn hiệu lực (hoặc thêm cửa sổ thời gian ngắn, vd 10 phút, vào key). Đơn đã `paid`/`cancelled`/`expired` ⇒ cho tạo đơn mới, kèm câu xác nhận của bot "bạn muốn đặt thêm 1 đơn giống đơn trước?". Sửa luôn success criterion tương ứng.

---

## Finding 10: Chi phí ghi cứng tại thời điểm gọi bằng `config.pricing` — sai giá là sai vĩnh viễn, và mô hình giá phẳng per-1M không biểu diễn được giá bậc thang thực tế

- **Severity:** Medium
- **Location:** Phase 1, section "Cấu trúc agent_config_version.payload" (`pricing`); Phase 2, step 10; Phase 3, step 11; Phase 4 Success Criteria (dashboard)
- **Flaw:** Plan xử lý đúng chuyện "số liệu researcher stale" bằng cách biến giá thành config + verify ở P3, nhưng bỏ sót hệ quả cấu trúc: `llm_usage.cost_usd/cost_vnd` được **tính và đóng băng lúc ghi** bằng giá config hiện hành. Giá config sai/quên cập nhật trong 2 tuần ⇒ 2 tuần dữ liệu chi phí sai không có đường sửa (không có version giá trong `llm_usage`, không có job recompute). Success criterion P4 "tổng chi phí khớp tổng llm_usage, sai lệch 0" chỉ chứng minh **tự nhất quán**, không chứng minh khớp hoá đơn provider. Thêm nữa, schema `pricing` phẳng (`input_per_1m_usd`, `output_per_1m_usd`, `cached_input_per_1m_usd`) không mô hình được giá bậc thang mà chính researcher-01 đã ghi nhận ("cost increases after 200K context") hay giá khác nhau giữa `llm.model` vs `llm.summary_model` vs `fallback_model` — **một bộ giá cho nhiều model**: dùng fallback model là ghi sai chi phí ngay cả khi config "đúng".
- **Failure scenario:** Bật fallback sang model đắt gấp 3 trong 1 ngày sự cố quota → dashboard vẫn tính theo giá model chính → chủ shop tưởng chi phí ổn, không hành động; cuối tháng hoá đơn thật gấp 3 con số dashboard → mất niềm tin vào toàn bộ hệ thống đo (vốn là 1 trong 5 success metrics §11).
- **Evidence:** P1 payload: `pricing: {input_per_1m_usd, output_per_1m_usd, ...}` một bộ duy nhất, trong khi `llm` có tới 3 model id (`model`, `fallback_model`, `summary_model`); P3 bước 11 ghi usage theo "đơn giá từ config.pricing"; P4 success criterion "sai lệch 0" so với chính `llm_usage`.
- **Suggested fix:** (1) `pricing` thành map theo model id (`pricing.models["<model_id>"] = {...}`), fail-fast khi model đang dùng không có giá; (2) lưu kèm `unit_price_snapshot` vào `llm_usage` để audit; (3) thêm bước đối chiếu định kỳ hoá đơn provider vs dashboard vào runbook P7 (mục hiện chưa có).

---

## Ghi chú xuyên suốt

- Plan **có** carry trung thực các caveat lớn của research (Haravan schema/topic UNVERIFIED, Pydantic AI history UNVERIFIED, giá STALE) — vấn đề không phải là giấu, mà là **đánh giá thấp blast radius** (Finding 2, 3) và **để bước verify quá trễ so với vòng phản hồi của bên thứ ba** (Finding 4, 8).
- Một giả định chưa ai kiểm: Haravan có môi trường sandbox/dev thật để "tạo thử 1 đơn tối thiểu" (P3 bước 3) không? Nếu không, verify `POST /orders` đồng nghĩa tạo đơn thật trên shop thật (kích notification, báo cáo doanh thu của merchant). Cần xác nhận trước khi tin vào bước verify này.

## Unresolved questions

1. Haravan có sandbox không, hay verify order = đơn thật trên shop thật?
2. Preview/scenario conversation gắn `channel_id` nào — budget và usage của chúng tính vào đâu?
3. Widget generation chạy ở api process hay worker? (quyết định toàn bộ thiết kế SSE — Finding 5)
4. Meta App Review có chấp nhận screencast từ bot echo không, hay bắt buộc use case thật?
