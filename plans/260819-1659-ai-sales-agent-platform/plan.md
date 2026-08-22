---
title: "AI Sales Agent Platform"
description: "Multi-channel Vietnamese AI sales agent: RAG catalog, auto order + payment, dynamic config with draft/preview/publish, FB/IG + web widget"
status: in-progress
priority: P1
effort: 240h
branch: main (local, chưa có remote)
tags: [feature, backend, frontend, database, api, auth]
blockedBy: []
blocks: []
created: 2026-08-19
---

# AI Sales Agent Platform — Kế hoạch triển khai

## Tổng quan

- Xây lại `stock-order-rag` (Next.js MVP, `D:\MyProject\rag`) thành nền tảng production bằng Python: tư vấn → giữ hàng → lên đơn → VietQR → đối soát tự động.
- Đa kênh: web widget + Facebook Messenger + Instagram DM; adapter chừa chỗ Zalo OA / TikTok.
- Mọi giá trị nghiệp vụ (prompt, quy tắc, ngưỡng token, model id, đơn giá token, budget, TTL giữ hàng) nằm trong DB config có version: draft → preview → publish → rollback. **Không hardcode giá trị nghiệp vụ.**
- Nguồn thiết kế đã duyệt: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md`. **Phạm vi = HOLD** — không tự mở rộng, không tự cắt.
- Repo đã `git init` (account `midomax-hoa`, `dev03@midomax.vn`, chưa có remote — chờ tên repo). Deploy đích: Docker Compose + Caddy trên VPS. Timezone dữ liệu: UTC (`timestamptz`), hiển thị Asia/Saigon.

## Kiến trúc tóm tắt

```
FB/IG webhook + Web widget (SSE)  →  channel adapter (chuẩn hoá message)
   → agent orchestrator: guard (keyword/smalltalk/budget/max_replies) → history+summary → RAG → Pydantic AI + tools
   → LLM gateway (provider/model đọc từ config DB)
   → PostgreSQL 16 + pgvector  (nguồn sự thật: config, catalog, hội thoại, đơn, thanh toán, usage)
