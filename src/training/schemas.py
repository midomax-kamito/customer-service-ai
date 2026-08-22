"""Request and response shapes for the training API.

`AssertionSpec` is the one that earns its keep: a scenario is only worth running
if its checks are well formed, and finding out at run time — after paying for the
conversation — is the expensive way to learn that `tool_called` was saved without
a tool name. So the parameter rules per type are enforced here, on the way in,
and a bad spec is a 422 before anything is stored.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.training.assertions import assertion_types

# Which parameter each assertion type needs. Derived rules, one place: the UI
# reads this through `/assertion-types` instead of carrying its own copy.
NAME_PARAM = frozenset({"tool_called", "tool_not_called"})
TEXT_PARAM = frozenset({"reply_contains", "reply_not_contains"})
INT_PARAM = frozenset({"order_total_equals", "order_count_equals", "max_sentences"})
BOOL_PARAM = frozenset({"order_created", "handoff_triggered"})


class AssertionSpec(BaseModel):
    """One check, stored verbatim in `scenario.assertions_json`."""

    model_config = ConfigDict(extra="forbid")

    type: str
    name: str | None = None
    text: str | None = None
    value: int | bool | None = None

    @model_validator(mode="after")
    def _params_match_type(self) -> "AssertionSpec":
        known = assertion_types()
        if self.type not in known:
            raise ValueError(f"Loại assertion không hợp lệ: {self.type}. Có: {', '.join(known)}")
        if self.type in NAME_PARAM and not (self.name or "").strip():
            raise ValueError(f"Assertion '{self.type}' cần tham số 'name' (tên công cụ)")
        if self.type in TEXT_PARAM and not (self.text or "").strip():
            raise ValueError(f"Assertion '{self.type}' cần tham số 'text'")
        # `bool` is an `int` in Python, and `max_sentences: true` is a typo that
        # would otherwise be read as a limit of 1.
        if self.type in INT_PARAM and (isinstance(self.value, bool) or self.value is None):
            raise ValueError(f"Assertion '{self.type}' cần tham số 'value' là số nguyên")
        if self.type in BOOL_PARAM and self.value is None:
            self.value = True
        return self

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class AssertionTypeInfo(BaseModel):
    type: str
    param: Literal["name", "text", "int", "bool", "none"]


class ScenarioUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    persona_prompt: str = Field(min_length=1)
    goal: str = ""
    # Bounded again against `training.scenario_turn_limit` in the service, which
    # is where the published config is available.
    max_turns: int | None = Field(None, ge=1, le=100)
    assertions: list[AssertionSpec] = Field(default_factory=list)
    is_active: bool = True


class ScenarioOut(BaseModel):
    id: int
    name: str
    description: str
    persona_prompt: str
    goal: str
    max_turns: int
    assertions: list[AssertionSpec]
    is_active: bool
    updated_at: datetime


class ScenarioPage(BaseModel):
    items: list[ScenarioOut]
    total: int
    page: int
    size: int


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Empty means "every active scenario" — the normal pre-publish sweep.
    scenario_ids: list[int] = Field(default_factory=list)
    # Which config the bot answers with. None = whatever is published.
    config_version_id: int | None = None


class RunAccepted(BaseModel):
    batch_id: uuid.UUID
    scenario_count: int
    # What this is expected to cost before anyone commits to it, from the
    # published ceilings — an estimate, and labelled as one on the screen.
    budget_tokens: int
    budget_vnd: float


class ScenarioRunOut(BaseModel):
    id: int
    scenario_id: int
    scenario_name: str
    config_version_id: int | None
    batch_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    turns: int
    tokens_in: int
    tokens_out: int
    cost_vnd: float
    pass_count: int
    fail_count: int
    error_message: str | None


class ScenarioRunDetail(ScenarioRunOut):
    transcript: list[dict[str, Any]]
    assertion_results: list[dict[str, Any]]


class ScenarioRunPage(BaseModel):
    items: list[ScenarioRunOut]
    total: int
    page: int
    size: int


class CorrectionRequest(BaseModel):
    """A thumbs-down plus what the bot should have said."""

    model_config = ConfigDict(extra="forbid")

    corrected_content: str = Field(min_length=1)
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    # Off by default, matching the column default: writing a correction and
    # arming it are two decisions, and only one of them is reversible cheaply.
    activate: bool = False


class FewShotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_text: str | None = Field(None, min_length=1)
    reply_text: str | None = Field(None, min_length=1)
    tags: list[str] | None = None
    is_active: bool | None = None


class FewShotOut(BaseModel):
    id: int
    source_message_id: int | None
    user_text: str
    reply_text: str
    tags: list[str]
    is_active: bool
    model: str
    created_at: datetime
    updated_at: datetime


class FewShotPage(BaseModel):
    items: list[FewShotOut]
    total: int
    page: int
    size: int


class PromoteToKbRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)


class ScenarioComparison(BaseModel):
    """One scenario, as it behaves on the draft versus on what is published."""

    scenario_id: int
    scenario_name: str
    draft_status: str | None
    published_status: str | None
    # True only for the direction that matters: it used to pass, now it fails.
    regressed: bool
    improved: bool


class PublishCheck(BaseModel):
    draft_version_id: int
    published_version_id: int | None
    draft_pass: int
    draft_fail: int
    published_pass: int
    published_fail: int
    regressions: list[ScenarioComparison]
    items: list[ScenarioComparison]
    # No run for the draft at all is its own kind of warning, and a different
    # one from "the draft got worse".
    draft_has_runs: bool
