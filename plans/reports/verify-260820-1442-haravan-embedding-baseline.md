# Verify P2 — Haravan API + embedding model/giá

Ngày chạy: 2026-08-20. Ứng với Implementation Step 1 của `phase-02-catalog-sync-rag-embeddings.md`.
Mọi số dưới đây lấy từ lời gọi thật / trang doc chính chủ, không lấy từ researcher-01 (đã lỗi thời).

## 1. Haravan API — verify bằng token dev thật

Shop test: `Kamitotest2026` (`kamitotest2026.myharavan.com`), shop id `200001198197`, currency VND, TZ `(GMT+07:00) Hanoi`.
Base URL xác nhận: `https://apis.haravan.com/com`. Auth: header `Authorization: Bearer <token>`.

| Kiểm tra | Kết quả | Kết luận |
|---|---|---|
| `GET /products/count.json` | `{"count":74}` HTTP 200 | scope đọc sản phẩm OK |
| `GET /products/count.json?updated_at_min=2026-08-01T00:00:00Z` | `{"count":18}` | **incremental sync dùng được** |
| `GET /products.json?page=1&limit=50` | trả 50 | phân trang theo `page` (1-based) |
| `GET /products.json?page=1&limit=250` | **trả 50** | **limit bị chặn cứng ở 50**, doc ghi 250 là sai |
| `GET /orders/count.json` | `{"count":150}` HTTP 200 | scope đọc đơn OK (cần cho P3) |
| `GET /shop.json` | 200 | OK |
| `GET /webhooks.json`, `/webhook.json`, `webhook.haravan.com/api/subscriptions` | **404** | **không quản lý webhook qua API được** |
| Header rate limit | `X-Haravan-Api-Call-Limit: 1/80` | leaky bucket 80, xác nhận |

### Hệ quả thiết kế

- `config.sync.page_size` giữ khung `le=250` (để payload config đã publish không vỡ) nhưng **client tự clamp về 50** (`HARAVAN_MAX_PAGE_SIZE`). Đặt default mới = 50.
- Ước lượng thời gian sync: 74 sản phẩm / 50 mỗi trang = 2 trang. Với 10.000 sản phẩm = 200 trang, ở 3 rps ≈ 67 giây — thoải mái dưới mốc 15 phút trong plan.
- **Tên topic webhook KHÔNG verify được** (Step 1c coi như thất bại: API quản lý webhook trả 404). Xử lý: endpoint webhook vẫn được hiện thực nhưng **không phụ thuộc tên topic** — nhận bất kỳ topic nào, chỉ đọc header `X-Haravan-Topic` để ghi log, rồi enqueue một lần sync tăng dần. Mặc định `config.sync.webhook_enabled=false`; cron pull vẫn là đường chính.

### Hình dạng payload thật (khác doc)

Product keys: `id, title, body_html, body_plain, handle, vendor, product_type, tags, options, images, variants, published_at, published_scope, created_at, updated_at, template_suffix, not_allow_promotion, only_hide_from_list`.

Variant keys: `id, product_id, title, sku, barcode, price, compare_at_price, inventory_quantity, inventory_management, inventory_policy, inventory_advance, old_inventory_quantity, option1..3, position, grams, image_id, requires_shipping, taxable, fulfillment_service, created_at, updated_at`.

Điểm bất ngờ, đã đưa vào test:

- `price` là **số thực JSON** (`0.0`, `850000.0000`) chứ không phải int → phải `round()`, không `trunc()`.
- `inventory_quantity` **có thể âm** (quan sát thật: `-4`). Điều kiện lọc hàng bán được phải là `> 0`, không phải `!= 0`.
- `images` có thể **vắng hẳn** khỏi payload (không phải mảng rỗng) → `.get('images') or []`.
- Có `body_plain` sẵn, nhưng vẫn tự strip từ `body_html` để không phụ thuộc field không có trong doc.

## 2. Embedding — model, chiều, đơn giá

Nguồn: `https://ai.google.dev/gemini-api/docs/embeddings`, `https://ai.google.dev/gemini-api/docs/pricing`, `https://ai.google.dev/api/embeddings` (đọc 2026-08-20).

| Hạng mục | Giá trị verify |
|---|---|
| Model chốt | `gemini-embedding-2` |
| Chiều hỗ trợ | linh hoạt 128–3072, khuyến nghị 768 / **1536** / 3072 (MRL) |
| Chiều chốt cho P2 | **1536** — model tự chuẩn hoá vector với chiều khác mặc định |
| Max input tokens | 8.192 |
| Đơn giá paid tier | **0,20 USD / 1M input tokens** |
| Free tier | miễn phí (không nêu rate limit cụ thể) |
| Endpoint batch | `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents` |
| Auth | header `x-goog-api-key` |
| Field cấu hình | `embedContentConfig.outputDimensionality`, `embedContentConfig.taskType` |
| taskType | `RETRIEVAL_DOCUMENT` khi index, `RETRIEVAL_QUERY` khi tìm |

→ `DEFAULT_EMBEDDING_MODEL = "gemini-embedding-2"` và `DEFAULT_EMBEDDING_DIM = 1536` trong `src/config/defaults.py` **đúng**, giữ nguyên.
→ `pricing.embedding_per_1m_usd` đổi từ placeholder `0.0` thành **`0.20`** (số verify được, không còn là số bịa).

### Ước tính chi phí

74 sản phẩm × ~400 token/sản phẩm ≈ 30k token ≈ **0,006 USD** cho một lần embed toàn bộ.
10.000 sản phẩm ≈ 4M token ≈ **0,80 USD**. Sync tăng dần chỉ trả tiền cho text đổi (lọc bằng `text_hash`).

## Chưa giải quyết

1. **Chưa có `EMBEDDING_API_KEY`** trong `.env` → provider Gemini thật chưa chạy được lần nào. Toàn bộ test dùng `FakeEmbeddingProvider`. Cần key để: (a) chạy sync + embed dữ liệu thật, (b) **calibrate `rag.min_similarity` từ phân bố score thật** trên bộ truy vấn vàng (H14). Ngưỡng `0.35` hiện tại là giá trị tạm, **chưa calibrate**.
2. Tên topic webhook Haravan vẫn chưa biết — không chặn P2 (xem trên).
3. `HARAVAN_WEB_HOOK` được cung cấp được hiểu là **shared secret HMAC** để verify chữ ký webhook; chưa nhận được request webhook thật nào để xác nhận header ký tên là `X-Haravan-Hmac-Sha256` (theo mẫu Shopify). Verify khi có event thật.