Worker Taskiq + Redis (cron): sync Haravan, embed, hết hạn giữ hàng, đẩy đơn Haravan, reset budget, notify
Admin React (Vite) SPA + widget JS  →  FastAPI (/api/admin, /api/widget, /api/webhooks)
Deploy: Docker Compose + Caddy (HTTPS tự động) trên VPS
```

## Các phase

| # | Phase | File | Effort | Trạng thái |
|---|---|---|---|---|
| 1 | Nền móng: skeleton, schema, auth, config engine | [phase-01-foundation-skeleton-auth-config-engine.md](./phase-01-foundation-skeleton-auth-config-engine.md) | 40h | **done (2026-08-20)** — trừ track Meta (vận hành) |
| 2 | Đồng bộ catalog Haravan + RAG embeddings | [phase-02-catalog-sync-rag-embeddings.md](./phase-02-catalog-sync-rag-embeddings.md) | 28h | **done (2026-08-20)** — cổng H14 đạt (94,4% có dấu / 90% không dấu); còn Meta dev-mode (vận hành) |
| 3 | Lõi agent + đơn hàng + thanh toán | [phase-03-agent-core-orders-payment.md](./phase-03-agent-core-orders-payment.md) | 40h | **done (2026-08-21)** — 4/4 cổng verify PASS; **TTFT < 2s KHÔNG đạt** (đo 10,3s), xử lý ở P4/P7 |
| 4a | Admin core: config editor+preview, KB, dashboard (loại preview), widget embed | [phase-04-admin-portal-web-widget.md](./phase-04-admin-portal-web-widget.md) (Track A) | 28h | **done (2026-08-21)** — còn kiểm thử thủ công trên trình duyệt thật |
| 4b | Admin mở rộng: Hội thoại+rating, Đơn hàng, Đối soát, Kênh, User | [phase-04-admin-portal-web-widget.md](./phase-04-admin-portal-web-widget.md) (Track B) · [phase-04b-remaining-user-api-and-admin-pages.md](./phase-04b-remaining-user-api-and-admin-pages.md) | 36h | **done (2026-08-21)** — backend đủ (hội thoại+rating, đơn+đối soát, user), 6 trang React đã lắp và kiểm tay trên trình duyệt. Báo cáo: `reports/phase-04b-260821-1411-user-api-and-admin-pages.md` |
| 5 | Kênh Facebook/Instagram + bàn giao CSKH | [phase-05-meta-channels-handoff.md](./phase-05-meta-channels-handoff.md) | 24h | ✅ xong phần kỹ thuật (còn E2E dev mode) |
| 6 | Vòng training + máy chạy kịch bản | [phase-06-training-loop-scenario-runner.md](./phase-06-training-loop-scenario-runner.md) | 24h | **done (2026-08-22)** — 560 tests PASS; load test concurrency + LLM thật chưa chạy (pending) |
| 7 | Hardening + deployment | [phase-07-hardening-deployment.md](./phase-07-hardening-deployment.md) | 20h | **partial (2026-08-22)** — code/test complete (12/15 items, 604 tests pass); VPS verification pending (load test, drill, acceptance) |

## Phụ thuộc chính

- P1 chặn tất cả (schema + config resolver + auth là nền của mọi module).
- P2 cần P1 (migration, worker, config `embedding.*`, `rag.*`).
- P3 cần P2 (RAG search + catalog thật để tool `search_products`/`check_stock` chạy).
- P4a cần P3 (preview chat chạy đúng pipeline production; dashboard cần bảng `llm_usage`). P4b cần P4a (dùng chung shell + data-table); có thể chạy song song hoặc sau P5.
- P5 cần P3 (adapter cắm vào orchestrator); nghiệm thu P5 bằng **dev mode 25 tester** (App Review không nằm trên đường găng — validate 2026-08-19).
- P6 cần P4b (UI chấm điểm) + P3 (pipeline thật để chạy kịch bản). Cách ly side-effect preview/scenario đã landed ở P3+P4a — P6 chỉ tiêu thụ, không retrofit.
- P7 cần tất cả.
- **Track Meta song song từ P1:** tạo app → business verification → dev mode 25 tester (chạy suốt P3–P6). **Nộp App Review dời tới P7** (validate 2026-08-19: dev mode trước, duyệt sau).

## Song song hoá & sở hữu file

- P1→P3 tuần tự, 1 người/thời điểm (đụng cùng model + migration).
- P4 tách 2 track không đụng file nhau: `admin/**` (SPA) và `widget/**` + `src/channels/web/**`.
- P6 tách: `src/training/**` (backend) vs `admin/src/pages/training/**`.
- Quy tắc cứng: 2 track song song **không được sửa cùng 1 file**; migration Alembic luôn tuần tự (1 head duy nhất).

## Success metrics

Theo brainstorm §11 — nghiệm thu ở P7: config đổi không cần deploy (preview + rollback được); 1 hội thoại chốt đơn end-to-end trên web widget và Messenger; handoff đúng ngưỡng config + notify; dashboard token/chi phí theo ngày/kênh; CI pytest xanh không gọi LLM thật; 0 nợ nghiêm trọng dự án cũ còn tồn.

## Red Team Review

### Session — 2026-08-19
**Findings:** 24 (24 accepted, 0 rejected) — 4 reviewer (security, failure-mode, assumption, scope)
**Severity:** 5 Critical, 10 High, 9 Medium
**Nguồn phân xử:** `reports/redteam-adjudication-consolidated.md` (chi tiết ở 4 file `redteam-*-findings.md`)

| # | Finding | Severity | Disposition | Applied To |
|---|---------|----------|-------------|------------|
| C1 | Oversell: reservation `committed` không trừ khỏi tồn khả dụng; sync đè tồn đã bán | Critical | Accept | P2, P3 |
| C2 | Preview/scenario chạy pipeline thật giữ tồn/tạo đơn thật; cách ly `is_test` quá trễ | Critical | Accept | P3, P4, P6 |
| C3 | Widget "enqueue rồi stream" — không thiết kế vận chuyển token worker→API | Critical | Accept | P3, P4 |
| C4 | Role `editor` publish được `payment.account_number`/`pricing`/`llm.model` — không tách quyền | Critical | Accept | P1, P4 |
| C5 | Webhook SePay giả/lạc tài khoản vẫn flip `paid` — không cross-check tài khoản nhận | Critical | Accept | P3 |
| H6 | Prompt injection gián tiếp qua catalog/KB (chỉ phòng đường giá) | High | Accept | P2, P3, P6 |
| H7 | PII + bank plaintext lưu vĩnh viễn, backup mã hoá tuỳ chọn (PDPD NĐ13); Fernet không rotation | High | Accept | P1, P7 |
| H8 | Queue at-most-once, không DLQ/poison; Redis điểm chết tương quan | High | Accept | P1, P3, P5, P7 |
| H9 | Vòng đời đơn hở: `expired` không đạt tới; trả tiền sau hết hạn vẫn `paid`; SePay cạn retry | High | Accept | P3, P4 |
| H10 | Webhook Meta: biên transaction dedup vs ghi `message` → mất tin vĩnh viễn | High | Accept | P5 |
| H11 | Deploy/rollback hở: không backup trước migrate, cửa sổ old-code/new-schema | High | Accept | P7 |
| H12 | Verify LLM quá hẹp; prompt caching no-op; cost đóng băng theo 1 bộ giá phẳng | High | Accept | P1, P3, P7 |
| H13 | Meta App Review thiếu tiên quyết: HTTPS công khai, privacy policy, data-deletion | High | Accept | P1, P2, P5 |
| H14 | RAG tiếng Việt không có cổng đánh giá (golden set, không dấu/SKU, `min_similarity`) | High | Accept | P2 |
| H15 | Effort 216h phi thực tế; P4 nhồi quá tải trong 40h | High | Accept (split P4) | plan.md, P4 |
| M16 | Rate-limit fail-open route đọc + order-lookup brute-force | Med | Accept | P1, P3, P4 |
| M17 | Redis lock/conversation: tin thứ 2 không định nghĩa, thiếu TTL/renewal | Med | Accept | P3 |
| M18 | Auto-failover LLM vượt "đổi provider bằng config"; `reserve_stock` không idempotent | Med | Accept (cut) | P3 |
| M19 | Full sync `mark_missing_inactive` không mutex/ngưỡng an toàn | Med | Accept | P2 |
| M20 | Config cache 3 tầng (process+Redis+pubsub) cho deploy 1 instance | Med | Accept (simplify) | P1 |
| M21 | Migration 0001 front-load cột P5/P6 trước bước verify | Med | Accept-modified | P1, P5, P6 |
| M22 | `channel_daily_usage` upsert realtime CHỒNG cron `rollup_usage` → đếm đôi | Med | Accept | P3 |
| M23 | Per-workspace timezone máy móc multi-tenant | Med | Accept | P1, P3, P4 |
| M24 | `idempotency_key` chặn mua lặp hợp lệ (trả về đơn paid/cancelled) | Med | Accept | P3 |

**M21 ghi chú (accept-modified):** giữ cột rẻ/chắc (`conversation.last_customer_message_at`) ở migration 0001; dời cột cơ chế handoff (`messenger_takeover_app_id` + cột phụ thuộc cơ chế) sang migration P5 **sau** bước verify Conversation Routing; dời cột `message.rating*`/`corrected_content` sang migration P6.

## Unresolved questions

1. ~~**Bảng giá + model id LLM hiện hành**~~ **ĐÃ CHỐT 2026-08-21 (P3)**: giá đọc từ trang chính chủ, `pricing.models` không còn placeholder. `gemini-2.5-flash` đã bị Google khoá với tài khoản mới (404). Default đổi sang `gemini-3.7-flash` vì `gemini-3.6-flash` trả 503 ở 2/3 lượt. ~~**Còn treo:** chốt cuối giữa `gemini-3.7-flash` (163đ/lượt) và `gemini-3.1-flash-lite` (46đ/lượt) — chờ bộ chấm điểm P6.~~ **ĐÃ XONG P6**.
2. ~~**Pydantic AI: API nạp message history**~~ **ĐÃ VERIFY 2026-08-21**: `message_history` có trên `run`/`run_stream`; `usage` là property không phải method; usage đọc được cả khi client ngắt stream. `scripts/spike-pydantic-ai-history.py` chạy lại được bất cứ lúc nào.
3. **Haravan**: ~~tên topic webhook cho product/inventory~~ **đã thử ở P2 (2026-08-20): API quản lý webhook trả 404 trên tài khoản dev, không lấy được tên topic** — endpoint webhook đã được thiết kế không phụ thuộc tên topic nên không còn chặn; phải khai báo webhook thủ công trong trang quản trị. Còn lại: schema JSON `POST /orders`, hành vi retry — chưa verify (researcher-02 Q2, Q4), P3 phải test trên tài khoản dev trước khi phụ thuộc.
4. **SePay**: ~~pattern URL QR~~ **ĐÃ VERIFY 2026-08-21** — `https://qr.sepay.vn/img?acc&bank&amount&des&template`, chỉ `compact` và `qronly` là template thật (`compact2` bị bỏ qua âm thầm). **Còn treo:** cách ký HMAC chưa đối chứng bằng webhook thật vì chưa có tài khoản SePay.
5. **Instagram Conversation Routing** có cần scope mới ngoài `instagram_business_manage_messages` không — chưa rõ (researcher-02 Q5). Verify ở P2 (dev mode), gộp scope vào hồ sơ nộp ở P7.
6. ~~**Kênh notify CSKH khi handoff**~~ — **đã chốt 2026-08-21: Telegram bot.** `handoff.notify_targets` là danh sách `{type, target}` trong config; thêm email/Zalo sau chỉ là thêm một module `Notifier`.
7. ~~**Haravan scope ghi đơn**~~ **ĐÃ XÁC NHẬN 2026-08-21**: `POST /orders.json` thành công (đơn `#10155`, `#10156`) ⇒ token đã có `com.write_orders`.
8. **Zalo OA / TikTok**: chỉ chừa adapter, chưa vào roadmap chính thức (brainstorm §12).
9. ~~**Haravan có sandbox không**~~ **TRẢ LỜI 2026-08-21: KHÔNG CÓ.** Verify đã tạo **đơn thật** `#10155` và `#10156` (850.000đ mỗi đơn) trên shop thật — cần huỷ tay trong admin Haravan. Mọi lần verify ghi dữ liệu về sau phải xin phép trước.
10. **PDPD NĐ13/2023 — chính sách lưu trữ + xoá PII**: chu kỳ retention cho `conversation`/`order`/`payment_transaction`, quy trình data-subject erasure — chốt với chủ hệ thống, thiết kế ở P7 (mặc định retention là config, không fix cứng). (redteam security H7).
11. **Tiên quyết Meta App Review** (làm ở P7 khi nộp — validate 2026-08-19 "dev mode trước, duyệt sau"): Privacy Policy URL + Data-Deletion callback URL. HTTPS công khai (subdomain/tunnel) vẫn cần từ tuần 1 vì webhook dev mode cũng đòi. Screencast dùng use case thật khi sản phẩm đã hoàn chỉnh. (redteam H13 + validate).
12. **[P7] Cơ chế nạp env cho deploy.sh** (code review finding 2026-08-22): `deploy.sh` nên tự `source .env` trong script, hay yêu cầu runbook bắt buộc `set -a; . ./.env` trước khi gọi? Source trong script an toàn hơn (đúng mồi, không bị bash history lộ bí mật của shell cha) nhưng tất cả secret đều vào môi trường của shell deploy — trade-off giữa an toàn local vs toàn cầu. Hiện đã fix: `load_env_file()` nạp only-if-unset, runbook có hướng dẫn.
13. **[P7, H-2] Chính sách xoá đơn đã thanh toán** (code review H-2 2026-08-22): xoá đơn `paid` trên `order_retention_days` có chấp nhận được không? Quy định lưu trữ chứng từ bán hàng ở Việt Nam có thể đòi lâu hơn 1825 ngày (>5 năm). Đây là câu hỏi pháp lý. Hiện `privacy.enabled = false` mặc định (tắt purge hoàn toàn) cho tới khi chủ hệ thống chốt.
14. **[P7, H-3] Worker-heartbeat alert: live outage detection** (code review H-3 2026-08-22 + architectural gap): `monitor_alerts` là taskiq task, không chạy được khi worker chết. `check_worker_heartbeat` chỉ báo *khoảng trống sau khi recovery*, không phải live outage. Success Criterion "Tắt worker → cảnh báo phát ra trong ≤ 10 phút" **hiện KHÔNG ĐẠT**. Cần external prober (không auth) poll `/api/admin/metrics` field `worker_heartbeat_age_seconds` để phát hiện thực thời, hoặc đánh dấu tiêu chí là không ứng dụng. Chờ chủ hệ thống quyết sở hữu prober.

## Validation Log

### Session 1 — 2026-08-19
**Trigger:** validate interview sau red-team hardening (mode=prompt)
**Questions asked:** 4

1. **[Risk]** Nếu tới P3 chưa có scope `com.write_orders` của Haravan thì làm sao?
   - **Answer:** Cứ code, mặc định `push_to_haravan=false` — đơn lưu DB nội bộ, bật cờ khi có quyền.
   - **Rationale:** Không chặn đường găng P3; đúng thiết kế "DB nội bộ là nguồn sự thật".

2. **[Assumption/Scope]** Nộp Meta App Review lúc nào?
   - **Answer:** Dev mode trước, duyệt sau — hoàn thiện bằng 25 tester, nộp App Review ở P7 (sát launch).
   - **Rationale:** Screencast use case thật giảm rủi ro reject; App Review **không** nằm trên đường găng P5.

3. **[Assumption]** `orders.payment_timeout_minutes` default?
   - **Answer:** 24h (1440 phút).
   - **Rationale:** Hợp thói quen chuyển khoản VN; đồng bộ số giữa P1 (đang 60') và P3; phải > reservation TTL 15'.

4. **[Architecture]** Model LLM default cho bot tiếng Việt?
   - **Answer:** Gemini flash-class (ưu tiên rẻ).
   - **Rationale:** Rẻ + nhanh cho volume cao; gateway vẫn multi-provider, đổi bằng config; verify id + giá ở P3.

#### Confirmed Decisions
- Haravan push: default OFF, bật bằng config khi có scope — P3.
- App Review: dev mode xuyên suốt, nộp ở P7 — P1/P2/P5/P7.
- `payment_timeout_minutes` = 1440 — P1 defaults, P3 cron expire.
- `llm.provider`=gemini (flash-class placeholder) — P1 defaults, verify P3.

#### Impact on Phases
- P1: `payment_timeout_minutes` 60→1440; `llm.provider` default gemini; App Review prerequisites dời P7.
- P2: bỏ nộp App Review ở P2 → verify dev mode + chuẩn bị hồ sơ cho P7.
- P5: nghiệm thu bằng dev mode; App Review khỏi đường găng.
- P7: nhận việc nộp App Review + privacy policy + data-deletion.
