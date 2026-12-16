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

    app_name: str = "SARA"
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

    # --- Google OpenID Connect -------------------------------------------------
    # Create an OAuth 2.0 Web client in Google Cloud Console and add the
    # callback URL: <PUBLIC_BASE_URL>/auth/google/callback
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    google_redirect_uri: Optional[str] = None
    # Public URL of the backend (used to build the callback URL when unset).
    public_base_url: str = "http://127.0.0.1:8000"
    # Where the browser lands after the Google callback completes.
    frontend_url: str = "http://127.0.0.1:5173"
    oauth_state_ttl_seconds: int = 600
    # Temporary switch for the local development/testing phase: keep the Google
    # OAuth code, but hide the Google sign-in button. Set GOOGLE_SIGNIN_ENABLED=true
    # to show it again. Google credentials are not required while this is false.
    google_signin_enabled: bool = False

    # Local or private-network provider endpoints (Ollama) are refused in
    # production unless this is set to true by the operator.
    allow_local_providers: Optional[bool] = None

    upload_dir: str = "./uploads"
    max_upload_size_mb: int = 25
    signed_url_ttl_seconds: int = 86_400

    # --- Document understanding (local, no provider cost) -----------------------
    document_embedding_model: str = "BAAI/bge-small-en-v1.5"
    document_chunk_chars: int = 1200
    document_chunk_overlap: int = 150
    document_max_context_chars: int = 12_000
    document_ocr_max_pages: int = 30

    provider_credential_encryption_key: Optional[str] = None

    rate_limit_enabled: Optional[bool] = None
    rate_limit_login_per_minute: int = 10
    rate_limit_signup_per_minute: int = 5
    rate_limit_refresh_per_minute: int = 30
    rate_limit_chat_per_minute: int = 60

    log_level: str = "INFO"

    # --- Real-time voice (speech-to-speech) -------------------------------------
    # The browser streams audio to this server, which relays it to Gemini Live.
    # The key never reaches the browser. A Google connection in the database is
    # used when GEMINI_API_KEY is empty.
    live_voice_enabled: bool = True
    gemini_api_key: Optional[str] = None
    google_api_key: Optional[str] = None
    live_voice_model: str = "gemini-3.8-live"
    # Tried in order when the first model is not available to the key.
    live_voice_fallback_models: str = "gemini-3.8-live-extended-thinking"
    live_voice_name: str = "Aoede"
    live_voice_language: str = "en-US"
    live_voice_max_minutes: int = 15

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

    @property
    def google_oidc_enabled(self) -> bool:
        return bool((self.google_client_id or "").strip() and (self.google_client_secret or "").strip())

    @property
    def google_signin_available(self) -> bool:
        return bool(self.google_signin_enabled) and self.google_oidc_enabled

    @property
    def resolved_google_redirect_uri(self) -> str:
        if (self.google_redirect_uri or "").strip():
            return self.google_redirect_uri.strip()
        return self.public_base_url.rstrip("/") + "/auth/google/callback"

    @property
    def local_providers_allowed(self) -> bool:
        if self.allow_local_providers is None:
            return not self.is_production
        return bool(self.allow_local_providers)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
