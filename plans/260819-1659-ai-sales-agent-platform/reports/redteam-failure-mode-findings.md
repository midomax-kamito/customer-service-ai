# Red-team review — Failure Mode Analysis (Murphy's Law)

- Ngày review: 2026-08-19
- Phạm vi: 8 file plan trong `plans/260819-1659-ai-sales-agent-platform/` (plan.md + phase 01–07)
- Góc nhìn: race condition, mất dữ liệu, sự cố dây chuyền (Redis/Haravan/LLM down), lỗ hổng recovery/rollback, poison message, retry storm, partial failure giữa FastAPI / Taskiq worker / Postgres / Redis
- Ghi chú: các quyết định thiết kế trong brainstorm đã được duyệt — findings dưới đây nhắm vào **cách plan thực thi**, không nhắm vào quyết định.

---

## Finding 1: Reservation `committed` bị loại khỏi công thức tồn khả dụng → oversell sau khi tạo đơn

- **Severity:** Critical
- **Location:** Phase 3, section "Requirements → Functional #5" + "Implementation Steps 8–9"; giao với Phase 2 "Luồng dữ liệu — sync"
- **Flaw:** Công thức tồn khả dụng chỉ trừ reservation `held`: "tồn khả dụng = `inventory_quantity` − tổng reservation `held` chưa hết hạn". Khi `create_order` chốt reservation sang `committed`, số lượng đó **biến mất khỏi công thức** nhưng `inventory_quantity` cục bộ không hề bị trừ (không có bước nào trong plan trừ tồn local khi tạo đơn). Tồn chỉ được cập nhật lại khi Haravan sync về — mà đơn chỉ được đẩy sang Haravan khi `paid` (hoặc theo config), và tồn mới chỉ quay về ở lần sync kế tiếp.
- **Failure scenario:** Còn đúng 1 cái áo. Khách A: reserve (held) → create_order (committed). Ngay lập tức tồn khả dụng lại = 1 vì committed không được đếm. Khách B: `check_stock` thấy còn 1 → reserve → create_order thành công. Hai đơn cho 1 món hàng. Cửa sổ lỗi kéo dài từ lúc A tạo đơn đến lúc Haravan biết đơn A và sync tồn về — có thể hàng giờ. Tệ hơn: nếu ai đó "vá" bằng cách trừ tồn local, thì incremental/full sync của P2 **ghi đè** `inventory_quantity` từ Haravan và xoá luôn phần trừ đó (Haravan sync overwrite local state). Success criterion của P3 ("Hai lượt song song đặt biến thể còn đúng 1 cái → 1 thành công... không âm tồn") chỉ test pha `held`, không test pha sau-commit nên CI vẫn xanh.
- **Evidence:** P3 Requirements #5: "tồn khả dụng = `inventory_quantity` − tổng reservation `held` chưa hết hạn"; P3 step 9: "chốt reservation" — không có bước trừ tồn; P2 step 8: sync upsert product + variants (bao gồm `inventory_quantity`) không loại trừ phần đã bán local.
- **Suggested fix:** Định nghĩa lại tồn khả dụng = `inventory_quantity` (theo Haravan) − reservation `held` còn hạn − reservation `committed` của đơn **chưa được phản ánh trên Haravan** (chưa pushed hoặc pushed nhưng chưa sync về). Thêm test song song ở pha sau-commit vào test matrix P3.

## Finding 2: Trạng thái đơn `expired` không bao giờ đạt tới được + race "khách trả tiền sau khi hết hạn giữ hàng" chưa được xử lý

