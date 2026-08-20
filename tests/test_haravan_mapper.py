"""Mapper and HTML-stripping tests.

Fixtures mirror the payload captured from the live store on 2026-08-20, including
the two surprises: prices as JSON decimals and negative inventory.
"""

import pytest

from src.catalog.embedding_text import build_embedding_text_from_mapped, chunk_text, text_hash
from src.catalog.haravan_mapper import (
    ProductMappingError,
    map_haravan_product,
    pick_image_url,
    to_vnd,
)
from src.catalog.html_text import strip_html
from src.config.sections import EmbeddingConfig


def raw_product(**overrides):
    payload = {
        "id": 1075675388,
        "title": "  Giày chạy bộ KAMITO Ranger  ",
        "body_html": "<p>Đế <b>êm</b></p><p>Nhẹ &amp; bền</p>",
        "vendor": "KAMITO",
        "product_type": "Chạy bộ",
        "tags": "giay, chay bo, nam",
        "handle": "giay-chay-bo-ranger",
        "images": [
            {"src": "https://cdn/second.jpg", "position": 2},
            {"src": "https://cdn/first.jpg", "position": 1},
        ],
        "variants": [
            {
                "id": 111,
                "title": "Đen / 42",
                "sku": "KMT-RNG-42",
                "price": 850000.0000,
                "inventory_quantity": 5,
                "inventory_management": "haravan",
                "option1": "Đen",
                "option2": "42",
                "option3": None,
            }
        ],
    }
    payload.update(overrides)
    return payload


class TestStripHtml:
    def test_removes_tags_and_decodes_safe_entities(self):
        assert strip_html("<p>Đế <b>êm</b></p><p>Nhẹ &amp; bền</p>") == "Đế êm\nNhẹ & bền"

    def test_drops_script_content_entirely(self):
        assert "alert" not in strip_html("<div>ok</div><script>alert(1)</script>")

    def test_does_not_rebuild_markup_from_entities(self):
        """The whole point of the entity whitelist: escaped markup must stay dead.

        `&lt;` is left as the literal five characters rather than decoded — inert
        text, where decoding would hand a live `<script>` to the next renderer.
        """
        result = strip_html("Ví dụ: &lt;script&gt;alert(1)&lt;/script&gt;")
        assert "<script>" not in result
        assert "&lt;script&gt;" in result

    def test_numeric_entities_for_angle_brackets_are_dropped(self):
        assert "<" not in strip_html("&#60;img&#62; &#x3c;b&#x3e;")

    def test_empty_input(self):
        assert strip_html(None) == ""
        assert strip_html("") == ""

    def test_collapses_whitespace_but_keeps_line_breaks(self):
        assert strip_html("<p>a    b</p>\n\n\n<p>c</p>") == "a b\nc"


class TestPrice:
    def test_json_decimal_rounds_not_truncates(self):
        assert to_vnd(849999.9999, 1) == 850000

    def test_string_price_is_accepted(self):
        assert to_vnd("850000", 1) == 850000

    @pytest.mark.parametrize("bad", [-1, "abc", None, 1e12])
    def test_unusable_price_raises(self, bad):
        with pytest.raises(ProductMappingError):
            to_vnd(bad, 1)


class TestMapProduct:
    def test_maps_all_fields(self):
        mapped = map_haravan_product(raw_product())
        assert mapped.haravan_id == 1075675388
        assert mapped.title == "Giày chạy bộ KAMITO Ranger"
        assert mapped.description_text == "Đế êm\nNhẹ & bền"
        assert mapped.image_url == "https://cdn/first.jpg"
        assert mapped.variants[0].price == 850000

    def test_negative_inventory_is_preserved(self):
        """Observed on the live store. Clamping here would hide a real data problem."""
        payload = raw_product()
        payload["variants"][0]["inventory_quantity"] = -4
        assert map_haravan_product(payload).variants[0].inventory_quantity == -4

    def test_missing_images_key(self):
        payload = raw_product()
        payload.pop("images")
        assert map_haravan_product(payload).image_url is None
        assert pick_image_url({}) is None

    def test_missing_title_raises(self):
        with pytest.raises(ProductMappingError):
            map_haravan_product(raw_product(title="  "))

    def test_one_bad_variant_price_fails_the_product_not_the_run(self):
        payload = raw_product()
        payload["variants"].append({"id": 222, "price": "free"})
        with pytest.raises(ProductMappingError):
            map_haravan_product(payload)

    def test_nulls_become_empty_strings(self):
        payload = raw_product(vendor=None, product_type=None, tags=None, body_html=None)
        mapped = map_haravan_product(payload)
        assert (mapped.vendor, mapped.product_type, mapped.tags) == ("", "", "")
        assert mapped.description_text == ""


class TestEmbeddingText:
    def test_includes_sku_and_options_and_drops_placeholder(self):
        payload = raw_product()
        payload["variants"][0]["option3"] = "<>"
        config = EmbeddingConfig(include_sku_in_text=True)
        text = build_embedding_text_from_mapped(map_haravan_product(payload), config)
        assert "KMT-RNG-42" in text
        assert "Đen" in text
        assert "<>" not in text

    def test_truncation_eats_description_not_title(self):
        payload = raw_product(body_html="<p>" + "x" * 5000 + "</p>")
        config = EmbeddingConfig(max_text_chars=300)
        text = build_embedding_text_from_mapped(map_haravan_product(payload), config)
        assert len(text) <= 300
        assert "Giày chạy bộ KAMITO Ranger" in text

    def test_hash_is_stable_and_model_sensitive(self):
        assert text_hash("a", "m", 1536) == text_hash("a", "m", 1536)
        assert text_hash("a", "m", 1536) != text_hash("a", "m2", 1536)
        assert text_hash("a", "m", 1536) != text_hash("a", "m", 768)

    def test_hash_separator_prevents_collision(self):
        assert text_hash("ab", "c", 1) != text_hash("a", "bc", 1)


class TestChunkText:
    def test_overlapping_windows_cover_everything(self):
        chunks = chunk_text("abcdefghij", chunk_chars=4, overlap_chars=1)
        assert chunks == ["abcd", "defg", "ghij"]
        # Every character of the source appears in at least one chunk.
        assert set("abcdefghij") <= set("".join(chunks))

    def test_short_text_is_one_chunk(self):
        assert chunk_text("ngắn", 100, 10) == ["ngắn"]

    def test_empty_text_yields_nothing(self):
        assert chunk_text("   ", 100, 10) == []

    def test_overlap_must_be_smaller_than_chunk(self):
        with pytest.raises(ValueError):
            chunk_text("abc", 10, 10)
