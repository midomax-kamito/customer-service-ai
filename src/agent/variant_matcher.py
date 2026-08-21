"""Match what a customer called a variant against what the catalogue calls it.

Ported from the legacy `src/lib/tools/match-variant-title.ts` with its rules
intact, because each rule closed a defect that reached real customers.

The naive version — substring search over title plus all three options — is
wrong in a way that stays invisible until Vietnamese colour names hit it, and a
wrong match here becomes a wrong `variant_id` on a real order. The order is then
internally consistent (price and stock still come from the database), so nothing
downstream catches it.
"""

import re

# Below this length a token must match EXACTLY.
#
# "m" is a substring of "xám", "lam" and "sẫm", so substring matching made
# check_stock(id, "M") answer "Xám / XL" — and the model handed that variant to
# create_order for a customer who asked for size M. Same trap: "s" inside "sẫm",
# "l" inside "lam", "4" inside sizes 40-45.
MIN_SUBSTRING_TOKEN = 4

# Haravan writes "<>" into an option a product does not use.
_PLACEHOLDER = re.compile(r"<>")
_WHITESPACE = re.compile(r"\s+")
# "Đen / M", "Đen/M" and "Đen M" must reduce to the same tokens: the model
# renders a variant off the context block as "Đen/M" while the catalogue stores
# "Đen / M", and without this the customer was told the colour did not exist.
_SEPARATORS = re.compile(r"[/,]|\s+")


def normalise_for_match(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE.sub(" ", _PLACEHOLDER.sub("", value).lower()).strip()


def tokenise(value: str | None) -> list[str]:
    return [token for token in _SEPARATORS.split(normalise_for_match(value)) if token]


def variant_matches(
    title: str | None,
    option1: str | None,
    option2: str | None,
    option3: str | None,
    needle_tokens: list[str],
) -> bool:
    """True when EVERY token the customer named hits some axis of this variant.

    Short tokens match only by equality; longer ones may match as a substring,
    which is what lets "xanh nhạt" find "Xanh nhạt / M" without letting "m" find
    "Xám".
    """
    if not needle_tokens:
        return False

    axes = [normalise_for_match(option) for option in (option1, option2, option3)]
    # The title contributes its own tokens so an option-less product, which
    # carries nothing but a title, is still reachable.
    axis_tokens = {axis for axis in axes if axis} | set(tokenise(title))

    whole = normalise_for_match(
        " ".join(part for part in (title, option1, option2, option3) if part)
    )

    for token in needle_tokens:
        if token in axis_tokens:
            continue
        if len(token) >= MIN_SUBSTRING_TOKEN and token in whole:
            continue
        return False
    return True


def find_matching_variants(variants, hint: str | None):
    """Filter an iterable of variant rows by a free-text hint.

    An empty hint matches everything: "còn hàng không?" without naming a colour
    or size is a question about the product, not about one variant.
    """
    tokens = tokenise(hint)
    if not tokens:
        return list(variants)
    return [
        variant
        for variant in variants
        if variant_matches(variant.title, variant.option1, variant.option2, variant.option3, tokens)
    ]