- **Severity:** High
- **Location:** Phase 3, section "Bảng thêm mới (migration 0003)" (enum `order.status`), "Requirements #11" (danh sách cron), "Luồng webhook SePay"
- **Flaw:** Enum `order.status` có `expired` nhưng **không cron/task/flow nào trong plan set nó** — cron chỉ gồm `expire_reservations`, `push_order_to_haravan` retry, `rollup_usage`. Đồng thời webhook SePay update `WHERE status='pending_payment'` — nghĩa là đơn không bao giờ hết hạn, và tiền đến muộn vẫn flip đơn sang `paid` dù reservation đã expire và hàng đã bán cho người khác.
- **Failure scenario:** TTL giữ hàng 15 phút. Khách tạo đơn, không trả. Phút 15: cron trả tồn (reservation `expired`), món cuối cùng được bot bán cho khách khác. Phút 40: khách cũ chuyển khoản → webhook thấy đơn vẫn `pending_payment` → đơn thành `paid` nhưng **không còn hàng** → đẩy Haravan một đơn không giao được. Nhánh ngược lại: nếu về sau ai đó thêm cron expire đơn mà không dùng guarded update (`WHERE status='pending_payment'`), cron có thể ghi đè `paid` → `expired` (TOCTOU với webhook). Ngoài ra `unmatched`/`partial` (tiền đã vào tài khoản) chỉ nằm chờ ở màn đối soát pull-based của P4 — không có notify chủ động nào được plan (notify chỉ định nghĩa cho handoff/budget).
- **Evidence:** P3 migration 0003: `status (pending_payment|paid|cancelled|expired)`; P3 Requirements #11 (cron) không có expire đơn; webhook step 4: "UPDATE order SET status='paid' WHERE id=? AND status='pending_payment'".
- **Suggested fix:** Định nghĩa vòng đời đơn: TTL đơn (config), cron expire đơn với guarded update; webhook khi khớp đơn `expired` → nhánh riêng: re-validate tồn, nếu còn thì phục hồi đơn, nếu hết → đánh dấu cần CSKH xử lý + notify. Thêm alert cho `payment_transaction.status IN ('unmatched','partial')`.

## Finding 3: Ngữ nghĩa hàng đợi at-most-once, không có DLQ/poison policy, và Redis là điểm chết tương quan của cả đường chính lẫn lưới an toàn

- **Severity:** High
- **Location:** Phase 1, step 18 ("`ListQueueBroker` Redis"); Phase 3, step 20 (`notify_handoff`); Phase 5, "Non-functional" + step 14; Phase 7 test matrix
- **Flaw:** `ListQueueBroker` (Redis list) là at-most-once: worker BRPOP task rồi chết giữa chừng ⇒ task mất. Plan chỉ dựng lưới an toàn cho **một** loại task (tin nhắn inbound, qua cron `retry_unanswered`). Các task side-effect khác không có đường quét lại: `notify_handoff` mất ⇒ CSKH không bao giờ được báo, khách ngồi chờ vô hạn (không có cron quét `handoff_event WHERE notified_at IS NULL`); `embed_products` mất ⇒ sản phẩm không có embedding, bot không tìm thấy, không gì tự phát hiện (re-embed là thao tác tay). Không chỗ nào định nghĩa retry policy của Taskiq, số lần tối đa, hay dead-letter queue cho poison message (task crash lặp vô hạn). Cuối cùng: broker, scheduler (chạy chính cron `retry_unanswered`), Redis lock, rate limit, config cache đều nằm trên **cùng một Redis** — Redis chết thì đường chính chết **cùng lúc** với lưới an toàn; P7 chỉ có mục "tắt Redis" trong test thủ công, không có thiết kế hành vi suy giảm.
- **Failure scenario:** Deploy restart worker đúng lúc nó vừa nhận `notify_handoff` → task bay hơi → hội thoại `handoff_pending` treo, khách bực bỏ đi. Hoặc: một payload Meta dị dạng vượt qua parser, task `process_inbound_message` crash → Taskiq retry (mặc định?) → crash lặp → chiếm worker (poison), không ai biết vì không có DLQ + alert.
- **Evidence:** P1 step 18: "`ListQueueBroker` Redis + result backend"; P5 non-functional chỉ nói tới tin nhắn: "cron quét tin `user` chưa có phản hồi"; toàn bộ 7 file không xuất hiện khái niệm dead-letter / max-retry cho Taskiq.
- **Suggested fix:** Mọi task có side-effect phải có trạng thái trong Postgres (pattern `haravan_push_status` đã có) + cron quét lại: áp cho notify_handoff, embed_products. Định nghĩa retry/max-attempts/DLQ cho Taskiq ở P1. Viết mục "Redis down degradation" (webhook vẫn ghi DB + trả 200, xử lý dồn khi Redis sống lại) thay vì chỉ test thủ công ở P7.

