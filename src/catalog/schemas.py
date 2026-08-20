"""Request and response models for the catalogue admin API."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from src.catalog.models import SYNC_MODE_FULL, SYNC_MODE_INCREMENTAL
from src.core.pagination import Page


class VariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    haravan_variant_id: int
    sku: str
    title: str
    price: int
    inventory_quantity: int
    committed_quantity: int
    # Derived, not stored: what a customer can still buy (C1).
    available_quantity: int
    option1: str | None = None
    option2: str | None = None
    option3: str | None = None
    is_active: bool


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    haravan_id: int
    title: str
    vendor: str
    product_type: str
    tags: str
    handle: str
    image_url: str | None = None
    is_active: bool
    synced_at: datetime | None = None
    variant_count: int = 0
    # Present on the detail endpoint only; the list stays cheap.
    variants: list[VariantOut] | None = None
    has_embedding: bool = False


class ProductPage(Page[ProductOut]):
    pass


class SyncLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    mode: str
    status: str
    triggered_by: str
    started_at: datetime
    finished_at: datetime | None = None
    product_count: int
    variant_count: int
    deactivated_count: int
    error_count: int
    api_call_count: int
    error_message: str | None = None


class SyncLogPage(Page[SyncLogOut]):
    pass


class SyncRequest(BaseModel):
    mode: str = Field(
        SYNC_MODE_INCREMENTAL, pattern=f"^({SYNC_MODE_FULL}|{SYNC_MODE_INCREMENTAL})$"
    )


class ReEmbedRequest(BaseModel):
    # Empty means the whole active catalogue.
    product_ids: list[int] = Field(default_factory=list, max_length=5000)
    # Ignores `text_hash`. Costs real money, so it is never the default.
    force: bool = False


class TaskAccepted(BaseModel):
    task_id: str
    message: str
