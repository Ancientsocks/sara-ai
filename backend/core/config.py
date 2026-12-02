"""Application configuration.

Values come from environment variables (and an optional ``.env`` file). The
defaults are safe for local development only; production requires an explicit
``SECRET_KEY`` and ``DATABASE_URL``.
"""

from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from core.db_url import normalise_database_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "SARA AI"
    environment: str = "development"
    debug: bool = False

    database_url: str = "sqlite+aiosqlite:///./sara_ai_dev.db"

    secret_key: str = "dev-insecure-secret-change-me"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    refresh_cookie_name: str = "sara_refresh_token"
    cookie_secure: Optional[bool] = None

    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8080,http://127.0.0.1:8080,"
        "http://localhost,http://127.0.0.1"
    )

    first_user_is_admin: bool = True
    max_cost_per_task_usd: Optional[float] = None

    upload_dir: str = "./uploads"
    max_upload_size_mb: int = 25
    signed_url_ttl_seconds: int = 86_400

    provider_credential_encryption_key: Optional[str] = None

    rate_limit_enabled: Optional[bool] = None
    rate_limit_login_per_minute: int = 10
    rate_limit_signup_per_minute: int = 5
    rate_limit_refresh_per_minute: int = 30
    rate_limit_chat_per_minute: int = 60

    log_level: str = "INFO"

    @field_validator("environment")
    @classmethod
    def _normalise_environment(cls, value: str) -> str:
        return value.strip().lower() or "development"

    @field_validator("database_url")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        # Accept provider-style URLs (Neon, Render) as-is.
        return normalise_database_url(value.strip())

    @property
    def is_production(self) -> bool:
        return self.environment in {"production", "prod"}

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def rate_limiting_active(self) -> bool:
        if self.rate_limit_enabled is None:
            return self.is_production
        return self.rate_limit_enabled

    @property
    def max_upload_bytes(self) -> int:
        return max(1, self.max_upload_size_mb) * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
