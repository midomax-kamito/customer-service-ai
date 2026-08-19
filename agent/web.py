#!/usr/bin/env python
# coding: utf-8
"""Giao dien nho de thu AI bao gia.

Chay:   python agent/web.py     ->  http://127.0.0.1:5000

Trang luon tra loi duoc. Backend tu chon theo thu tu, cai nao co thi dung:

  1. ANTHROPIC_API_KEY   -> goi thang Claude API. Nhanh (3-8s), chiu duoc nhieu
                            nguoi dung cung luc. Duong cho san pham that.
  2. Claude Code CLI     -> goi `claude -p`, chay bang goi Max. Cham hon (20-40s)
                            va moi luc chi phuc vu duoc mot nguoi, nhung KHONG
                            ton them tien. Du de demo.
  3. Khong co gi         -> luu cau hoi lai, bao nguoi dung dung tab tra cuu.

Ca hai duong 1 va 2 deu doc chung .claude/agents/bao-gia.md va agent/tools.py, nen cau
tra loi giong nhau — chi khac toc do va gioi han so nguoi dung.
"""
import json
import os
import shutil
import subprocess
import time
import sys
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

from agent import tools  # noqa: E402

QUESTIONS = HERE / 'questions.jsonl'
HAS_KEY = bool(os.getenv('ANTHROPIC_API_KEY'))

# npm global bin khong phai luc nao cung nam trong PATH cua tien trinh Python
CLAUDE_CLI = shutil.which('claude') or shutil.which(
    'claude', path=str(Path(os.environ.get('APPDATA', '')) / 'npm'))

BACKEND = 'api' if HAS_KEY else ('cli' if CLAUDE_CLI else 'none')

# MOT NGUON HUONG DAN DUY NHAT: .claude/agents/bao-gia.md
#   - Claude Code doc file nay truc tiep khi goi `claude --agent bao-gia`
#   - web.py va agent.py doc cung file do, cat bo frontmatter, dung lam system prompt
# Truoc day co ban thu hai o agent/bao-gia.md va file subagent chi tro sang no —
# nhu vay subagent phai doc them mot file, va co hai cho de lech nhau.
AGENT_MD = REPO / '.claude' / 'agents' / 'bao-gia.md'


def doc_huong_dan() -> str:
    """Doc file subagent, bo phan frontmatter YAML o dau."""
    raw = AGENT_MD.read_text(encoding='utf-8')
    if raw.startswith('---'):
        raw = raw.split('---', 2)[-1]
    return raw.strip()


CLI_PROMPT = """{huong_dan}

---

Chỉ in ra câu trả lời cuối cùng gửi cho khách. Không mô tả các bước bạn đã làm.

Câu hỏi của khách: "{question}\""""

HUONG_DAN = doc_huong_dan()


def ask_via_cli(question: str, timeout: int = 240) -> str:
    """Goi Claude Code CLI o che do headless. Dung credential goi Max.

    Prompt phai di qua STDIN, khong duoc dat vao argv: tren Windows `claude` la
    file .CMD, nen lenh phai qua cmd.exe — va cmd.exe cat doi doi so nhieu dong.
    Dat prompt vao argv thi CLI chi nhan duoc dong dau, khong biet phai doc file
    hay chay tool nao, va tra ve mot cau chao chung chung.
    """
    proc = subprocess.run(
        [CLAUDE_CLI, '-p', '--output-format', 'text', '--allowed-tools', 'Bash,Read'],
        input=CLI_PROMPT.format(huong_dan=HUONG_DAN, question=question.replace('"', "'")),
        cwd=str(REPO), capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=timeout,
    )
    if proc.returncode != 0:
        return f'Lỗi khi gọi Claude Code CLI:\n{(proc.stderr or proc.stdout)[:600]}'
    return (proc.stdout or '').strip() or '(không có câu trả lời)'

app = Flask(__name__)

