# Red Team — Phân xử tổng hợp (4 reviewer)

- Ngày: 2026-08-19
- Nguồn: redteam-security-adversary / redteam-failure-mode / redteam-assumption-destroyer / redteam-scope-complexity findings.md
- Thô: 37 finding → gom còn 15 nhóm (lọc trùng). Điểm hội tụ nhiều reviewer = độ tin cao.

## Bảng phân xử

| # | Nhóm | Sev | Reviewer hội tụ | Phân xử | Áp vào |
|---|---|---|---|---|---|
| C1 | Oversell: reservation `committed` không bị trừ khỏi tồn khả dụng; sync Haravan đè tồn đã bán | Critical | Failure F1 + Assumption F2 | Accept | P2, P3 |
| C2 | Preview/scenario chạy pipeline thật giữ tồn/tạo đơn THẬT; cách ly `is_test` tới P6 mới có, `reserve_stock` không được chặn | Critical | Assumption F1 + Security F7 (+Scope F1) | Accept | P3, P4 |
| C3 | Widget "enqueue rồi stream" — không thiết kế vận chuyển token worker→API | Critical | Failure F4 + Scope F2 + Assumption F5 | Accept | P3, P4 |
| C4 | Role `editor` publish được `payment.account_number`/`pricing`/`llm.model` — không tách quyền | Critical | Security F1 | Accept | P1, P4 |
| C5 | Webhook SePay giả/lạc tài khoản vẫn flip `paid` — không cross-check tài khoản nhận, cho Basic auth yếu | Critical | Security F2 | Accept | P3 |
| H6 | Prompt injection gián tiếp qua catalog/KB (chỉ phòng đường giá) | High | Security F3 | Accept | P2, P3, P6 |
| H7 | PII + dữ liệu bank plaintext lưu vĩnh viễn, backup mã hoá tuỳ chọn (PDPD NĐ13/2023); Fernet không có key rotation | High | Security F4 + F5 | Accept | P1, P7 |
| H8 | Queue at-most-once, không DLQ/poison; Redis là điểm chết tương quan (đường chính + lưới cứu hộ) | High | Failure F3 | Accept | P1, P3, P5, P7 |
| H9 | Vòng đời đơn hở: `expired` là state chết, không TTL đơn; trả tiền sau hết hạn vẫn `paid`; SePay cạn retry = mất giao dịch, không đường đối soát lại | High | Failure F2 + F6 + Scope F7 | Accept | P3, P4 |
| H10 | Webhook Meta: biên transaction dedup vs ghi `message` không định nghĩa → mất tin vĩnh viễn | High | Failure F5 | Accept | P5 |
| H11 | Deploy/rollback hở: không backup trước migrate, cửa sổ old-code/new-schema, rollback chạy `upgrade head`, thiếu kỷ luật expand/contract | High | Failure F7 | Accept | P7 |
| H12 | Verify LLM quá hẹp: spike Pydantic AI chỉ test history (bỏ usage-in-stream/trích tool-call/fallback); prompt caching thành cờ no-op; cost đóng băng theo 1 bộ giá phẳng | High | Assumption F3 + Scope F3 + Assumption F10 | Accept | P1, P3, P7 |
| H13 | Meta App Review thiếu tiên quyết: HTTPS công khai trước P7, privacy policy, data-deletion callback; screencast echo-stub dễ bị reject; IG Conversation Routing scope chưa rõ, success criteria P5 viết như chắc chắn | High | Assumption F4 + F8 | Accept | P1, P2, P5 |
| H14 | RAG tiếng Việt không có cổng đánh giá: không golden set, thiếu ca không dấu/SKU, `min_similarity` không calibrate | High | Assumption F6 | Accept | P2 |
| H15 | Effort 216h phi thực tế; P4 nhồi 11 trang SPA + widget + 7 router vào 40h; lịch không cộng giờ chờ bên thứ ba | High | Scope F1 + Assumption F7 | Accept (split P4) | plan.md, P4 |

## Nhóm Medium (batch accept — simplify/spec-gap)

| # | Nhóm | Sev | Reviewer | Phân xử |
|---|---|---|---|---|
| M16 | Rate-limit fail-open route đọc + order-lookup brute-force (IP-only, mã 6 ký tự) | Med | Security F6 + F8 | Accept: order-lookup fail-closed + đếm sai theo đơn ở DB + tăng độ dài mã default |
| M17 | Redis lock/conversation: hành vi tin thứ 2 không định nghĩa, thiếu TTL/renewal | Med | Failure F8 | Accept: TTL > max turn + renewal; gom tin chưa xử lý vào 1 lượt (đúng UX + tiết kiệm token) |
| M18 | Auto-failover LLM vượt "đổi provider bằng config"; `reserve_stock` không idempotent | Med | Scope F6 + Failure F9 | Accept (cut): bỏ auto-failover khỏi P3; provider chết = xin lỗi + handoff; giữ gateway interface để đổi bằng config |
| M19 | Full sync `mark_missing_inactive` không mutex, không ngưỡng an toàn | Med | Failure F10 | Accept: advisory lock 1-sync; chỉ deactivate khi run xong không lỗi; ngưỡng abort config |
| M20 | Config cache 3 tầng (process+Redis+pubsub) cho deploy 1 instance; test đa-instance bị bỏ | Med | Scope F4 | Accept (simplify): bỏ process cache + pubsub; Redis cache + DELETE key trong publish |
| M21 | Migration 0001 front-load cột P5/P6 trước bước verify của phase tiêu thụ | Med | Scope F5 | Accept-modified: giữ cột rẻ/chắc (`last_customer_message_at`); dời cột cơ chế handoff (`messenger_takeover_app_id`...) sang P5 sau verify; rating cột sang P6 |
| M22 | `channel_daily_usage` upsert realtime CHỒNG cron `rollup_usage` → nguy cơ đếm đôi | Med | Scope F8 | Accept: chọn 1 — upsert realtime là nguồn duy nhất (bỏ cron) HOẶC cron chỉ reconcile+alert, không ghi |
| M23 | Per-workspace timezone = máy móc multi-tenant vượt "1 cột workspace_id" | Med | Scope F9 | Accept: giữ cột workspace_id; timezone = 1 config global qua 1 helper |
| M24 | `idempotency_key=hash(conv+giỏ)` chặn mua lặp hợp lệ (trả về đơn paid/cancelled) | Med | Assumption F9 | Accept: idempotency chỉ áp đơn `pending_payment` còn hiệu lực; paid/cancelled/expired → cho tạo mới + bot xác nhận |

## Ghi chú phân xử
- Không bác finding nào — cả 37 đều là hardening thật hoặc simplify hợp lý dưới HOLD scope.
- M21 là accept-modified: planner cố ý front-load để tránh churn migration, nhưng reviewer đúng ở chỗ cột phụ thuộc cơ chế handoff (đổi 8/2026, còn đổi tiếp) không nên thiết kế trước bước verify P5. Thoả hiệp: giữ cột rẻ + chắc, dời cột rủi ro.
- Câu chưa ai kiểm: Haravan có sandbox không — nếu không, "verify POST /orders trên tài khoản dev" = tạo đơn thật trên shop thật (thêm vào unresolved).
