"""Unguessable public identifiers.

Legacy debt closed here: the old project used a sequential order number, so any
customer could enumerate other people's orders. Codes are now random over a
Crockford-style base32 alphabet with the visually ambiguous letters removed.
"""

import secrets

# Crockford base32 minus I, L, O, U (misread by humans, and U avoids profanity).
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def random_code(length: int) -> str:
    if length < 1:
        raise ValueError("length must be >= 1")
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def new_order_code(prefix: str, length: int) -> str:
    """Public order code, e.g. ``DH-7K3M9QX2ZP``.

    Both `prefix` and `length` come from config (`orders.order_code_prefix`,
    `orders.order_code_length`) — including the separator, which is simply part
    of the prefix string. Nothing about the shape is hardcoded here.
    """
    return f"{prefix}{random_code(length)}"