PAGE = """<!doctype html>
<html lang="vi">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Báo giá Kamito</title>
<style>
  :root { --bg:#fff; --fg:#1a1a1a; --muted:#666; --line:#e3e3e3; --accent:#0b6; --sale:#c33; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#16181c; --fg:#e8e8e8; --muted:#9aa; --line:#2c3038; --accent:#3d9; --sale:#f66; }
  }
  * { box-sizing: border-box; }
  body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
         font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif; }
  .wrap { max-width: 900px; margin: 0 auto; }
  h1 { font-size:20px; margin:0 0 4px; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:20px; }
  .tabs { display:flex; gap:4px; border-bottom:1px solid var(--line); margin-bottom:18px; }
  .tab { padding:8px 14px; cursor:pointer; border:none; background:none; color:var(--muted);
         font:inherit; border-bottom:2px solid transparent; }
  .tab.on { color:var(--fg); border-bottom-color:var(--accent); font-weight:600; }
  .panel { display:none; } .panel.on { display:block; }
  input, select, textarea, button { font:inherit; padding:9px 11px; border:1px solid var(--line);
         border-radius:6px; background:var(--bg); color:var(--fg); }
  input, select, textarea { width:100%; }
  button { cursor:pointer; background:var(--accent); color:#fff; border:none; font-weight:600; }
  button:disabled { opacity:.5; cursor:default; }
  .row { display:flex; gap:8px; margin-bottom:10px; }
  .row > * { flex:1; }
  .row > button { flex:0 0 auto; padding-left:20px; padding-right:20px; }
  label { display:block; font-size:12px; color:var(--muted); margin-bottom:4px; }
  table { width:100%; border-collapse:collapse; margin-top:14px; font-size:14px; }
  th, td { text-align:left; padding:7px 9px; border-bottom:1px solid var(--line); }
  th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; }
  .old { color:var(--muted); text-decoration:line-through; }
  .new { color:var(--sale); font-weight:700; }
  .warn { background:#fdd; color:#900; padding:2px 6px; border-radius:4px; font-size:12px; }
  @media (prefers-color-scheme: dark) { .warn { background:#521; color:#fb8; } }
  .note { border-left:3px solid var(--accent); padding:10px 14px; margin:14px 0;
          background:rgba(0,187,102,.06); font-size:14px; }
  .ans { white-space:pre-wrap; border:1px solid var(--line); border-radius:6px;
         padding:14px; margin-top:14px; }
  img.thumb { height:44px; border-radius:4px; }
  .empty { color:var(--muted); padding:18px 0; }
</style>
<div class="wrap">
  <h1>Báo giá Kamito</h1>
  <div class="sub">{{ n }} sản phẩm đang bán trên kamito.vn · giá lấy trực tiếp từ cơ sở dữ liệu</div>

  <div class="tabs">
    <button class="tab on" onclick="tab(0)">Tra cứu giá</button>
    <button class="tab" onclick="tab(1)">Hỏi bằng câu tự nhiên</button>
  </div>

  <div class="panel on" id="p0">
    <div class="row">
      <div>
        <label>Sản phẩm</label>
        <select id="pid" onchange="lookup()">
          <option value="">— chọn sản phẩm —</option>
          {% for p in products %}
          <option value="{{ p.product_id }}">{{ p.product_title }}{% if p.sport_desc %} · {{ p.sport_desc }}{% endif %}</option>
          {% endfor %}
        </select>
      </div>
      <div style="flex:0 0 130px"><label>Màu</label><input id="color" placeholder="vd: navy" oninput="lookup()"></div>
      <div style="flex:0 0 100px"><label>Size</label><input id="size" placeholder="vd: M" oninput="lookup()"></div>
    </div>
    <div id="out"><div class="empty">Chọn một sản phẩm để xem giá.</div></div>
  </div>

  <div class="panel" id="p1">
    {% if backend == 'cli' %}
    <div class="note">Mỗi câu mất khoảng 15–30 giây — trang đang chạy bằng Claude Code
      trên máy này. Cứ chờ, đừng bấm lại.</div>
    {% elif backend == 'none' %}
    <div class="note">Máy này chưa cài Claude Code CLI và cũng chưa có API key nên chưa
      trả lời được. Câu hỏi vẫn được lưu lại; dùng tab <b>Tra cứu giá</b> để xem con số.</div>
    {% endif %}
    <div class="row">
      <input id="q" placeholder="vd: Bóng chuyền có sản phẩm nào đang giảm giá sâu không?"
             onkeydown="if(event.key==='Enter')ask()">
      <button id="btn" onclick="ask()">Hỏi</button>
    </div>
    <div id="ans"></div>
  </div>
</div>

<script>
function tab(i){
  document.querySelectorAll('.tab').forEach((t,j)=>t.classList.toggle('on',i===j));
  document.querySelectorAll('.panel').forEach((p,j)=>p.classList.toggle('on',i===j));
}
function money(v){ return v==null ? '' : Number(v).toLocaleString('vi-VN') + 'đ'; }

async function lookup(){
  const pid = document.getElementById('pid').value;
  const out = document.getElementById('out');
  if(!pid){ out.innerHTML = '<div class="empty">Chọn một sản phẩm để xem giá.</div>'; return; }
  const u = new URL(location.origin + '/api/price');
  u.searchParams.set('product_id', pid);
  const c = document.getElementById('color').value.trim();
  const s = document.getElementById('size').value.trim();
  if(c) u.searchParams.set('color', c);
  if(s) u.searchParams.set('size', s);
  const rows = await (await fetch(u)).json();
  if(!rows.length){
    out.innerHTML = '<div class="empty">Không có biến thể nào khớp màu/size bạn nhập.</div>';
    return;
  }
  let h = '<table><tr><th>SKU</th><th>Màu</th><th>Size</th><th>Giá gốc</th><th>Giá bán</th>'
        + '<th>Giảm</th><th>Hạn KM</th><th>Ảnh</th></tr>';
  for(const r of rows){
    const sale = r.is_on_sale;
    // Canh bao du lieu bat thuong — giong guardrail trong prompt cua AI
    const odd = sale && r.discount_pct > 50;
    h += `<tr>
      <td><code>${r.sku}</code></td><td>${r.color ?? ''}</td><td>${r.size ?? ''}</td>
      <td class="${sale?'old':''}">${money(r.price_before)}</td>
      <td class="${sale?'new':''}">${money(r.price_after)}</td>
      <td>${sale ? r.discount_pct + '%' : ''} ${odd ? '<span class="warn">bất thường</span>' : ''}</td>
      <td>${r.promotion_ends_at ? String(r.promotion_ends_at).slice(0,10) : ''}</td>
      <td>${r.image_src ? `<a href="${r.image_src}" target="_blank"><img class="thumb" src="${r.image_src}"></a>` : ''}</td>
    </tr>`;
  }
  out.innerHTML = h + '</table>';
}

async function ask(){
  const q = document.getElementById('q').value.trim();
  if(!q) return;
  const ans = document.getElementById('ans'), btn = document.getElementById('btn');
  btn.disabled = true;
  const t0 = Date.now();
  // Dem giay — cau tra loi co the mat ca phut, khong co dong ho thi tuong treo
  const tick = setInterval(() => {
    ans.innerHTML = '<div class="empty">Đang tra cứu… ' +
      Math.round((Date.now()-t0)/1000) + 's</div>';
  }, 250);
  try {
    const r = await (await fetch('/api/ask', {
      method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({question:q})
    })).json();
    const esc = r.answer.replace(/[<>&]/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;'}[c]));
    // Bien link tran thanh the a de bam duoc
    const html = esc.replace(/(https?:\/\/[^\s<]+)/g,
      '<a href="$1" target="_blank" rel="noopener">$1</a>');
    ans.innerHTML = '<div class="ans">' + html + '</div>';
  } catch(e) {
    ans.innerHTML = '<div class="ans">Lỗi kết nối: ' + e + '</div>';
  } finally {
    clearInterval(tick);
    btn.disabled = false;
  }
}
</script>
</html>"""


