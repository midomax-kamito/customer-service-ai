"""Map a raw Haravan product payload onto the local model shape.

Shaped from a real response captured on 2026-08-20, not from the docs. Three
things the docs get wrong and this module handles:

* `price` arrives as a JSON decimal (`850000.0000`) even though VND has no minor
  unit. It is **rounded**, never truncated: 849999.9999 becoming 849999 in a
  quote is a real money bug.
* `inventory_quantity` can be **negative** on the live store (observed: -4). It
  is stored as-is; the "can we sell it" question is answered by a `> 0` filter
  further down, not by clamping here.
* `images` may be **absent** rather than an empty list.

Parsing is deliberately forgiving — one odd product must not kill a whole sync —
but an unusable price raises, because a nonsense price normalised to 0 would
become a free product in the bot's answers. The caller counts the failure and
moves to the next product.
"""

from dataclasses import dataclass, field
from typing import Any

from src.catalog.html_text import strip_html

# Description is only ever used for embedding and prompts, so cap it early to
# keep both token cost and row size sane.
MAX_DESCRIPTION_CHARS = 5000
# Postgres BIGINT is far larger, but a VND price above this is certainly bad data.
MAX_REASONABLE_PRICE_VND = 10_000_000_000


class ProductMappingError(ValueError):
    """One product could not be mapped. Never fatal to the run."""


@dataclass(slots=True)
class MappedVariant:
    haravan_variant_id: int
    sku: str
    title: str
    price: int
    inventory_quantity: int
    inventory_management: str
    option1: str | None
    option2: str | None
    option3: str | None


@dataclass(slots=True)
class MappedProduct:
    haravan_id: int
    title: str
    description_text: str
    vendor: str
    product_type: str
    tags: str
    handle: str
    image_url: str | None
    variants: list[MappedVariant] = field(default_factory=list)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _optional_text(value: Any) -> str | None:
    text = _text(value)
    return text or None


def to_vnd(raw: Any, variant_id: Any) -> int:
    """Round a Haravan price to whole VND, or refuse it."""
    try:
        price = round(float(raw))
    except (TypeError, ValueError) as exc:
        raise ProductMappingError(f"variant {variant_id}: giá không đọc được ({raw!r})") from exc
    if price < 0 or price > MAX_REASONABLE_PRICE_VND:
        raise ProductMappingError(f"variant {variant_id}: giá không dùng được ({raw!r})")
    return price


def _to_int(raw: Any, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def pick_image_url(product: dict[str, Any]) -> str | None:
    """First image by `position`, falling back to array order."""
    images = product.get("images") or []
    if not isinstance(images, list):
        return None
    usable = [img for img in images if isinstance(img, dict) and _text(img.get("src"))]
    if not usable:
        return None
    usable.sort(key=lambda img: _to_int(img.get("position"), 0))
    return _text(usable[0].get("src"))


def map_variant(raw: dict[str, Any]) -> MappedVariant:
    variant_id = raw.get("id")
    if variant_id is None:
        raise ProductMappingError("variant thiếu id")
    return MappedVariant(
        haravan_variant_id=int(variant_id),
        sku=_text(raw.get("sku")),
        title=_text(raw.get("title")),
        price=to_vnd(raw.get("price"), variant_id),
        inventory_quantity=_to_int(raw.get("inventory_quantity"), 0),
        inventory_management=_text(raw.get("inventory_management")),
        option1=_optional_text(raw.get("option1")),
        option2=_optional_text(raw.get("option2")),
        option3=_optional_text(raw.get("option3")),
    )


def map_haravan_product(raw: dict[str, Any]) -> MappedProduct:
    """Raw payload -> `MappedProduct`. Raises `ProductMappingError` on bad data."""
    product_id = raw.get("id")
    title = _text(raw.get("title"))
    if product_id is None:
        raise ProductMappingError("product thiếu id")
    if not title:
        raise ProductMappingError(f"product {product_id}: thiếu title")

    raw_variants = raw.get("variants") or []
    if not isinstance(raw_variants, list):
        raise ProductMappingError(f"product {product_id}: variants không phải mảng")

    return MappedProduct(
        haravan_id=int(product_id),
        title=title,
        description_text=strip_html(raw.get("body_html"))[:MAX_DESCRIPTION_CHARS],
        vendor=_text(raw.get("vendor")),
        product_type=_text(raw.get("product_type")),
        tags=_text(raw.get("tags")),
        handle=_text(raw.get("handle")),
        image_url=pick_image_url(raw),
        variants=[map_variant(v) for v in raw_variants if isinstance(v, dict)],
    )
