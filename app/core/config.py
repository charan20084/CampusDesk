from functools import lru_cache
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_name: str = "CampusDesk"
    app_env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/campusdesk"

    jwt_secret_key: str = "dev-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7

    n8n_webhook_base_url: str = "http://localhost:5678/webhook"
    n8n_service_token: str = "dev-n8n-service-token"
    n8n_webhook_secret: str = "dev-n8n-webhook-secret"
    n8n_timeout_seconds: float = 10.0
    n8n_signature_ttl_seconds: int = 300

    outbox_dispatcher_enabled: bool = True
    outbox_poll_interval_seconds: float = 2.0
    outbox_batch_size: int = 10
    outbox_max_attempts: int = 5
    outbox_base_backoff_seconds: float = 5.0
    outbox_max_backoff_seconds: float = 300.0
    outbox_lock_timeout_seconds: int = 60

    ai_message_ack_lease_seconds: int = 30
    ai_message_lease_seconds: int = 180
    ai_message_max_lease_renewals: int = 3
    ai_message_max_recovery_attempts: int = 3

    gemini_api_key: str | None = None
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = 768
    gemini_max_input_tokens: int = 2048
    gemini_token_safety_margin: int = 32
    gemini_timeout_seconds: float = 15.0

    gemini_agent1_model: str = "gemini-3.5-flash-lite"
    gemini_agent1_timeout_seconds: float = 30.0
    gemini_agent1_max_retries: int = 2
    gemini_agent1_temperature: float = 0.0

    gemini_agent2_model: str = "gemini-3.5-flash-lite"
    gemini_agent2_timeout_seconds: float = 30.0
    gemini_agent2_max_retries: int = 2
    gemini_agent2_temperature: float = 0.0

    @field_validator("ai_message_ack_lease_seconds")
    @classmethod
    def validate_ai_message_ack_lease_seconds(cls, v: int) -> int:
        if v < 5 or v > 300:
            raise ValueError("ai_message_ack_lease_seconds must be between 5 and 300")
        return v

    @field_validator("ai_message_lease_seconds")
    @classmethod
    def validate_ai_message_lease_seconds(cls, v: int) -> int:
        if v < 15 or v > 600:
            raise ValueError("ai_message_lease_seconds must be between 15 and 600")
        return v

    @field_validator("ai_message_max_lease_renewals", "ai_message_max_recovery_attempts")
    @classmethod
    def validate_non_negative_ai_message_bounds(cls, v: int) -> int:
        if v < 0 or v > 20:
            raise ValueError("Lease renewal and recovery attempt limits must be between 0 and 20")
        return v

    @field_validator("gemini_agent1_timeout_seconds", "gemini_agent2_timeout_seconds")
    @classmethod
    def validate_gemini_agent_timeout(cls, v: float) -> float:
        if v < 1.0 or v > 120.0:
            raise ValueError("gemini_agent timeout_seconds must be between 1.0 and 120.0")
        return v

    @field_validator("gemini_agent1_max_retries", "gemini_agent2_max_retries")
    @classmethod
    def validate_gemini_agent_retries(cls, v: int) -> int:
        if v < 0 or v > 5:
            raise ValueError("gemini_agent max_retries must be between 0 and 5")
        return v

    @field_validator("gemini_max_input_tokens")
    @classmethod
    def validate_gemini_max_input_tokens(cls, v: int) -> int:
        if v < 1 or v > 2048:
            raise ValueError("gemini_max_input_tokens must be between 1 and 2048")
        return v

    @model_validator(mode="after")
    def validate_gemini_token_margin(self) -> "Settings":
        if self.gemini_token_safety_margin < 0 or self.gemini_token_safety_margin >= self.gemini_max_input_tokens:
            raise ValueError("gemini_token_safety_margin must be >= 0 and < gemini_max_input_tokens")
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    def validate_production_secrets(self) -> None:
        """Fail fast at startup if insecure default secrets or dev settings are used in production."""
        if self.app_env.lower().strip() != "production":
            return

        if self.debug:
            raise RuntimeError("DEBUG must be False in production")

        db_lower = self.database_url.lower()
        if (
            db_lower.startswith("sqlite")
            or "postgres:postgres@" in db_lower
            or "your_postgres_password_here" in db_lower
            or "@localhost" in db_lower
            or "@127.0.0.1" in db_lower
        ):
            raise RuntimeError("Insecure or development-only DATABASE_URL configured for production")

        insecure_jwt = {
            "dev-insecure-secret-change-me",
            "change-this-to-a-long-random-secret-in-production",
            "campusdesk-dev-jwt-secret-change-in-production",
        }
        insecure_n8n_tokens = {
            "dev-n8n-service-token",
            "change-this-n8n-service-token",
            "campusdesk-dev-n8n-service-token",
        }
        insecure_n8n_secrets = {
            "dev-n8n-webhook-secret",
            "change-this-n8n-webhook-secret",
            "campusdesk-dev-n8n-webhook-secret",
        }

        if self.jwt_secret_key in insecure_jwt or len(self.jwt_secret_key.strip()) < 32:
            raise RuntimeError("Insecure or short JWT_SECRET_KEY configured for production")
        if self.n8n_service_token in insecure_n8n_tokens or len(self.n8n_service_token.strip()) < 16:
            raise RuntimeError("Insecure N8N_SERVICE_TOKEN configured for production")
        if self.n8n_webhook_secret in insecure_n8n_secrets or len(self.n8n_webhook_secret.strip()) < 16:
            raise RuntimeError("Insecure N8N_WEBHOOK_SECRET configured for production")


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
