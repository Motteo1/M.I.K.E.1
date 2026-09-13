"""Application settings — reads from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for Mike services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── General ───────────────────────────────────────────────────────────────
    mike_env: str = "development"
    mike_log_level: str = "INFO"
    mike_secret_key: str = "CHANGE_ME"

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mike_db"
    postgres_user: str = "mike_app"
    postgres_password: str = ""

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def database_url_sync(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # ── JWT ───────────────────────────────────────────────────────────────────
    jwt_access_token_expire_seconds: int = 900
    jwt_refresh_token_expire_days: int = 7

    # ── TOTP ──────────────────────────────────────────────────────────────────
    totp_issuer_name: str = "MIKE"
    totp_valid_window: int = 1
    totp_scratch_codes: int = 10

    # ── Argon2id ──────────────────────────────────────────────────────────────
    argon2_memory_cost: int = 65536
    argon2_time_cost: int = 3
    argon2_parallelism: int = 4

    # ── Internal HMAC ─────────────────────────────────────────────────────────
    internal_service_hmac_key: str = ""

    # ── Builder / Docker Proxy ────────────────────────────────────────────────
    builder_api_shared_secret: str = ""
    docker_proxy_shared_secret: str = ""

    # ── Ollama ────────────────────────────────────────────────────────────────
    ollama_host: str = "localhost"
    ollama_port: int = 11434
    ollama_models: str = "llama3.1:8b,qwen2.5-coder:7b,nomic-embed-text"

    @property
    def ollama_base_url(self) -> str:
        return f"http://{self.ollama_host}:{self.ollama_port}"

    # ── ChromaDB ──────────────────────────────────────────────────────────────
    chroma_host: str = "localhost"
    chroma_port: int = 8000
    chroma_collection: str = "mike_knowledge"

    # ── Search ────────────────────────────────────────────────────────────────
    search_api_keys_tavily: str = ""
    search_api_keys_newsapi: str = ""
    weather_api_key: str = ""

    # ── Telegram ──────────────────────────────────────────────────────────────
    telegram_bot_token: str = ""

    # ── Email ─────────────────────────────────────────────────────────────────
    email_imap_host: str = ""
    email_imap_port: int = 993
    email_imap_username: str = ""
    email_imap_password: str = ""
    email_smtp_host: str = ""
    email_smtp_port: int = 587
    email_smtp_username: str = ""
    email_smtp_password: str = ""

    # ── Google Calendar ───────────────────────────────────────────────────────
    google_calendar_client_id: str = ""
    google_calendar_client_secret: str = ""
    google_calendar_redirect_uri: str = "http://localhost:8443/api/v1/calendar/accounts/google/callback"


@lru_cache
def get_settings() -> Settings:
    """Return cached singleton settings instance."""
    return Settings()