_products_cache: dict = {'at': 0.0, 'rows': None}


def cached_products(ttl: int = 300) -> list:
    """Danh sach san pham doi rat cham (chi khi vao/ra hang tren web), nhung
    truy van mat ~5s vi phai gom nhom toan bo view. Cache lai de moi lan tai
    trang khong phai cho."""
    now = time.time()
    if _products_cache['rows'] is None or now - _products_cache['at'] > ttl:
        _products_cache['rows'] = tools.list_products()
        _products_cache['at'] = now
    return _products_cache['rows']


@app.route('/')
def index():
    products = cached_products()
    return render_template_string(PAGE, products=products, n=len(products), backend=BACKEND)


@app.route('/api/price')
def api_price():
    rows = tools.get_price(
        int(request.args['product_id']),
        request.args.get('color') or None,
        request.args.get('size') or None,
    )
    for r in rows:
        if r.get('promotion_ends_at') is not None:
            r['promotion_ends_at'] = str(r['promotion_ends_at'])
    return jsonify(rows)


@app.route('/api/ask', methods=['POST'])
def api_ask():
    question = (request.get_json(silent=True) or {}).get('question', '').strip()
    if not question:
        return jsonify({'answer': 'Chưa nhập câu hỏi.'})

    # Luu moi cau hoi lai — day la nguon de mo rong bo eval bang cau hoi THAT
    with QUESTIONS.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'),
                            'question': question}, ensure_ascii=False) + '\n')

    try:
        if BACKEND == 'api':
            import anthropic
            from agent.agent import ask as ask_agent
            answer, _, _ = ask_agent(anthropic.Anthropic(), question)
            return jsonify({'answer': answer or '(không có câu trả lời)'})

        if BACKEND == 'cli':
            return jsonify({'answer': ask_via_cli(question)})

        return jsonify({'answer':
            'Đã lưu câu hỏi vào agent/questions.jsonl.\n\n'
            'Máy này chưa có ANTHROPIC_API_KEY và cũng chưa cài Claude Code CLI, '
            'nên chưa gọi được AI. Dùng tab "Tra cứu giá" để xem trực tiếp con số.'})
    except subprocess.TimeoutExpired:
        return jsonify({'answer': 'Quá thời gian chờ. Thử lại, hoặc hỏi câu cụ thể hơn '
                                  '(kèm tên sản phẩm, màu, size).'})
    except Exception as e:
        return jsonify({'answer': f'Lỗi khi gọi AI: {type(e).__name__}: {e}'})


if __name__ == '__main__':
    print(f'Backend: {BACKEND}' + (f'  ({CLAUDE_CLI})' if BACKEND == "cli" else ''))
    print('Mo http://127.0.0.1:5000')
    app.run(debug=False, port=5000)
