# Brainstorm Report — AI Sales Agent Platform (nâng cấp từ stock-order-rag)

- **Ngày:** 2026-08-19
- **Trạng thái:** Thiết kế đã được duyệt 2026-08-19
- **Dự án tham chiếu:** `D:\MyProject\rag` (stock-order-rag — Next.js 16 + Prisma 7 + pgvector, MVP localhost)
- **Dự án mới:** `D:\MyProject\customer-service-ai` — Python + PostgreSQL

## 1. Bài toán

Xây lại AI sales assistant theo đúng hướng dự án `rag` nhưng ở mức production/enterprise:

- Config động toàn bộ (instruction, quy tắc, ngưỡng, model) — team vận hành tự chỉnh, không cần deploy
- Team tự "training" agent: kho kiến thức, kịch bản, chấm/dạy lại từ chat thật, máy chạy test kịch bản
- AI tự tư vấn → tự lên đơn → tự chốt đơn (kèm thanh toán VietQR)
- Đa kênh: web widget, Facebook Messenger, Instagram DM; chừa chỗ cắm Zalo OA, TikTok
- Tiết kiệm token có config (VD: quá N câu → bàn giao CSKH)
- Admin config gì thấy demo/preview ngay lập tức
- Khắc phục toàn bộ nợ kỹ thuật của dự án cũ

## 2. Quyết định đã chốt (Q&A 2026-08-19)

| # | Câu hỏi | Quyết định |
|---|---|---|
| 1 | Quy mô tenant | **Một shop, nhiều người dùng** (phân quyền admin/editor). Schema nên chừa cột `workspace_id` default 1 để mở multi-workspace sau với chi phí thấp |
| 2 | Đơn hàng nằm đâu | **DB nội bộ là nguồn sự thật + cờ config đẩy sang Haravan** qua Orders API (bật/tắt được) |
| 3 | Kênh MVP | **Web widget + Facebook/Instagram** (Meta Graph API). Zalo OA, TikTok = adapter chừa chỗ, phase sau |
| 4 | LLM | **Trả phí, ưu tiên model rẻ** (Gemini Flash class / Claude Haiku class), multi-provider đổi bằng config DB |
| 5 | Bàn giao CSKH | **Inbox nền tảng trước**: bot im + gắn nhãn + notify; CS trả lời trong Meta Business Suite. Web widget: bot xin SĐT để CS liên hệ. Inbox riêng = phase tương lai |
| 6 | Admin UI | **React (Vite) SPA + FastAPI**. List/search/pagination vẫn xử lý ở server qua API (đúng nguyên tắc server-side; SPA là ngoại lệ có chủ đích cho tool nội bộ cần preview realtime) |
| 7 | Training scope v1 | **Cả 4**: kho kiến thức RAG, editor prompt/kịch bản, chấm & dạy lại từ chat thật, máy chạy kịch bản test |
| 8 | Deploy | **Docker Compose trên VPS** + Caddy tự HTTPS (webhook Meta cần HTTPS public) |

## 3. Các hướng đã cân nhắc

| Hướng | Pros | Cons | Kết luận |
|---|---|---|---|
| **A. Modular monolith FastAPI** (1 app chia module: channels / agent / catalog / orders / training + 1 worker + 1 Postgres) | Đơn giản vận hành, dễ debug, đúng quy mô 1 shop, tách module sau được | Cần kỷ luật ranh giới module | ✅ **Chọn** |
| B. Microservices | Scale từng phần | Quá phức tạp cho quy mô, vi phạm YAGNI/KISS | ❌ |
| C. Ráp nền tảng có sẵn (Botpress/Chatwoot full) | Có UI nhanh | Mất kiểm soát luồng chốt đơn + Haravan + token budget (phần lõi của dự án) | ❌ |

## 4. Stack chốt

| Lớp | Công nghệ | Lý do |
|---|---|---|
| API | FastAPI + Python 3.12 | Async cho webhook + SSE streaming |
| ORM | SQLAlchemy 2.0 async + Alembic | pgvector hỗ trợ chính chủ → hết đau migration HNSW kiểu Prisma |
| DB | PostgreSQL 16 + pgvector | Giữ như dự án cũ, đã chứng minh ổn |
| Agent framework | Pydantic AI (typed tools, multi-provider, streaming) | ⚠️ Chưa verify docs bản mới nhất — bước plan phải research kiểm chứng API hiện hành |
| Jobs nền | ARQ + Redis | Sync Haravan theo lịch, embed, đẩy đơn, notify; Redis kiêm rate-limit + cache |
| Admin UI | React (Vite) SPA | Config + preview chat streaming song song |
| Widget | 1 file JS embed + SSE | Nhúng `<script>` vào web Haravan |
| Payment | SePay VietQR + webhook (giữ pattern idempotent của dự án cũ) | Đã chạy tốt, chỉ port sang Python |
| Deploy | Docker Compose + Caddy trên VPS | HTTPS tự động, kiểm soát toàn bộ |
| Observability | Bảng `llm_usage` + dashboard token/chi phí trong admin; structured logging | Đo được mới tiết kiệm được. Langfuse self-host = tùy chọn sau |

