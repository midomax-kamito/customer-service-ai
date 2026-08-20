"""Process settings: infrastructure and secrets only.

Business values (prompts, thresholds, model ids, token prices, budgets) belong to
the DB config engine (`agent_config_version.payload`) and must never appear here.
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://csai:csai@localhost:5432/csai"
    redis_url: str = "redis://localhost:6379/0"

    app_secret_key: str = "change-me-in-real-deployments"
    # MultiFernet key ring, newest first. Comma separated.
    app_encryption_keys: str = ""

    session_ttl_hours: int = 12
    config_cache_ttl_seconds: int = 300

    admin_email: str = "admin@example.com"
    admin_password: str = "change-me"

    meta_app_secret: str = ""
    meta_verify_token: str = ""

    # Haravan. The base URL is infrastructure (it differs per environment), the
    # token is a secret; neither is a business value, so both stay here rather
    # than in the config engine.
    haravan_api_base: str = "https://apis.haravan.com/com"
    haravan_access_token: str = ""
    # Shared secret used to verify the HMAC on inbound Haravan webhooks.
    haravan_webhook_secret: str = ""

    # Embedding provider key. The model id, dimension and price live in the
    # config engine; only the credential belongs in the environment.
    embedding_api_key: str = ""

    db_echo: bool = Field(default=False, description="Echo SQL — debugging only")

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    @property
    def encryption_key_list(self) -> list[str]:
        return [k.strip() for k in self.app_encryption_keys.split(",") if k.strip()]

    @property
    def sync_database_url(self) -> str:
        """psycopg-free sync URL, used by tooling that cannot await."""
        return self.database_url.replace("+asyncpg", "")


@lru_cache
def get_settings() -> Settings:
    return Settings()
