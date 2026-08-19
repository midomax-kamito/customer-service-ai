#!/usr/bin/env python
# coding: utf-8
"""Vong hoi thoai cho AI bao gia — lop vo mong quanh tools.py.

Chay:
    python agent/agent.py "Áo Polo Pickleball Kamito Heart màu Navy size S giá bao nhiêu?"
    python agent/agent.py                # che do hoi dap lien tuc

Can ANTHROPIC_API_KEY trong bien moi truong.

Kien truc: LLM mong dieu phoi + tool deterministic.
  - Moi con so den tu tools.py (doc view SQL). LLM khong che so.
  - Huong dan nam trong .claude/agents/bao-gia.md, nap lam system prompt.
    Cung file do Claude Code doc khi goi `claude --agent bao-gia`.
  - Tool Runner cua SDK lo vong lap goi tool, minh chi viet ham Python.
"""
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import anthropic  # noqa: E402
from anthropic import beta_tool  # noqa: E402

from agent import tools  # noqa: E402

MODEL = 'claude-opus-5'
# Cung mot nguon huong dan voi subagent — xem .claude/agents/bao-gia.md
_raw = (HERE.parent / '.claude' / 'agents' / 'bao-gia.md').read_text(encoding='utf-8')
SYSTEM_PROMPT = (_raw.split('---', 2)[-1] if _raw.startswith('---') else _raw).strip()


# ------------------------------------------------------------------ cac tool
# Docstring cua ham chinh la mo ta tool ma model doc — viet cho model doc,
# noi ro KHI NAO goi, khong chi noi ham lam gi.

@beta_tool
def list_products() -> str:
    """Danh sach toan bo san pham dang ban tren web kamito.vn.

    Goi ham nay truoc khi tra gia, de tim product_id tuong ung voi ten san pham
    khach hoi. Moi dong gom: product_id, ten san pham, bo mon, nhom hang, so bien the.

    Khong tra ve gia — gia luon lay tu get_price.
    """
    rows = tools.list_products()
    lines = [f"{r['product_id']}\t{r['product_title']}\t{r['sport_desc']}"
             f"\t{r['group_product']}\t{r['n_sku']} sku" for r in rows]
    return f'{len(rows)} san pham:\n' + '\n'.join(lines)


@beta_tool
def get_price(product_id: int,
              color: Optional[str] = None,
              size: Optional[str] = None) -> str:
    """Gia cua mot san pham. Day la nguon duy nhat cho moi con so gia.

    Goi ham nay bat cu khi nao can noi ve gia. Bo trong color/size de xem
    toan bo bien the va biet san pham co nhung mau/size nao.

    Args:
        product_id: lay tu list_products.
        color: loc theo mau, khop mot phan, khong phan biet hoa thuong.
        size: loc theo size, khop chinh xac, khong phan biet hoa thuong.

    Ket qua rong nghia la khong co bien the nao khop — hoi lai khach mau/size,
    dung bao gia cua bien the khac.
    """
    rows = tools.get_price(product_id, color, size)
    if not rows:
        return 'Khong co bien the nao khop.'

    out = []
    for r in rows:
        line = (f"{r['sku']}\t{r['color']}/{r['size']}\t"
                f"gia_truoc_giam={r['price_before']:.0f}\t"
                f"gia_sau_giam={r['price_after']:.0f}")
        if r['is_on_sale']:
            line += f"\tgiam={r['discount_pct']:.0f}%\thet_han={r['promotion_ends_at']}"
        if r['image_src']:
            line += f"\tanh={r['image_src']}"
        out.append(line)
    return f"{len(rows)} bien the (link: {rows[0]['storefront_url']}):\n" + '\n'.join(out)


TOOLS = [list_products, get_price]


# ------------------------------------------------------------------ vong lap

def ask(client: anthropic.Anthropic, question: str,
        history: Optional[List[Dict[str, Any]]] = None) -> tuple:
    """Hoi mot cau, tra ve (cau tra loi, lich su moi, danh sach tool da goi)."""
    messages = list(history or []) + [{'role': 'user', 'content': question}]

    runner = client.beta.messages.tool_runner(
        model=MODEL,
        max_tokens=8000,
        system=SYSTEM_PROMPT,
        tools=TOOLS,
        messages=messages,
    )

    calls, answer = [], ''
    for message in runner:
        for block in message.content:
            if block.type == 'tool_use':
                calls.append({'name': block.name, 'input': block.input})
            elif block.type == 'text' and block.text.strip():
                answer = block.text
        messages.append({'role': 'assistant', 'content': message.content})
        tool_response = runner.generate_tool_call_response()
        if tool_response is not None:
            messages.append(tool_response)

    return answer, messages, calls


def main() -> int:
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

    if not os.getenv('ANTHROPIC_API_KEY'):
        print('Chua co ANTHROPIC_API_KEY trong bien moi truong.', file=sys.stderr)
        return 1

    client = anthropic.Anthropic()

    if len(sys.argv) > 1:
        answer, _, calls = ask(client, ' '.join(sys.argv[1:]))
        for c in calls:
            print(f'  [tool] {c["name"]}({c["input"]})')
        print()
        print(answer)
        return 0

    print('Che do hoi dap. Enter rong de thoat.\n')
    history: List[Dict[str, Any]] = []
    while True:
        try:
            q = input('> ').strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            break
        answer, history, calls = ask(client, q, history)
        for c in calls:
            print(f'  [tool] {c["name"]}({c["input"]})')
        print(f'\n{answer}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