## 5. Kiến trúc

```mermaid
flowchart LR
    FB[FB / IG webhook] --> ING[Channel Adapters - chuẩn hóa message]
    WG[Web widget SSE] --> ING
    ZL[Zalo / TikTok - chừa chỗ cắm] -.-> ING
    ING --> ORC[Agent Orchestrator: RAG + tools + token budget + handoff rules]
    ORC --> LLM[LLM Gateway - provider theo config DB]
    ORC --> PG[(PostgreSQL + pgvector)]
    ADM[Admin React SPA] --> API[FastAPI]
    API --> PG
    WK[Worker: sync Haravan, embed, đẩy đơn, notify] --> PG
    WK --> HRV[Haravan API]
    SP[SePay webhook] --> API
```

Nguyên tắc lõi:
- **Channel adapter interface**: inbound webhook → message chuẩn hóa; outbound → hàm send per-channel. Kênh mới = thêm 1 adapter, không đụng lõi
- **Server giữ 100% hội thoại**: client (widget/FB) chỉ gửi tin mới nhất; history đọc từ DB — xóa hẳn lớp bug forged-history của dự án cũ
- **Tools của agent** (port + nâng cấp từ dự án cũ): `search_products`, `check_stock`, `reserve_stock`, `create_order`, `get_payment_qr`, `handoff_to_human`
- **Meta gotchas phải xử lý**: dedup message (Meta retry), echo events, cửa sổ 24h, verify `X-Hub-Signature-256`

## 6. Giải nợ kỹ thuật dự án cũ

| Nợ (nguồn: docs + comment code dự án rag) | Cách giải |
|---|---|
| Không auth/rate-limit (`/api/chat`, history, webhook) | Admin login + phân quyền; endpoint public có rate-limit Redis + verify chữ ký (Meta HMAC, SePay key) |
| Mã đơn tuần tự đoán được (DH12) | Mã random base32 `DH-7K3M9Q`; tra đơn cần mã + SĐT khớp |
| History từ client, giả được lượt bot | Server-side history hoàn toàn; phiên ký HMAC |
| Stock check advisory, double-sell | Bảng `stock_reservation` TTL (config, mặc định 15 phút) |
| Không chống trùng đơn | Idempotency key theo (conversation, cart hash) |
| Prompt fix cứng trong `.ts` | Prompt/quy tắc/kịch bản nằm DB, version hóa, draft/publish, rollback |
| Embedding 1536 khóa cứng + Prisma Unsupported() đau | SQLAlchemy + pgvector chính chủ; dimension = config; re-embed pipeline có UI |
| Không test suite, quota free-tier chặn E2E | pytest + mock LLM cho CI; scenario runner LLM thật tách riêng, có trần budget, model rẻ |
| Sync tay, tồn kho stale | Worker cron theo lịch config + nút "sync ngay" |
| Không deploy, WSL/timezone gotchas | Docker Compose từ đầu; mọi timestamp `timestamptz` UTC |

## 7. Config động + Preview tức thì (trái tim bản nâng cấp)

- Bảng `agent_config_version`: persona, quy tắc cứng, kịch bản chốt đơn, few-shot, ngưỡng token, model, top-k RAG, quy tắc handoff...
- Luồng **draft → preview → publish**: sửa = lưu draft; màn preview chạy đúng pipeline production nhưng đọc draft (khách thật vẫn chạy bản published); publish áp dụng ngay; rollback 1 nút về version trước
- Training v1 đủ 4 món:
  1. **Kho kiến thức**: upload FAQ/chính sách/bảng size (text, file) → chunk + embed → RAG
  2. **Editor prompt/kịch bản**: chỉnh mọi phần prompt, có diff giữa versions
  3. **Chấm & dạy lại**: review hội thoại thật, đánh giá từng câu bot, sửa câu đúng → thành few-shot/kiến thức
  4. **Máy chạy kịch bản test**: định nghĩa scenario (như 20 scenario dự án cũ nhưng có UI), hệ thống giả khách, chấm pass/fail trước khi publish config

