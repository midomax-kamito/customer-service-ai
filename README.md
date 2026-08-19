# AI báo giá Kamito

Trợ lý trả lời câu hỏi về giá sản phẩm Kamito đang bán trên kamito.vn.

Kiến trúc: **LLM mỏng điều phối + tool deterministic**. Mọi con số giá đến từ
Python đọc thẳng view SQL — LLM không bao giờ chế số.

## Cấu trúc

```
.claude/agents/bao-gia.md   Hướng dẫn cho agent (system prompt). Dùng chung cho
                            cả Claude Code lẫn lời gọi Claude API.
agent/tools.py              Lớp lõi. list_products() + get_price(), thuần Python,
                            không dính gì tới LLM. Nguồn duy nhất:
                            view vw_haravan_sku_current_price.
agent/agent.py              Vòng hội thoại qua Claude API (Tool Runner của SDK).
agent/web.py                Giao diện Flask để thử — http://127.0.0.1:5000
agent/build_eval_set.py     Sinh bộ eval từ dữ liệu thật -> eval_set.jsonl
agent/score_eval.py         Chấm điểm, tách 2 chỉ số: resolve (chọn đúng sku)
                            và price (báo đúng giá).
agent/kien-truc-ai-bao-gia.drawio   Sơ đồ kiến trúc.
```

## Chạy

```bash
# CLI, một câu hỏi
python agent/agent.py "Áo Polo Pickleball Kamito Heart màu Navy size S giá bao nhiêu?"

# CLI, hỏi đáp liên tục
python agent/agent.py

# Giao diện web
python agent/web.py
```

`web.py` tự chọn backend theo thứ tự: `ANTHROPIC_API_KEY` (Claude API, 3-8s) ->
Claude Code CLI (`claude -p`, 20-40s, không tốn thêm tiền) -> lưu câu hỏi lại.

## Yêu cầu

- Python 3.11+, `pandas`, `anthropic`, `flask`, driver SQL tương ứng
- Biến môi trường `ANTHROPIC_API_KEY` (cho đường Claude API)
- **`db.py` ở thư mục gốc repo**, cung cấp `get_engine()`. File này hiện chưa có
  trong repo — bản đang dùng nằm ở `3. project/02. haravan-data-sync-repo/db.py`.
  Cần copy sang hoặc tách thành package chung trước khi chạy trên máy khác.

## Eval

Bộ eval **không lưu giá**, chỉ lưu `expected_product_id` / `expected_skus` /
`expected_behavior` — những thứ ổn định theo thời gian. Giá đối chiếu lấy từ view
tại thời điểm chấm, vì giá đổi mỗi đợt khuyến mãi.

```bash
python agent/build_eval_set.py       # sinh eval_set.jsonl
# điền câu trả lời của AI vào answers.jsonl
python agent/score_eval.py           # chấm điểm
```
