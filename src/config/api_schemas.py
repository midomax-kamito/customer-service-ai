"""DTOs for the config admin API.

Kept apart from `schemas.py` so that file stays purely the business-value tree
that the runtime reads.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConfigVersionSummary(BaseModel):
    """List row — deliberately without `payload`, which is large."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    version_no: int
    status: str
    name: str | None = None
    note: str | None = None
    parent_version_id: int | None = None
    created_by: int | None = None
    published_at: datetime | None = None
    published_by: int | None = None
    created_at: datetime
    updated_at: datetime


class ConfigVersionDetail(ConfigVersionSummary):
    payload: dict[str, Any]


class ConfigVersionPage(BaseModel):
    items: list[ConfigVersionSummary]
    total: int
    page: int
    size: int


class CreateDraftRequest(BaseModel):
    name: str | None = Field(None, max_length=200)
    note: str | None = None
    # Omit to clone the currently published version.
    from_version_id: int | None = None


class UpdateDraftRequest(BaseModel):
    payload: dict[str, Any]
    name: str | None = Field(None, max_length=200)
    note: str | None = None


class DiffEntry(BaseModel):
    path: str
    old: Any = None
    new: Any = None


class DiffResponse(BaseModel):
    from_version_id: int
    to_version_id: int
    changes: list[DiffEntry]
    # Which changed paths would require an admin to publish (C4).
    protected_paths: list[str]
