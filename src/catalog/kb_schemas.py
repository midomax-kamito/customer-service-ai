"""Request/response models for the knowledge base API."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from src.core.pagination import Page


class KbModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbDocumentSummary(KbModel):
    id: int
    title: str
    source_type: str
    file_name: str | None
    is_active: bool
    # Character count rather than the text itself: a list of fifty policy
    # documents must not ship a megabyte of prose to render a table.
    chars: int
    # 0 means "saved but never embedded" — the screen shows that as a warning,
    # because an unembedded document is invisible to the bot.
    chunk_count: int
    updated_at: datetime


class KbDocumentDetail(KbModel):
    id: int
    title: str
    source_type: str
    file_name: str | None
    raw_text: str
    is_active: bool
    chunk_count: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row, chunk_count: int) -> "KbDocumentDetail":
        return cls(
            id=row.id,
            title=row.title,
            source_type=row.source_type,
            file_name=row.file_name,
            raw_text=row.raw_text,
            is_active=row.is_active,
            chunk_count=chunk_count,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class KbDocumentUpsert(KbModel):
    title: str = Field(min_length=1, max_length=300)
    # The upper bound that actually applies is `limits.kb_max_document_chars`,
    # checked in the handler; this ceiling only stops an absurd body being parsed.
    raw_text: str = Field(default="", max_length=5_000_000)
    is_active: bool = True


class ReindexEstimateOut(KbModel):
    documents: int
    chunks: int
    tokens: int
    cost_vnd: Decimal
    # Named so the confirmation dialog can say WHICH model is about to be paid for.
    model: str


KbDocumentPage = Page[KbDocumentSummary]
