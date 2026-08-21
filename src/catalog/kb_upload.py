"""Turning an uploaded file into knowledge base text — and refusing the rest.

The gate here is on CONTENT, not on the name. A browser derives `content_type`
from the extension and an operator can rename anything, so the extension check is
only a cheap pre-filter that keeps a 200 MB video from being read into memory;
the UTF-8 decode is what actually proves a file is text.

Nothing is written to disk. The text goes straight into the row, so there is no
upload directory to secure, to back up, or to leak.
"""

import logging

from fastapi import UploadFile

from src.config.schemas import AgentConfig
from src.core.errors import AppError

logger = logging.getLogger(__name__)

# Extensions an operator actually has for policies, FAQs and size charts.
ALLOWED_CONTENT_TYPES = frozenset(
    {"text/plain", "text/markdown", "text/csv", "text/x-markdown", "application/octet-stream"}
)
ALLOWED_SUFFIXES = (".txt", ".md", ".markdown", ".csv")

DEFAULT_FILENAME = "tai-lieu.txt"


def check_length(text: str, max_chars: int) -> str:
    """`limits.kb_max_document_chars` — the operator's ceiling, not a literal."""
    if len(text) > max_chars:
        raise AppError(
            "kb_document_too_long",
            f"Tài liệu vượt quá {max_chars} ký tự — tách nhỏ giúp em nha",
            422,
        )
    return text


def _reject_by_name(file: UploadFile, name: str) -> None:
    if file.content_type not in ALLOWED_CONTENT_TYPES or not name.lower().endswith(
        ALLOWED_SUFFIXES
    ):
        raise AppError("kb_upload_rejected", "Chỉ nhận file văn bản (.txt, .md, .csv)", 422)


def _sanitise(text: str) -> str:
    """Drop control characters other than newline and tab.

    They break the chunker's assumptions and are never meaningful in a document
    a human wrote; a stray NUL in the middle of a policy is a corrupted file, not
    content worth embedding.
    """
    return "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())


async def read_text_upload(file: UploadFile, config: AgentConfig) -> tuple[str, str]:
    """Return `(file_name, text)` or raise the 422 that explains why not."""
    name = file.filename or DEFAULT_FILENAME
    _reject_by_name(file, name)

    # One byte over the limit is enough to know it is over; reading the whole
    # thing to measure it would be the denial of service the limit prevents.
    limit = config.limits.kb_max_upload_bytes
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise AppError("kb_upload_too_large", f"File vượt quá {limit} byte", 422)

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AppError("kb_upload_not_text", "File không phải văn bản UTF-8", 422) from exc

    logger.info("kb_upload_accepted", extra={"file_name": name[:300], "bytes": len(raw)})
    return name[:300], check_length(_sanitise(text), config.limits.kb_max_document_chars)
