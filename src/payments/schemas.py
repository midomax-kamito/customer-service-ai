"""The shape of a SePay webhook POST.

Field names verified 2026-08-21 against docs.sepay.vn/tich-hop-webhooks.html and
against the legacy project's schema, which processed real transfers for months.

Loose in two directions on purpose:

* **Unknown keys pass through.** SePay adding a field must not start rejecting
  real payments.
* **Numeric fields accept strings.** JSON emitters disagree about quoting large
  integers, and 400-ing a genuine transfer is worse than a lenient parse.

Strict where it matters: nothing here is trusted as an amount owed.
`transfer_amount` is only ever COMPARED against a total read from our own
database (see `sepay_webhook`).

Over-long text is TRUNCATED, not rejected. Rejecting leaves no audit row at all —
money arrives and the system knows nothing about it. The order code sits at the
front of `content`, so the first N characters lose nothing that matters.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_CONTENT_CHARS = 2000
MAX_LABEL_CHARS = 100


def _truncate(value: Any, limit: int) -> str:
    if value is None:
        return ""
    return str(value)[:limit]


class SepayWebhookPayload(BaseModel):
    # Extra keys retained so `raw_payload` can store what SePay actually sent.
    model_config = ConfigDict(extra="allow")

    # SePay's transaction id. THE idempotency key — the one field with no
    # fallback, because without it a retry is indistinguishable from a second
    # payment.
    id: int
    gateway: str = ""
    # Kept as text: SePay sends local time with no offset, and parsing it stamped
    # the wrong timezone in the legacy project.
    transactionDate: str = ""  # noqa: N815 — SePay's wire name
    accountNumber: str = ""  # noqa: N815
    subAccount: str = ""  # noqa: N815
    # SePay's own code extraction. Stored, but `content` is parsed ourselves: our
    # parser works whether or not the shop configured a prefix in SePay.
    code: str = ""
    content: str = ""
    transferType: str = ""  # noqa: N815
    description: str = ""
    transferAmount: int = Field(default=0, ge=0)  # noqa: N815
    accumulated: int = 0
    referenceCode: str = ""  # noqa: N815

    @field_validator(
        "gateway",
        "transactionDate",
        "accountNumber",
        "subAccount",
        "code",
        "transferType",
        "referenceCode",
        mode="before",
    )
    @classmethod
    def _short_text(cls, value: Any) -> str:
        return _truncate(value, MAX_LABEL_CHARS)

    @field_validator("content", "description", mode="before")
    @classmethod
    def _long_text(cls, value: Any) -> str:
        return _truncate(value, MAX_CONTENT_CHARS)

    @field_validator("id", "transferAmount", "accumulated", mode="before")
    @classmethod
    def _integer_like(cls, value: Any) -> Any:
        """Accepts 92704 or "92704"; a blank string means zero, not a crash."""
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "")
            if not cleaned:
                return 0
            return int(float(cleaned))
        if value is None:
            return 0
        return value


class ManualPaymentInput(BaseModel):
    """H9: an admin recording a transfer SePay never managed to deliver."""

    order_code: str
    transfer_amount: int = Field(ge=1)
    reference_code: str = ""
    note: str = ""
