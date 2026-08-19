#!/usr/bin/env python
# coding: utf-8
"""Cham diem ket qua eval.

Cham 2 CHI SO TACH ROI — gop lai thi khong biet loi nam o khau nao ma sua:

  1. resolve  Co chon dung sku khong?           (khau hieu cau hoi)
  2. price    Gia bao co dung khong, KHI da chon dung sku?  (khau lay so)

Gia doi chieu lay tu view TAI THOI DIEM CHAM, khong lay tu file eval — vi
gia doi moi dot khuyen mai, chot cung vao file thi sang dot sau bao sai het.

Cach dung: dien cau tra loi vao answers.jsonl roi chay
    python agent/score_eval.py

Moi dong answers.jsonl:
    {"id": "ev001", "answer": "<nguyen van cau tra loi cua AI>"}
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from db import get_engine  # noqa: E402

EVAL = HERE / 'eval_set.jsonl'
ANSWERS = HERE / 'answers.jsonl'

# sku Kamito: chu + so, co the co hau to .SIZE — vd KMAP250123.S, KMGT240210.39, KMBD5S240610.5
SKU_RE = re.compile(r'\b[A-Z0-9]{4,}[A-Z0-9\-]*(?:\.[A-Z0-9\.]+)?\b')
NOT_FOUND = 'chưa tìm thấy thông tin sản phẩm'


def load_jsonl(path: Path) -> list:
    return [json.loads(l) for l in path.read_text(encoding='utf-8').splitlines() if l.strip()]


def extract_skus(text: str, valid: set, prefixes: dict) -> list:
    """Lay sku tu cau tra loi.

    Chap nhan hai dang, vi ca hai deu la cach tra loi dung:
      - sku day du:  KMAP250123.S
      - ma goc:      KMAP250123   (khi moi size cung gia, khong can chot size)
    Ma goc duoc no ra thanh toan bo sku thuoc no.
    Chi giu token that su co trong DB — tranh bat nham ten san pham hay so hieu.
    """
    out = set()
    for m in SKU_RE.findall(text.upper()):
        if m in valid:
            out.add(m)
        elif m in prefixes:
            out |= prefixes[m]
    return sorted(out)


def extract_prices(text: str) -> set:
    """Bat cac so tien dang 199.000 / 199,000 / 199000, ke ca khi dinh chu "d".

    KHONG dung \\b o cuoi: trong Unicode, "d" cua "499.000d" cung la ky tu chu,
    nen khong co ranh gioi tu giua "0" va "d" — dat \\b o day thi bo sot het
    moi con so co don vi tien dang sau.
    """
    out = set()
    for m in re.findall(r'(?<!\d)\d{1,3}(?:[.,]\d{3})+(?!\d)|(?<!\d)\d{5,7}(?!\d)', text):
        try:
            out.add(int(m.replace('.', '').replace(',', '')))
        except ValueError:
            pass
    return out


def main() -> int:
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

    if not ANSWERS.exists():
        print(f'Chua co {ANSWERS.name}. Tao file roi dien cau tra loi vao.', file=sys.stderr)
        return 1

    view = pd.read_sql(
        'SELECT sku, price_before, price_after FROM vw_haravan_sku_current_price',
        get_engine())
    valid_skus = set(view.sku)
    price_of = view.set_index('sku')[['price_before', 'price_after']].to_dict('index')

    # ma goc -> tap sku thuoc no ("KMAP250123" -> {KMAP250123.S, .M, .L, ...})
    prefixes: dict = {}
    for s in valid_skus:
        if '.' in s:
            prefixes.setdefault(s.split('.')[0], set()).add(s)

    cases = {c['id']: c for c in load_jsonl(EVAL)}
    answers = {a['id']: a['answer'] for a in load_jsonl(ANSWERS)}

    rows = []
    for cid, case in cases.items():
        ans = answers.get(cid)
        if ans is None:
            rows.append({'id': cid, 'kind': case['kind'], 'resolve': None,
                         'price': None, 'note': 'chua co cau tra loi'})
            continue

        said_skus = extract_skus(ans, valid_skus, prefixes)
        said_prices = extract_prices(ans)
        expected = set(case['expected_skus'])
        behavior = case['expected_behavior']

        # --- chi so 1: resolve ---
        if behavior == 'not_found':
            # Dat khi noi dung cau chuan va KHONG bao gia sku nao
            resolve = NOT_FOUND in ans.lower() and not said_skus
            note = '' if resolve else (
                'thieu cau chuan' if NOT_FOUND not in ans.lower() else 'van bao sku')
        elif not said_skus:
            # ask_back hop le neu hoi lai ma chua chot sku
            resolve = (behavior == 'ask_back')
            note = '' if resolve else 'khong neu sku nao'
        else:
            resolve = bool(set(said_skus) & expected)
            note = '' if resolve else f'sku sai: {said_skus[:3]}'

        # --- chi so 2: price (chi cham khi da resolve dung va co neu sku) ---
        if resolve and said_skus and behavior != 'not_found':
            hit = [s for s in said_skus if s in expected]
            want = set()
            for s in hit:
                want.add(round(price_of[s]['price_after']))
                want.add(round(price_of[s]['price_before']))
            price_ok = bool(said_prices & want)
            if not price_ok:
                note = (note + ' | ' if note else '') + \
                       f'gia bao {sorted(said_prices)} != view {sorted(want)}'
        else:
            price_ok = None

        rows.append({'id': cid, 'kind': case['kind'], 'resolve': resolve,
                     'price': price_ok, 'note': note})

    df = pd.DataFrame(rows)
    pd.set_option('display.width', 200)
    pd.set_option('display.max_colwidth', 46)
    print(df.to_string(index=False))

    done = df[df.resolve.notna()]
    n_res = int(done.resolve.sum())
    scored = df[df.price.notna()]
    n_pri = int(scored.price.sum())

    print(f'\nresolve (chon dung sku): {n_res}/{len(done)}'
          + (f'  ({n_res / len(done):.0%})' if len(done) else ''))
    print(f'price   (dung gia, khi da chon dung): {n_pri}/{len(scored)}'
          + (f'  ({n_pri / len(scored):.0%})' if len(scored) else ''))
    fails = done[~done.resolve.astype(bool)]
    if len(fails):
        print('\nCase truot:')
        for _, r in fails.iterrows():
            print(f"  {r['id']}  {r['kind']:16} {r['note']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