## Finding 4: Widget: kênh truyền token từ worker sang SSE endpoint không được thiết kế; "preview = production" chỉ đúng ở tầng config, sai ở tầng runtime

- **Severity:** Critical
- **Location:** Phase 4, section "Luồng — widget" (bước 2–3) + Risk "Preview chạy khác production"; đối chiếu Phase 3 step 15 và Phase 5 step 13
- **Flaw:** Widget: `POST /api/widget/messages` "ghi message(role=user) rồi **enqueue xử lý**", sau đó client `GET /api/widget/stream?message_id=...` nhận SSE. Vậy LLM chạy trong **worker**, còn SSE nằm ở **API process** — plan không định nghĩa cơ chế chuyển token giữa hai process (Redis pub/sub? stream? polling?), không có replay/Last-Event-ID, không xử lý client connect muộn (sau khi `done` đã phát) hoặc không bao giờ connect. Đồng thời tồn tại 3 ngữ cảnh chạy orchestrator: inline trong API (`/api/internal/chat` — P3/preview), worker→Meta send (P5), worker→??? (widget). Cam kết "Preview **bắt buộc** gọi cùng orchestrator" chỉ cover nguồn config, không cover execution path — bug chỉ xảy ra ở worker (DB session lifecycle trong Taskiq, serialize tool event, Redis lock) sẽ không bao giờ lộ ở preview.
- **Failure scenario:** Khách gửi tin, worker nhặt task nhanh, phát token qua pub/sub (fire-and-forget) **trước khi** client kịp mở SSE → toàn bộ token rơi vào hư không → widget hiện "đang gõ..." vĩnh viễn dù câu trả lời đã nằm trong DB. Hoặc mạng mobile rớt SSE giữa chừng → reconnect không có Last-Event-ID → mất nửa câu. Đây là luồng khách thật đầu tiên của hệ thống — hỏng là hỏng ngay mặt tiền.
- **Evidence:** P4 "Luồng — widget" bước 2–3 (enqueue rồi SSE riêng, không nói transport); P4 Risk table: "Preview bắt buộc gọi cùng orchestrator, chỉ khác `config_version_id`" — không nhắc khác biệt API-process vs worker-process.
- **Suggested fix:** Chốt thiết kế transport ngay trong plan P4: ví dụ Redis Stream key theo `message_id`, worker XADD, SSE endpoint XREAD từ 0 (replay được, connect muộn vẫn đủ token), TTL dọn key; hoặc đơn giản hoá: widget chạy inline trong API process như `/api/internal/chat` (KISS, cùng path với preview thật sự). Thêm test "connect sau khi done" + "reconnect giữa chừng" vào test matrix.

## Finding 5: Webhook Meta — biên transaction giữa dedup (`inbound_event`) và ghi `message` không được định nghĩa → retry của Meta bị nuốt, mất tin vĩnh viễn

- **Severity:** High
- **Location:** Phase 5, section "Requirements → Functional #2" + Implementation Steps 6–7
- **Flaw:** Chuỗi "verify → dedup → ghi message → enqueue → trả 200" không nói rõ dedup-insert và message-insert nằm cùng transaction hay tách, và enqueue trước hay sau commit. Nếu `inbound_event` commit riêng (cách tự nhiên để bắt unique violation sạch sẽ) rồi process crash trước khi `message` được commit ⇒ Meta retry cùng `mid` → dedup nuốt → trả 200 → **tin của khách mất vĩnh viễn**. Lưới an toàn `retry_unanswered` bó tay vì nó quét `message(role=user)` chưa có phản hồi — mà dòng message chưa từng tồn tại. Chiều ngược lại: enqueue trước khi commit ⇒ worker đọc message chưa commit → not found → task fail/poison.
- **Failure scenario:** Deploy restart api container đúng lúc đang xử lý webhook: `inbound_event` đã commit, `message` chưa. Meta retry 3 lần, cả 3 đều bị dedup chặn. Khách hỏi "còn hàng không?" — không bao giờ được trả lời, không log lỗi, không alert, không dấu vết ngoài một dòng `inbound_event` mồ côi.
- **Evidence:** P5 step 6–7: "insert `inbound_event(...)`; vi phạm unique ⇒ bỏ qua, trả 200" — không có từ nào về transaction boundary hay thứ tự enqueue/commit trong cả file.
- **Suggested fix:** Ghi rõ trong plan: `inbound_event` + upsert `conversation` + `message` trong **một** transaction; enqueue **sau** commit; cron `retry_unanswered` quét thêm `inbound_event` không có `message` tương ứng để tự chữa.

