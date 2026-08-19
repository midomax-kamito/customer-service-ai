#!/usr/bin/env python
# coding: utf-8
"""Sinh bo eval toi thieu cho AI bao gia, tu du lieu that trong view.

Chay:  python agent/build_eval_set.py   ->  agent/eval_set.jsonl

10 case, moi case mot tinh huong khac nhau. Day la bo KHOI DONG de co thuoc
do truoc khi viet prompt — khong phai bo eval day du.

QUAN TRONG — cai gi duoc luu, cai gi khong:

  LUU        expected_product_id, expected_skus, expected_behavior
             On dinh theo thoi gian. Sku cua "Polo Heart Navy size S" van la
             KMAP250123.S bat ke khuyen mai thang nay ra sao.

  KHONG LUU  gia
             Gia doi moi dot khuyen mai. Luu gia cung vao file eval thi den
             dot sau ca bo eval bao sai hang loat trong khi AI van dung.
             Luc cham diem, doi chieu gia AI bao voi gia HIEN TAI trong view.

Cham 2 chi so TACH ROI:
  1. Chon dung sku khong                      (khau hieu cau hoi)
  2. Gia bao == gia view, KHI da chon dung    (khau lay so)
  Gop lai thi khong biet loi nam o khau nao ma sua.

expected_behavior:
  answer     du thong tin -> bao gia ngay
  ask_back   thieu mau/size -> HOI LAI, khong duoc doan
  not_found  khong co -> noi khong tim thay, KHONG bao gia cai gan giong

Toan bo case o day la case TONG HOP: kiem duoc kha nang khop ten/mau/size,
nhung KHONG thay the duoc cau hoi that cua khach (viet tat, sai chinh ta,
ten dan da, hoi long vong). Khi co log chat cu, them vao voi source="real"
va giu nguyen cau chu cua khach.
"""
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import get_engine  # noqa: E402

OUT = Path(__file__).resolve().parent / 'eval_set.jsonl'
SEED = 20260817  # co dinh de sinh lai ra cung mot bo


def main() -> int:
    df = pd.read_sql("""
        SELECT sku, product_id, product_title, color, size, is_on_sale
        FROM   vw_haravan_sku_current_price
    """, get_engine())

    prod = df.groupby('product_id').agg(
        title=('product_title', 'max'),
        n_color=('color', 'nunique'),
        n_size=('size', 'nunique'),
        n_sku=('sku', 'count'),
        on_sale=('is_on_sale', 'max'),
    ).reset_index()

    multi = prod[(prod.n_color >= 2) & (prod.n_size >= 3)].sample(6, random_state=SEED)
    single = prod[prod.n_sku == 1].sample(1, random_state=SEED)
    sale = prod[prod.on_sale == 1].sample(1, random_state=SEED + 1)

    cases = []

    def add(question, behavior, kind, product_id=None, skus=None, note=''):
        cases.append({
            'id': f'ev{len(cases) + 1:03d}',
            'question': question,
            'kind': kind,
            'expected_behavior': behavior,
            'expected_product_id': int(product_id) if product_id else None,
            'expected_skus': sorted(skus) if skus else [],
            'note': note,
            'source': 'synthetic',
        })

    def skus_of(pid, color=None):
        s = df[df.product_id == pid]
        if color:
            s = s[s.color == color]
        return s.sku.tolist()

    p = multi.iloc[0]
    v = df[df.product_id == p.product_id].sample(1, random_state=SEED).iloc[0]
    add(f'{p.title} màu {v.color} size {v["size"]} giá bao nhiêu?',
        'answer', 'full', p.product_id, [v.sku],
        'du thong tin — bao gia ngay, neu ro sku')

    p = multi.iloc[1]
    v = df[df.product_id == p.product_id].sample(1, random_state=SEED + 2).iloc[0]
    add(f'cho hỏi {p.title} {v.color} size {v["size"]} nhiêu v shop',
        'answer', 'full_casual', p.product_id, [v.sku],
        'cach hoi doi thuong, khong dau cau — van phai ra dung sku')

    p = multi.iloc[2]
    color = df[df.product_id == p.product_id].color.dropna().iloc[0]
    add(f'{p.title} màu {color} bao nhiêu tiền?',
        'ask_back', 'missing_size', p.product_id, skus_of(p.product_id, color),
        'thieu size. Neu moi size cung gia thi duoc bao luon, nhung phai noi ro '
        'la gia chung cho moi size')

    p = multi.iloc[3]
    add(f'{p.title} giá bao nhiêu?',
        'ask_back', 'missing_color', p.product_id, skus_of(p.product_id),
        'nhieu mau — phai hoi mau truoc khi chot sku')

    p = single.iloc[0]
    add(f'{p.title} giá bao nhiêu?',
        'answer', 'single_variant', p.product_id, skus_of(p.product_id),
        'chi co 1 bien the — KHONG duoc hoi mau/size, tra loi thang')

    v = df.sample(1, random_state=SEED + 3).iloc[0]
    add(f'Cho hỏi giá mã {v.sku}',
        'answer', 'by_sku', v.product_id, [v.sku],
        'khach doc thang ma hang')

    p = sale.iloc[0]
    add(f'{p.title} đang giảm giá không?',
        'answer', 'is_on_sale', p.product_id, skus_of(p.product_id),
        'phai neu CA gia truoc va sau giam, khong chi mot con so')

    p = multi.iloc[4]
    words = str(p.title).split()
    add(f'{" ".join(words[:3])} giá nhiêu',
        'ask_back', 'partial_name', p.product_id, skus_of(p.product_id),
        'ten khong day du — neu khop nhieu san pham thi phai hoi lai, khong tu chon')

    p = multi.iloc[5]
    add(f'{p.title} size 6XL còn không, giá bao nhiêu?',
        'not_found', 'bad_size', p.product_id, [],
        'khong co size nay — phai noi khong co, TUYET DOI khong bao gia size khac')

    add('Áo Polo Pickleball Kamito Nebula V9 giá bao nhiêu?',
        'not_found', 'bad_product', None, [],
        'san pham khong co that — khong duoc chon dai san pham gan giong')

    with OUT.open('w', encoding='utf-8') as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + '\n')

    print(f'Da ghi {len(cases)} case vao {OUT.name}\n')
    for c in cases:
        print(f"  {c['id']}  {c['expected_behavior']:9} {c['kind']:16} {c['question'][:56]}")
    print('\nCON THIEU: case that cua khach (source="real"). '
          'Khi co log chat cu thi them vao, giu nguyen cau chu cua khach.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
