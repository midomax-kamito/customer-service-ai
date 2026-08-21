"""The base model every config section inherits.

Its own module so that section files can be split without importing each other:
`sections.py` and `channel_sections.py` both point here, and neither points at
the other.
"""

from pydantic import BaseModel, ConfigDict


class SectionModel(BaseModel):
    # Reject unknown keys so a typo in a draft fails at publish, not at runtime.
    model_config = ConfigDict(extra="forbid")
