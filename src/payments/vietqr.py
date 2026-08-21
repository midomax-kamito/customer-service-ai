"""Build the VietQR image URL for an order.

No API call and no secret: `qr.sepay.vn/img` renders the QR straight from its
query string, so building the URL *is* generating the QR. The account number it
embeds is public by design — it is what the customer's banking app needs.

**The amount is read off the Order row and cannot be passed in.** That signature
is the defence: no prompt, no tool argument and no webhook payload has a route to
the number a customer is asked to transfer.

Template values verified 2026-08-21 (see
`plans/reports/verify-260821-0822-haravan-orders-sepay.md`): SePay honours only
`compact` and `qronly`; anything else silently renders the default image, which
is why `payment.qr_template` is a constrained field.
"""

from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

from src.config.schemas import AgentConfig
from src.orders.models import ORDER_PAID, Order
from src.orders.order_code import build_transfer_content

QR_ENDPOINT = "https://qr.sepay.vn/img"


def qr_image_hosts(config: AgentConfig) -> list[str]:
    """Hosts a client may render a QR image from.

    Derived from the endpoint this module actually builds URLs with, so the
    allow-list cannot drift from reality. The public widget receives this on its
    session response instead of carrying a compiled-in list: a payment provider
    change then needs no redeploy of a script that lives on shop pages.

    `config` is taken (and currently unused) because `payment.provider` will
    select the endpoint once a second provider exists; the signature is the seam.
    """
    return [urlparse(QR_ENDPOINT).hostname or ""]


class PaymentNotConfiguredError(RuntimeError):
    """Raised with a message naming the missing setting, not `None` in a URL."""


@dataclass(frozen=True, slots=True)
class PaymentQr:
    qr_image_url: str
    amount: int
    transfer_content: str
    bank_code: str
    account_number: str
    already_paid: bool


def build_payment_qr(order: Order, config: AgentConfig) -> PaymentQr:
    """QR for one order. Raises when payment is not configured or the total is 0."""
    payment = config.payment
    if not payment.account_number or not payment.bank_code:
        raise PaymentNotConfiguredError(
            "Thanh toán chưa được cấu hình: thiếu payment.account_number hoặc payment.bank_code"
        )

    amount = order.total_amount
    if not isinstance(amount, int) or amount <= 0:
        raise PaymentNotConfiguredError(f"Số tiền không hợp lệ cho QR: {amount}")

    transfer_content = build_transfer_content(order.order_code, config)
    query = urlencode(
        {
            "acc": payment.account_number,
            "bank": payment.bank_code,
            "amount": str(amount),
            "des": transfer_content,
            "template": payment.qr_template,
        }
    )
    return PaymentQr(
        qr_image_url=f"{QR_ENDPOINT}?{query}",
        amount=amount,
        transfer_content=transfer_content,
        bank_code=payment.bank_code,
        account_number=payment.account_number,
        already_paid=order.status == ORDER_PAID,
    )
