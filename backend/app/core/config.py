"""Application configuration, loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration object. Values are read from the environment
    (and from a .env file in local development); field names below map to
    environment variables of the same name, case-insensitively —
    log_level reads LOG_LEVEL, database_url reads DATABASE_URL, and so on.
    """

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        extra="ignore",
    )

    env: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql://postgres:postgres@localhost:5432/git_search"
    redis_url: str = "redis://localhost:6379/0"
    github_token: str | None = None
    voyage_api_key: str | None = None
    embedding_model: str = "voyage-code-3"
    admin_api_key: str | None = Field(default=None, min_length=32)

    api_v1_prefix: str = "/api/v1"

    @field_validator("admin_api_key", mode="before")
    @classmethod
    def empty_admin_key_is_unset(cls, value: str | None) -> str | None:
        return value or None


@lru_cache
def get_settings() -> Settings:
    """Settings are read once and cached — the environment doesn't change
    while the process is running, so there's no reason to re-parse it."""
    return Settings()