## Finding 6: SePay retry cạn (7 lần / 5 giờ) = mất giao dịch vĩnh viễn — không có đường import/đối soát lại từ nguồn

- **Severity:** High
- **Location:** Phase 3, section "Luồng webhook SePay" (bước 5) + "Rollback plan"; Phase 4 màn đối soát
- **Flaw:** Plan quy định "lỗi khác → 500 để SePay thử lại" và tự ghi nhận "SePay retry 7 lần trong 5 giờ... rồi bỏ và giao dịch mất dấu" — nhưng **không thiết kế đường bù**: không có job kéo danh sách giao dịch từ SePay, không có endpoint admin "ghi nhận thanh toán tay", không có import sao kê. Màn đối soát P4 chỉ lọc trên `payment_transaction` **đã ghi được** — giao dịch chưa từng vào DB thì màn đối soát mù hoàn toàn.
- **Failure scenario:** DB hỏng/migration kẹt 6 tiếng (hoàn toàn nằm trong RTO 2h + đêm không ai trực). Trong 6 tiếng đó 4 khách chuyển khoản. SePay cạn retry, bỏ. Hệ thống sống lại: 4 đơn treo `pending_payment` vĩnh viễn, bot tiếp tục nhắc khách "vui lòng thanh toán", khách đã trả tiền → khiếu nại. Không truy vấn nào trong hệ thống phát hiện được vì dữ liệu chưa bao giờ tồn tại.
- **Evidence:** P3 rollback plan: "nếu không SePay retry 7 lần rồi bỏ và giao dịch mất dấu" — rủi ro được thừa nhận nhưng không có mitigation ở bất kỳ phase nào; P3 Requirements #7 và P4 Req #8 chỉ xoay quanh webhook + bảng đã ghi.
- **Suggested fix:** Thêm vào P3 hoặc P7: (a) endpoint admin "ghi nhận thanh toán thủ công" (tạo `payment_transaction` nguồn `manual`, audit đầy đủ); (b) nếu SePay có API liệt kê giao dịch → cron đối soát định kỳ so `sepay_transaction_id`; (c) alert đơn `pending_payment` quá X giờ.

## Finding 7: Deploy/rollback có lỗ: deploy.sh thiếu bước backup trước migrate (mâu thuẫn với chính risk table), cửa sổ old-code/new-schema, rollback code chạy lại `upgrade head`

- **Severity:** High
- **Location:** Phase 7, Implementation Steps 5 + "Risk Assessment" + "Rollback plan (cấp hệ thống)" mục 3–4
- **Flaw:** (1) Risk table ghi mitigation cho "Migration lỗi trên dữ liệu thật" là "Backup **ngay trước** khi deploy", nhưng step 5 định nghĩa deploy.sh = "kéo code/image → `alembic upgrade head` → restart → smoke test" — **không có bước backup**; mitigation nằm ngoài quy trình tự động là mitigation không tồn tại lúc 2 giờ sáng. (2) Thứ tự "migrate rồi mới restart" tạo cửa sổ api/worker cũ chạy trên schema mới; worker đang xử lý task giữa chừng không được nhắc tới. (3) Rollback code = "`git checkout <tag trước>` + `deploy.sh`" → deploy.sh của tag cũ chạy `alembic upgrade head` với code cũ trên DB đã ở schema mới hơn → alembic no-op, hệ thống chạy **code cũ + schema mới** mà plan không đặt ra kỷ luật expand/contract (migration phải backward-compatible ít nhất 1 phiên bản) để bảo đảm tổ hợp này an toàn.
- **Failure scenario:** Deploy P6 lên prod: migration 0005 đổi/thêm ràng buộc; trong 30 giây trước restart, worker cũ ghi `order` không có `is_test` theo code path mới kỳ vọng → lỗi lệch dữ liệu. Deploy hỏng, thao tác rollback theo runbook → code P5 chạy trên schema P6 → query cũ dính cột/index mới thì thoát được, nhưng không ai đã kiểm chứng — và bản backup gần nhất là... 6 tiếng trước vì deploy.sh không backup.
- **Evidence:** P7 step 5 (chuỗi deploy không có backup) vs P7 risk table dòng 1 ("Backup ngay trước khi deploy"); rollback plan mục 3: "git checkout <tag trước> + deploy.sh".
- **Suggested fix:** deploy.sh bắt buộc: `backup-db.sh` → stop worker → migrate → start api/worker mới → smoke test, fail thì in lệnh restore. Thêm luật vào plan: migration phải backward-compatible với release liền trước (expand/contract); rollback runbook ghi rõ "chỉ rollback về tag có schema tương thích".

