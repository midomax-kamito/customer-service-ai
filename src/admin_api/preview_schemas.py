"""Response model for the preview screen."""

import uuid

from pydantic import BaseModel, ConfigDict


class PreviewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    channel_id: int
    # Echoed back so the preview screen can prove which draft it is talking to.
    config_version_id: int | None
