#!/usr/bin/env python
# coding: utf-8
"""Tool cho AI bao gia — logic thuan Python, KHONG dinh gi toi LLM.

Hai ham nay la lop loi. Dung lai nguyen ven o ca hai lop vo:
  - skill / subagent trong Claude Code  (prototype, do do chinh xac)
  - service rieng goi Claude API        (cho nguoi dung cuoi)

Nguon duy nhat: view vw_haravan_sku_current_price.
KHONG doc thang tb_haravan_sku hay tb_haravan_sku_channel_time_price —
view moi la noi ap dieu kien "khuyen mai con hieu luc" va loc hang ban tren web.

Chay thu:  python agent/tools.py
"""
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

# db.py nam o thu muc goc cua repo, khong phai trong agent/
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import get_engine  # noqa: E402

VIEW = 'vw_haravan_sku_current_price'


def list_products() -> List[Dict[str, Any]]:
    """Danh sach toan bo san pham dang ban tren web.

    Dung de tra cuu: khach hoi ten san pham -> tim product_id tuong ung,
    roi goi get_price() voi product_id do.

    KHONG tra ve gia. Gia luon lay tu get_price() de moi noi dung chung
    mot con so, va de danh sach nay khong loi thoi khi gia doi.

    Tra ve moi san pham 1 dong:
        product_id     so nguyen, dung lam tham so cho get_price()
        product_title  ten san pham
        sport_desc     bo mon (Pickle Ball, Bong da, Cau long...)
        group_product  nhom hang (quan ao, giay, vot, phu kien...)
        n_sku          so bien the (mau x size) cua san pham
    """
    # Doc thang 2 bang thay vi qua view: view phai tinh ca gia va dieu kien
    # khuyen mai cho tung bien the roi moi gom nhom — mat ~5s. Danh sach nay
    # khong can gia, nen bo qua duoc phan do va xuong con ~0.3s.
    sql = """
        SELECT  s.product_id,
                MAX(s.product_title)  AS product_title,
                MAX(c.sport_desc)     AS sport_desc,
                MAX(c.group_product)  AS group_product,
                COUNT(*)              AS n_sku
        FROM        tb_haravan_sku s
        LEFT JOIN   tb_1c_sku_classification c ON c.sku = s.sku
        WHERE       s.published_scope = 'global'
        GROUP BY    s.product_id
        ORDER BY    MAX(s.product_title)
    """
    # MAX() vi mot vai san pham co sku chua duoc 1C phan loai (sport_desc NULL);
    # MAX bo qua NULL nen lay duoc gia tri that neu co it nhat 1 sku da phan loai.
    return pd.read_sql(sql, get_engine()).to_dict('records')


def search(sport: Optional[str] = None,
           group: Optional[str] = None,
           keyword: Optional[str] = None,
           on_sale: bool = False,
           min_discount: int = 0) -> List[Dict[str, Any]]:
    """Tim san pham theo bo loc, KEM GIA — moi san pham 1 dong.

    Ham nay ton tai de tra loi cau hoi kieu duyet ("bo mon X co gi dang giam
    gia sau khong?") trong MOT lan goi. Neu khong co no, phai goi list_products
    roi get_price cho tung san pham — cham gap nhieu lan.

    Tham so:
        sport         loc theo bo mon, khop mot phan (Bong chuyen, Pickle Ball...)
        group         loc theo nhom hang (giay, quan ao, vot...)
        keyword       loc theo ten san pham, khop mot phan
        on_sale       True = chi lay san pham dang giam gia
        min_discount  chi lay san pham giam tu N% tro len

    Tra ve moi san pham: product_id, ten, bo mon, nhom hang, khoang gia truoc/sau
    giam, muc giam cao nhat, so bien the, link, va mot sku dai dien.
    """
    where = ["1=1"]
    params: Dict[str, Any] = {}
    if sport:
        where.append('sport_desc LIKE %(sport)s')
        params['sport'] = f'%{sport.strip()}%'
    if group:
        where.append('group_product LIKE %(group)s')
        params['group'] = f'%{group.strip()}%'
    if keyword:
        where.append('product_title LIKE %(kw)s')
        params['kw'] = f'%{keyword.strip()}%'
    if on_sale or min_discount:
        where.append('is_on_sale = 1')
    if min_discount:
        where.append('discount_pct >= %(minpct)s')
        params['minpct'] = int(min_discount)

    sql = f"""
        SELECT  product_id,
                MAX(product_title)   AS product_title,
                MAX(sport_desc)      AS sport_desc,
                MAX(group_product)   AS group_product,
                MIN(price_before)    AS price_before_min,
                MAX(price_before)    AS price_before_max,
                MIN(price_after)     AS price_after_min,
                MAX(price_after)     AS price_after_max,
                MAX(discount_pct)    AS discount_pct_max,
                COUNT(*)             AS n_sku,
                MIN(sku)             AS sku_dai_dien,
                MAX(storefront_url)  AS storefront_url
        FROM    {VIEW}
        WHERE   {' AND '.join(where)}
        GROUP BY product_id
        ORDER BY MAX(discount_pct) DESC, MAX(product_title)
    """
    df = pd.read_sql(sql, get_engine(), params=params)
    return df.where(pd.notna(df), None).to_dict('records')


