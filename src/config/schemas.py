"""The `AgentConfig` root model.

One object holds every business value the runtime is allowed to read. Section
models live in `sections.py`; this module owns the root and the rules that span
more than one section.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.config.channel_sections import ChannelsConfig, HandoffConfig
from src.config.sections import (
    AlertsConfig,
    BudgetConfig,
    EmbeddingConfig,
    GeneralConfig,
    LimitsConfig,
    LlmConfig,
    OrdersConfig,
    PaymentConfig,
    PersonaConfig,
    PricingConfig,
    PrivacyConfig,
    RagConfig,
    RuntimeConfig,
    SyncConfig,
    TokenSavingConfig,
    TrainingConfig,
)


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    general: GeneralConfig = Field(default_factory=GeneralConfig)
    persona: PersonaConfig = Field(default_factory=PersonaConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    pricing: PricingConfig = Field(default_factory=PricingConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    rag: RagConfig = Field(default_factory=RagConfig)
    token_saving: TokenSavingConfig = Field(default_factory=TokenSavingConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    orders: OrdersConfig = Field(default_factory=OrdersConfig)
    payment: PaymentConfig = Field(default_factory=PaymentConfig)
    handoff: HandoffConfig = Field(default_factory=HandoffConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    training: TrainingConfig = Field(default_factory=TrainingConfig)
    sync: SyncConfig = Field(default_factory=SyncConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)

    @model_validator(mode="after")
    def _priced_models_exist(self) -> "AgentConfig":
        """H12: fail fast when a model in use has no price sheet.

        Silently costing a fallback model at the primary model's rate is how the
        old dashboards lied about spend.
        """
        missing = [
            model_id
            # `training.scenario_model` is in here for the same reason: a
            # scenario run is real spend, and costing it at zero would make the
            # runner look free on the very screen that exists to price it.
            for model_id in (self.llm.model, self.llm.summary_model, self.training.scenario_model)
            if model_id and model_id not in self.pricing.models
        ]
        if missing:
            raise ValueError(
                "pricing.models thiếu đơn giá cho model đang dùng: "
                + ", ".join(sorted(set(missing)))
            )
        return self
