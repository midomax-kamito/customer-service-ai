"""Training tables: the corrected answers, the scenarios, and what they cost.

Three rows and one rule between them: nothing in here may be trusted as
instructions. A `few_shot_example` is written by a shop operator and reaches the
prompt as an EXAMPLE block below the hard rules, never as a rule (see
`context_builder`). A `scenario` is a test fixture and never touches a customer.

`message.corrected_content` (migration 0006) is the source a `few_shot_example`
is made from; the column itself lives on `Message` in
`src.channels.conversation_models`.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

# Same reason as elsewhere: these foreign keys resolve by NAME against
# `Base.metadata`, so the owning modules must be imported for a caller that
# imports only this one.
from src.auth import models as auth_models  # noqa: F401
from src.catalog.embedding_models import EMBEDDING_DIM
from src.channels import conversation_models  # noqa: F401
from src.config import models as config_models  # noqa: F401
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin

RUN_RUNNING = "running"
RUN_PASSED = "passed"
RUN_FAILED = "failed"
RUN_ERROR = "error"
RUN_ABORTED_BUDGET = "aborted_budget"
RUN_STATUSES = (RUN_RUNNING, RUN_PASSED, RUN_FAILED, RUN_ERROR, RUN_ABORTED_BUDGET)
# The statuses that mean "this run produced a verdict we can compare against a
# previous one". An aborted or errored run is not evidence of a regression.
RUN_CONCLUSIVE = (RUN_PASSED, RUN_FAILED)


class FewShotExample(Base, TimestampMixin, WorkspaceMixin):
    """One customer sentence and the answer a human says the bot should give.

    `is_active` defaults to FALSE. A correction is one reviewer opinion until
    somebody decides the bot should repeat it — and an example that promises a
    discount would otherwise start shaping every future reply the moment it was
    typed.
    """

    __tablename__ = "few_shot_example"
    __table_args__ = (Index("ix_few_shot_example_ws_active", "workspace_id", "is_active"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message.id", ondelete="SET NULL")
    )
    user_text: Mapped[str] = mapped_column(Text, nullable=False)
    reply_text: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str] | None] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class Scenario(Base, TimestampMixin, WorkspaceMixin):
    """A scripted customer plus the checks their conversation has to survive."""

    __tablename__ = "scenario"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_scenario_ws_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # The system prompt handed to the model that plays the customer.
    persona_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    max_turns: Mapped[int] = mapped_column(Integer, nullable=False)
    # Validated by `schemas.AssertionSpec` on the way in; stored as JSON so
    # adding an assertion type is not a migration.
    assertions_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class ScenarioRun(Base, TimestampMixin, WorkspaceMixin):
    """What happened the last time a scenario was played, and what it cost.

    `cost_vnd` is Numeric, never float, and is the sum of the `llm_usage` rows
    this run produced — the same money in two places has to agree.
    """

    __tablename__ = "scenario_run"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','passed','failed','error','aborted_budget')",
            name="ck_scenario_run_status",
        ),
        Index(
            "ix_scenario_run_scenario_config", "scenario_id", "config_version_id", "started_at"
        ),
        Index("ix_scenario_run_ws_started", "workspace_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    scenario_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("scenario.id", ondelete="CASCADE"), nullable=False
    )
    config_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_config_version.id", ondelete="SET NULL")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cost_vnd: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal(0), server_default="0"
    )
    pass_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    transcript_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    assertion_results_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    error_message: Mapped[str | None] = mapped_column(Text)