def get_price(product_id: int,
              color: Optional[str] = None,
              size: Optional[str] = None) -> List[Dict[str, Any]]:
    """Gia cua mot san pham. Bo trong color/size de xem toan bo bien the.

    Day la NGUON DUY NHAT cho moi con so gia. Khong duoc tu tinh, tu nho,
    hay suy ra gia tu bat ky cho nao khac.

    Tham so:
        product_id  lay tu list_products()
        color       loc theo mau, khong phan biet hoa thuong, khop mot phan
                    ("navy" khop "Navy", "Xanh navy")
        size        loc theo size, khop chinh xac khong phan biet hoa thuong
                    ("m" khop "M" nhung khong khop "XXL")

    Tra ve moi bien the 1 dong:
        sku                ma hang — LUON neu ma nay khi bao gia cho khach
        color, size
        price_before       gia truoc giam (gia niem yet)
        price_after        gia khach thuc tra
        is_on_sale         1 = dang giam gia
        discount_pct       % giam
        promotion_ends_at  khuyen mai het han luc nao (None neu khong giam)
        image_src          link anh (None neu Haravan chua co anh)
        storefront_url     link trang san pham cho khach xem

    Danh sach rong nghia la khong tim thay bien the nao khop — hoi lai khach
    mau/size thay vi doan.
    """
    sql = f"""
        SELECT  sku, color, size,
                price_before, price_after, is_on_sale, discount_pct,
                promotion_ends_at, image_src, storefront_url
        FROM    {VIEW}
        WHERE   product_id = %(product_id)s
    """
    params: Dict[str, Any] = {'product_id': int(product_id)}

    if color:
        sql += ' AND LOWER(color) LIKE %(color)s'
        params['color'] = f'%{color.strip().lower()}%'
    if size:
        sql += ' AND LOWER(size) = %(size)s'
        params['size'] = size.strip().lower()

    sql += ' ORDER BY color, CAST(size AS CHAR)'
    df = pd.read_sql(sql, get_engine(), params=params)

    # NaN cua pandas khong serialise sang JSON duoc — doi ve None.
    return df.where(pd.notna(df), None).to_dict('records')


# ------------------------------------------------------------------------ CLI
# De subagent trong Claude Code goi qua Bash:
#     python agent/tools.py list
#     python agent/tools.py price <product_id> [mau] [size]

