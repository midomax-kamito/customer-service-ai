"""Build the string that represents a product to the retrieval model, and hash it.

The hash is the single biggest cost control in this phase. A sync that touches
5.000 products but changes 12 descriptions must pay for 12 embeddings, not 5.000.
So the hash covers the exact text **plus the model id and dimension**: a text
that did not change but was embedded by a different model is stale and must be
re-embedded, and only including the model in the hash makes that automatic.

Field order is fixed and the description comes last. Truncation therefore eats
the description first and never the title, vendor or options — the parts a
Vietnamese shopper actually types.
"""

import hashlib

from src.catalog.haravan_mapper import MappedProduct
from src.catalog.models import Product, ProductVariant
from src.config.sections import EmbeddingConfig

# Haravan sellers use a literal "<>" as a "not set" placeholder in option values.
# It reaches the model as noise, so it is dropped at build time.
OPTION_PLACEHOLDER = "<>"


def _clean_option(value: str | None) -> str:
    text = (value or "").strip()
    return "" if text == OPTION_PLACEHOLDER else text


def _dedup_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _compose(
    title: str,
    product_type: str,
    vendor: str,
    tags: str,
    options: list[str],
    skus: list[str],
    description: str,
    config: EmbeddingConfig,
) -> str:
    """Assemble labelled lines, then truncate the description to fit the budget.

    Labels ("Tên sản phẩm:", ...) are kept in Vietnamese because the queries are
    Vietnamese; matching the language of the corpus to the language of the query
    is worth more than the handful of tokens the labels cost.

    The title comes first and twice over, once bare: measured on the real
    catalogue, every product shares brand, category and marketing vocabulary, so
    the few words that actually distinguish one from another have to carry more
    weight than their character count would give them.
    """
    head_lines = [f"{title}", f"Tên sản phẩm: {title}"]
    if product_type:
        head_lines.append(f"Loại: {product_type}")
    if vendor:
        head_lines.append(f"Thương hiệu: {vendor}")
    if tags:
        head_lines.append(f"Từ khoá: {tags}")
    if options and config.max_options_in_text:
        head_lines.append(f"Phiên bản: {', '.join(options[: config.max_options_in_text])}")
    if skus and config.include_sku_in_text:
        head_lines.append(f"Mã SKU: {', '.join(skus)}")

    head = "\n".join(head_lines)
    trimmed = description[: config.description_chars] if config.description_chars else ""
    if not trimmed:
        return head[: config.max_text_chars]

    remaining = config.max_text_chars - len(head) - len("\nMô tả: ")
    if remaining <= 0:
        return head[: config.max_text_chars]
    return f"{head}\nMô tả: {trimmed[:remaining]}"


def build_embedding_text_from_mapped(mapped: MappedProduct, config: EmbeddingConfig) -> str:
    options = _dedup_keep_order(
        [
            _clean_option(value)
            for variant in mapped.variants
            for value in (variant.option1, variant.option2, variant.option3)
        ]
    )
    skus = _dedup_keep_order([variant.sku.strip() for variant in mapped.variants])
    return _compose(
        title=mapped.title,
        product_type=mapped.product_type,
        vendor=mapped.vendor,
        tags=mapped.tags,
        options=options,
        skus=skus,
        description=mapped.description_text,
        config=config,
    )


def build_embedding_text(
    product: Product, variants: list[ProductVariant], config: EmbeddingConfig
) -> str:
    """Same text as the mapped variant, built from persisted rows.

    Only active variants contribute: an option that no longer exists should not
    keep pulling the product into results for it.
    """
    active = [v for v in variants if v.is_active]
    options = _dedup_keep_order(
        [_clean_option(value) for v in active for value in (v.option1, v.option2, v.option3)]
    )
    skus = _dedup_keep_order([(v.sku or "").strip() for v in active])
    return _compose(
        title=product.title,
        product_type=product.product_type,
        vendor=product.vendor,
        tags=product.tags,
        options=options,
        skus=skus,
        description=product.description_text,
        config=config,
    )


def text_hash(text: str, model: str, dim: int) -> str:
    """SHA-256 over text + model + dim.

    The separator is a NUL byte so no combination of text and model can collide
    with a different pair (`"ab"+"c"` vs `"a"+"bc"`).
    """
    payload = "\x00".join([text, model, str(dim)])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def chunk_text(raw: str, chunk_chars: int, overlap_chars: int) -> list[str]:
    """Split a KB document into overlapping character windows.

    Character windows, not sentence windows: Vietnamese abbreviations ("TP.",
    "Q.1") make naive sentence splitting worse than useless, and the overlap
    already covers the boundary case a sentence splitter would be protecting.
    """
    text = (raw or "").strip()
    if not text:
        return []
    if overlap_chars >= chunk_chars:
        raise ValueError("overlap_chars phải nhỏ hơn chunk_chars")

    step = chunk_chars - overlap_chars
    chunks: list[str] = []
    for start in range(0, len(text), step):
        piece = text[start : start + chunk_chars].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_chars >= len(text):
            break
    return chunks


def estimate_tokens(text: str) -> int:
    """Rough char/4 heuristic — for prompt budgeting only, never for billing."""
    return max(1, len(text) // 4)
