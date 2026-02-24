"""Application configuration via environment variables.

Uses pydantic-settings for type-safe, validated configuration.
All secrets come from env vars (injected by K8s secretKeyRef).
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """AI Gateway configuration.

    Environment variables are mapped to fields by name (case-insensitive).
    Defaults are set for local development; production overrides via env.
    """

    model_config = SettingsConfigDict(
        env_prefix="",
        case_sensitive=False,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application ---
    environment: str = "development"
    debug: bool = False
    service_name: str = "ai-gateway"
    log_level: str = "INFO"

    # --- Server ---
    host: str = "0.0.0.0"
    port: int = 8000

    # --- Redis (Memorystore) ---
    redis_url: str = "redis://localhost:6379/0"

    # --- MySQL (Cloud SQL) ---
    database_url: str = "mysql+aiomysql://root:root@localhost:3306/ace"

    # --- LLM Providers ---
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    openai_api_key: str = ""
    google_ai_api_key: str = ""

    # --- Auth (JWT) ---
    jwt_public_key_path: str = ""
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "ace-user-service"
    jwt_audience: str = "ace-ai-gateway"

    # --- Rate Limiting ---
    rate_limit_window_seconds: int = 60
    rate_limit_max_requests: int = 20

    # --- Cache ---
    cache_l1_ttl_seconds: int = 3600
    cache_l2_ttl_seconds: int = 86400

    @property
    def is_dev(self) -> bool:
        return self.environment in ("development", "local", "test")


# Singleton instance -- imported throughout the app
settings = Settings()

__all__ = ["Settings", "settings"]
