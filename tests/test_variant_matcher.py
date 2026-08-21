"""The cases that made the legacy matcher sell the wrong size.

Each test below names a defect that actually reached a customer, which is why
they are pinned rather than left to a broad "matching works" assertion.
"""

from dataclasses import dataclass

from src.agent.variant_matcher import (
    find_matching_variants,
    normalise_for_match,
    tokenise,
    variant_matches,
)


@dataclass
class V:
    title: str
    option1: str | None = None
    option2: str | None = None
    option3: str | None = None


def matches(variant: V, hint: str) -> bool:
    return variant_matches(
        variant.title, variant.option1, variant.option2, variant.option3, tokenise(hint)
    )


def test_short_token_never_matches_as_substring():
    """"M" must not find "Xám": the bug that shipped size XL to a size-M order."""
    assert not matches(V("Xám / XL", "Xám", "XL"), "M")
    assert not matches(V("Xanh lam / L", "Xanh lam", "L"), "S")
    assert not matches(V("Đen sẫm / 40", "Đen sẫm", "40"), "L")


def test_short_token_matches_exactly():
    assert matches(V("Đen / M", "Đen", "M"), "M")
    assert matches(V("Đen / M", "Đen", "M"), "đen m")


def test_separator_forms_are_equivalent():
    """The model renders "Đen/M" off the context block; storage says "Đen / M"."""
    variant = V("Đen / M", "Đen", "M")
    for hint in ("Đen/M", "Đen / M", "Đen M", "đen,m"):
        assert matches(variant, hint), hint


def test_long_token_may_match_as_substring():
    """4+ characters is the threshold, so "xanh" reaches inside "Xanh nhạt"."""
    assert matches(V("Xanh nhạt / M", "Xanh nhạt", "M"), "xanh")
    assert matches(V("Xanh nhạt / M", "Xanh nhạt", "M"), "xanh nhạt")


def test_every_token_must_hit():
    variant = V("Đen / M", "Đen", "M")
    assert not matches(variant, "Đen XL")


def test_placeholder_option_is_stripped():
    """Haravan writes "<>" into options a product does not use."""
    assert normalise_for_match("<>Đen") == "đen"
    assert matches(V("Đen", "Đen", "<>"), "Đen")


def test_empty_hint_returns_everything():
    """"Còn hàng không?" is a question about the product, not one variant."""
    variants = [V("Đen / M"), V("Trắng / L")]
    assert len(find_matching_variants(variants, None)) == 2
    assert len(find_matching_variants(variants, "   ")) == 2


def test_find_matching_variants_filters():
    variants = [V("Đen / M", "Đen", "M"), V("Xám / XL", "Xám", "XL")]
    found = find_matching_variants(variants, "M")
    assert [v.title for v in found] == ["Đen / M"]