def _cli(argv: List[str]) -> int:
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

    cmd = argv[0] if argv else ''

    if cmd == 'list':
        rows = list_products()
        print(f'{len(rows)} san pham dang ban tren web')
        print('product_id\tten\tbo_mon\tnhom_hang\tso_sku')
        for r in rows:
            print(f"{r['product_id']}\t{r['product_title']}\t{r['sport_desc']}"
                  f"\t{r['group_product']}\t{r['n_sku']}")
        return 0

    if cmd == 'search':
        # search [--sport X] [--group Y] [--kw Z] [--sale] [--min-pct N]
        kw = {'sport': None, 'group': None, 'keyword': None,
              'on_sale': False, 'min_discount': 0}
        i = 1
        while i < len(argv):
            a = argv[i]
            if a == '--sale':
                kw['on_sale'] = True
            elif a == '--sport' and i + 1 < len(argv):
                kw['sport'] = argv[i + 1]; i += 1
            elif a == '--group' and i + 1 < len(argv):
                kw['group'] = argv[i + 1]; i += 1
            elif a == '--kw' and i + 1 < len(argv):
                kw['keyword'] = argv[i + 1]; i += 1
            elif a == '--min-pct' and i + 1 < len(argv):
                kw['min_discount'] = int(argv[i + 1]); i += 1
            i += 1

        rows = search(**kw)
        if not rows:
            print('Khong co san pham nao khop bo loc.')
            return 0
        print(f'{len(rows)} san pham')
        print('product_id\tten\tbo_mon\tnhom_hang\tgia_truoc\tgia_sau\tgiam_pct\tso_sku\tlink')
        for r in rows:
            def rng(a, b):
                return f'{a:.0f}' if a == b else f'{a:.0f}-{b:.0f}'
            print(f"{r['product_id']}\t{r['product_title']}\t{r['sport_desc']}"
                  f"\t{r['group_product']}"
                  f"\t{rng(r['price_before_min'], r['price_before_max'])}"
                  f"\t{rng(r['price_after_min'], r['price_after_max'])}"
                  f"\t{r['discount_pct_max']:.0f}\t{r['n_sku']}\t{r['storefront_url']}")
        return 0

    if cmd == 'price':
        if len(argv) < 2:
            print('Thieu product_id. Vi du: price 1062684105 navy S', file=sys.stderr)
            return 2
        rows = get_price(int(argv[1]),
                         argv[2] if len(argv) > 2 else None,
                         argv[3] if len(argv) > 3 else None)
        if not rows:
            print('Khong co bien the nao khop.')
            return 0
        print(f"{len(rows)} bien the | link: {rows[0]['storefront_url']}")
        print('sku\tmau\tsize\tgia_truoc_giam\tgia_sau_giam\tgiam_pct\thet_han\tanh')
        for r in rows:
            print(f"{r['sku']}\t{r['color']}\t{r['size']}"
                  f"\t{r['price_before']:.0f}\t{r['price_after']:.0f}"
                  f"\t{r['discount_pct']:.0f}\t{r['promotion_ends_at'] or ''}"
                  f"\t{r['image_src'] or ''}")
        return 0

    print(__doc__)
    print('Lenh: list | price <product_id> [mau] [size]', file=sys.stderr)
    return 2


# ------------------------------------------------------------------ chay thu

def _demo() -> None:
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    pd.set_option('display.width', 260)

    products = list_products()
    print(f'list_products(): {len(products)} san pham')
    for p in products[:3]:
        print(f"  {p['product_id']}  {p['product_title'][:44]:46} "
              f"{p['sport_desc']} / {p['group_product']} ({p['n_sku']} sku)")

    # Ca kiem chung: Ao Polo Pickleball Kamito Heart, Navy -> 350.000 => 199.000
    heart = next((p for p in products if 'Heart' in (p['product_title'] or '')
                  and p['product_title'].startswith('Áo Polo')), None)
    if heart:
        print(f"\nget_price({heart['product_id']}, color='navy'):")
        for r in get_price(heart['product_id'], color='navy'):
            print(f"  {r['sku']:16} {r['color']}/{r['size']:4} "
                  f"{r['price_before']:>10,.0f} -> {r['price_after']:>10,.0f} "
                  f"({r['discount_pct']:.0f}%)")

        print(f"\nget_price({heart['product_id']}, color='navy', size='S'):")
        print(' ', get_price(heart['product_id'], color='navy', size='S'))

        print('\nloc khong khop gi (size 5XL):',
              get_price(heart['product_id'], size='5XL'))


if __name__ == '__main__':
    raise SystemExit(_cli(sys.argv[1:]) if len(sys.argv) > 1 else (_demo() or 0))
