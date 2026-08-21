"""Vietnamese mobile number normalisation.

The one rule that matters: this module NEVER repairs a number. It accepts the
ways a real person writes a valid number (spaces, dots, dashes, +84, 0084) and
rejects everything else. The legacy prompt had to spell out "không tự sửa, không
tự đoán, không tự thêm bớt chữ số" because a helpful auto-fix turns a typo into a
parcel delivered to a stranger.
"""

import re

# Valid VN mobile prefixes after normalisation to the leading-zero form. This is
# the published carrier allocation, not a guess; a landline (02x) is rejected
# because the shop needs a number that can receive the delivery call.
MOBILE_PREFIXES = (
    "032",
    "033",
    "034",
    "035",
    "036",
    "037",
    "038",
    "039",  # Viettel
    "070",
    "076",
    "077",
    "078",
    "079",  # Mobifone
    "081",
    "082",
    "083",
    "084",
    "085",
    "088",  # Vinaphone
    "056",
    "058",  # Vietnamobile
    "059",  # Gmobile
    "086",
    "096",
    "097",
    "098",  # Viettel
    "089",
    "090",
    "093",  # Mobifone
    "091",
    "094",  # Vinaphone
    "092",  # Vietnamobile
    "099",  # Gmobile
)

# Separators a human types. Everything else is a reason to reject.
_SEPARATORS = re.compile(r"[\s.\-()]+")
_DIGITS_ONLY = re.compile(r"^\d+$")


class InvalidPhoneError(ValueError):
    """Carries a message the bot can read aloud to the customer."""


def normalise_vn_phone(raw: str | None) -> str:
    """Return the number as `0xxxxxxxxx`, or raise `InvalidPhoneError`.

    Accepts `+84…`, `0084…`, `84…` and `0…`, with spaces, dots, dashes or
    brackets anywhere. Rejects anything that is not exactly ten digits ending on
    a known mobile prefix.
    """
    if not raw or not raw.strip():
        raise InvalidPhoneError("Chưa có số điện thoại")

    cleaned = _SEPARATORS.sub("", raw.strip())

    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if not _DIGITS_ONLY.match(cleaned):
        raise InvalidPhoneError(f"Số điện thoại '{raw}' có ký tự không hợp lệ")

    # Country code, longest form first so 0084 is not read as a leading zero.
    if cleaned.startswith("0084"):
        cleaned = "0" + cleaned[4:]
    elif cleaned.startswith("84") and len(cleaned) == 11:
        cleaned = "0" + cleaned[2:]

    if len(cleaned) != 10 or not cleaned.startswith("0"):
        raise InvalidPhoneError(
            f"Số điện thoại '{raw}' không hợp lệ — số di động Việt Nam có 10 chữ số bắt đầu bằng 0"
        )
    if not cleaned.startswith(MOBILE_PREFIXES):
        raise InvalidPhoneError(f"Số điện thoại '{raw}' không phải đầu số di động Việt Nam")
    return cleaned


def is_valid_vn_phone(raw: str | None) -> bool:
    try:
        normalise_vn_phone(raw)
        return True
    except InvalidPhoneError:
        return False


def mask_phone(phone: str) -> str:
    """`0912345678` -> `0912***678`. Logs must never carry a full number."""
    if len(phone) < 7:
        return "***"
    return f"{phone[:4]}***{phone[-3:]}"