## Finding 8: Redis lock theo conversation — không định nghĩa hành vi với tin nhắn thứ 2 (case phổ biến nhất), không TTL/renewal

- **Severity:** Medium
- **Location:** Phase 3, Implementation Steps 14 ("Khoá theo `conversation_id` bằng Redis lock để 2 tin nhắn liên tiếp không chạy chồng")
- **Flaw:** Khách nhắn 3 câu ngắn liên tiếp là hành vi **mặc định** trên Messenger, không phải edge case. Plan không nói tin thứ 2 sẽ: chờ lock (chiếm worker slot suốt thời gian LLM chạy × số tin), bị bỏ (chỉ được cứu bởi cron `retry_unanswered` 5 phút sau — độ trễ không chấp nhận được), hay được gom (coalesce). Cũng không có TTL/renewal cho lock: TTL ngắn hơn một lượt LLM+tools (dễ >30s) thì lock rơi giữa chừng → 2 lượt chạy chồng đúng cái nó phải chặn; không TTL thì worker crash giữ lock → hội thoại đóng băng vĩnh viễn.
- **Failure scenario:** Khách: "còn size M không" / "màu đen nha" / "ship về quận 7". Tin 1 đang chạy LLM 20s. Tin 2, 3 đến — nếu drop: bot trả lời tin 1 rồi im, 5 phút sau cron dựng lại tin 2 với ngữ cảnh đã lệch; nếu chờ: 3 worker slot bị một khách chiếm, chat burst 20 khách là cạn worker.
- **Suggested fix:** Chốt trong plan: lock có TTL > max turn time + renewal; tin đến khi đang xử lý được ghi DB và **gom vào lượt kế tiếp** (sau khi lock nhả, xử lý mọi tin user chưa trả lời trong 1 lượt LLM duy nhất — vừa đúng UX vừa tiết kiệm token).

## Finding 9: Fallback provider giữa chừng có thể chạy lại tool có side effect (reserve_stock không idempotent) + số phận lượt bị đứt không được định nghĩa