## 8. Tiết kiệm token (toàn bộ = config có default)

| Config | Default | Cơ chế |
|---|---|---|
| `max_bot_replies` | 7 | Quá ngưỡng → handoff CS + notify |
| `handoff_keywords` | "gặp người", "khiếu nại"... | Match là chuyển người, không gọi LLM |
| `smalltalk_templates` | bật | Chào/cảm ơn → template, không tốn LLM |
| `history_window` | 10 lượt + summary | Lượt cũ tóm tắt bằng model rẻ |
| `rag_top_k` / `max_context_chars` | 5 / 4000 | Cắt ngữ cảnh thừa |
| `daily_token_budget` per channel | tùy chỉnh | Vượt trần → bot xin chuyển CS + báo admin |
| Prompt caching | bật | Cache system prompt phía provider |

## 9. Lộ trình phase (mỗi phase 1 chu kỳ plan riêng)

1. **Nền móng**: skeleton FastAPI, SQLAlchemy+Alembic, Docker Compose, auth + phân quyền, config engine (draft/publish/version)
2. **Catalog + RAG**: Haravan sync worker, embedding pipeline, similarity search
3. **Agent + đơn hàng**: agent loop + tools, reserve stock, create order, SePay QR + webhook, idempotency, đẩy đơn Haravan (cờ config)
4. **Admin portal + web widget**: config editor + preview, KB manager, dashboard token/chi phí, widget embed
5. **Kênh FB/IG + bàn giao CS**: Meta webhook, adapter, dedup, 24h window, handoff + notify
6. **Training loop + scenario runner**: chấm/dạy lại, máy test kịch bản có budget
7. **Hardening**: rate-limit tổng thể, backup, load test, tài liệu vận hành

Ghi chú: nộp Facebook App Review **sớm từ phase 1-2** (không đợi phase 5) vì duyệt lâu.

## 10. Rủi ro & giới hạn nói thẳng

1. **FB App Review**: `pages_messaging` cần duyệt app + xác minh doanh nghiệp, mất nhiều tuần; dev mode chỉ chat được với tester
2. **Meta 24h window**: bot chỉ nhắn được trong 24h từ tin cuối của khách → kịch bản nhắc đơn chưa thanh toán bị giới hạn
3. **TikTok DM API cho bot: theo hiểu biết hiện tại là chưa mở** (chỉ có TikTok Shop API) — chưa kiểm chứng lại, phải research trước khi hứa
4. **Haravan Orders API**: token hiện có chỉ `com.read_products`; cần xin scope ghi đơn + verify rate limit trước phase 3
5. **Scenario runner tốn token thật** → trần budget riêng + model rẻ
6. **Chi phí LLM**: ước tính sơ bộ mỗi lượt trả lời cỡ vài chục đồng VND với model flash-class trả phí — **chưa kiểm chứng bảng giá hiện hành**, phase plan phải tính lại với giá thật

## 11. Success metrics

- Đổi prompt/config → áp dụng không cần deploy, preview trước khi publish, rollback được
- 1 hội thoại chốt đơn end-to-end trên web widget và FB Messenger: tư vấn → giữ hàng → lên đơn → QR → webhook paid → (cờ bật) đơn xuất hiện trên Haravan
- Handoff đúng ngưỡng config (mặc định 7 lượt) + notify CS
- Dashboard hiển thị token/chi phí theo ngày/kênh
- 0 nợ nghiêm trọng của dự án cũ còn tồn tại; CI pytest xanh không cần gọi LLM thật

## 12. Bước kế tiếp

- Tạo plan chi tiết phase 1 (nền móng) qua `/ck:plan`
- Research verify: Pydantic AI API hiện hành, Meta Graph API messaging mới nhất, Haravan Orders API scope + rate limit, bảng giá LLM hiện hành

## Unresolved questions

1. Bảng giá chính xác LLM (Gemini paid tier hiện hành) — cần verify trước khi chốt model default
2. TikTok messaging: khả thi hay không — research riêng khi tới phase
3. Zalo OA: chưa chốt có vô roadmap chính thức hay chỉ chừa adapter
4. Haravan có webhook push khi catalog đổi không (thay vì chỉ cron pull) — cần đọc docs Haravan
5. Notify CS khi handoff qua kênh nào (email? Telegram? Zalo?) — chốt ở phase 5