- **Severity:** Medium
- **Location:** Phase 3, Implementation Steps 11 ("có fallback provider khi lỗi/quota") + "Hợp đồng tool"
- **Flaw:** Gateway có fallback khi primary lỗi/quota, nhưng plan không giới hạn **thời điểm** fallback được phép kích hoạt so với tool execution. `create_order` có idempotency key, nhưng `reserve_stock` thì không. Cũng không định nghĩa: khi stream đứt sau khi đã phát n token — message assistant dở dang có được lưu không, `bot_reply_count` có tăng không, `llm_usage` của lần gọi fail có ghi không (provider vẫn tính tiền).
- **Failure scenario:** Primary provider chạy tới tool call: `reserve_stock` 2 cái áo → thành công (state đã đổi) → provider 429 giữa stream → gateway fallback chạy lại từ đầu → model mới lại gọi `reserve_stock` 2 cái nữa → 4 cái bị giữ, khách khác thấy hết hàng oan trong suốt TTL. Trong đợt LLM outage diện rộng (429 hàng loạt), pattern này nhân lên thành kho "ảo hết hàng".
- **Evidence:** P3 step 11 chỉ có một mệnh đề "có fallback provider khi lỗi/quota"; bảng tool: `reserve_stock` không có idempotency, khác `create_order` (Requirements #6).
- **Suggested fix:** Quy định fallback chỉ trước first-token/tool-call đầu tiên; lượt đứt sau tool-call → không tự retry, trả thông điệp lỗi nhẹ + giữ nguyên state; `reserve_stock` idempotent theo `(conversation_id, giỏ chuẩn hoá)` (upsert thay reservation cũ). Ghi rõ quy tắc persist cho lượt abort (usage vẫn ghi, message đánh dấu incomplete).

## Finding 10: Full sync `mark_missing_inactive` không có mutex và không có ngưỡng an toàn → sản phẩm đang bán bị ẩn oan, âm thầm

- **Severity:** Medium
- **Location:** Phase 2, "Luồng dữ liệu — sync" + Implementation Steps 8; Requirements #8–9 (cron + nút "sync ngay" + webhook)
- **Flaw:** Ba nguồn kích sync (cron incremental, nút "sync ngay", webhook tuỳ chọn) không có mutual exclusion. Full sync đánh `is_active=false` cho mọi dòng "không được chạm" trong run — trong khi phân trang trên dataset đang thay đổi (Haravan sắp theo `updated_at`, sản phẩm đổi trang giữa 2 request) có thể **bỏ sót** sản phẩm; sync chạy chồng làm tập "được chạm" nhiễu thêm. Không có ngưỡng an toàn kiểu "nếu sắp deactivate >N% catalog thì abort". Ngoài ra, một lần Haravan trả lỗi giữa full sync (đứt trang 3/10) mà vẫn chạy `mark_missing_inactive` thì 70% catalog bị ẩn.
- **Failure scenario:** Nhân viên bấm "sync ngay" (full) đúng lúc cron full sync 2h sáng đang chạy trang 4. Sản phẩm X được run A chạm lúc T1, nhưng run B bắt đầu sau, kết thúc trước, gọi `mark_missing_inactive(started_at_B)` với tập touched thiếu X → X `is_active=false`. Bot ngừng chào X, không lỗi, không alert; doanh số món chạy nhất tụt cho tới full sync hôm sau — kiểu lỗi "im lặng" khó truy nhất.
- **Evidence:** P2 step 8: "nếu `mode=full` gọi `mark_missing_inactive(started_at)`" — không có lock; Requirements #8/#9 tạo ra 3 đường kích sync độc lập; risk table P2 không có dòng nào về sync chạy chồng.
- **Suggested fix:** Advisory lock (Postgres `pg_advisory_lock` hoặc Redis) "một sync tại một thời điểm, request sau xếp hàng/từ chối"; chỉ deactivate khi run hoàn tất **không lỗi trang nào**; deactivate theo diff tập ID đầy đủ + ngưỡng abort (ví dụ >20% catalog sắp bị ẩn ⇒ dừng, alert, chờ người duyệt — ngưỡng là config).

---

## Tổng kết mức độ

| # | Finding | Severity |
|---|---|---|
| 1 | Committed reservation thoát khỏi công thức tồn → oversell | Critical |
| 4 | Widget SSE thiếu transport worker→API; preview ≠ production runtime | Critical |
| 2 | `order.expired` không đạt tới được + race trả-tiền-muộn | High |
| 3 | Queue at-most-once, không DLQ, Redis = điểm chết tương quan | High |
| 5 | Dedup Meta nuốt retry khi crash giữa chừng → mất tin vĩnh viễn | High |
| 6 | SePay cạn retry = mất giao dịch, không có đường import bù | High |
| 7 | deploy.sh thiếu backup, cửa sổ old-code/new-schema, rollback lủng | High |
| 8 | Lock hội thoại: tin nhắn liên tiếp + TTL không định nghĩa | Medium |
| 9 | Fallback LLM chạy lại tool side-effect; reserve_stock không idempotent | Medium |
| 10 | Full sync mark-inactive không mutex/ngưỡng an toàn | Medium |

## Câu hỏi chưa giải quyết

1. Widget stream transport (Finding 4) là quyết định kiến trúc — cần chốt trước khi P3 khoá hợp đồng SSE (P3 Next Steps đang chốt tên event mà chưa chốt transport).
2. Ai/tầng nào là chủ sở hữu con số tồn kho "khả dụng" cuối cùng khi Haravan và local lệch nhau (Finding 1) — cần một câu trả lời duy nhất ghi vào plan, không để mỗi service tự suy.
