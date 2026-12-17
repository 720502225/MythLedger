"""Application settings for MythLedger.

Secrets policy: API keys are NEVER embedded, logged or persisted here. The
only supported sources are the runtime environment (``LLM_API_KEY``) and the
per-request ``X-LLM-API-Key`` header handled by the API layer.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

StorageBackend = Literal["sqlite", "mysql"]

# Dev-only defaults matching docker-compose.yml. These are local container
# credentials, never production secrets; override with DATABASE_URL.
_DEFAULT_MYSQL_DSN = (
    "mysql+aiomysql://mythledger:mythledger@127.0.0.1:3306/mythledger?charset=utf8mb4"
)


class Settings(BaseSettings):
    """Runtime configuration loaded from environment / ``.env``.

    Field names map case-insensitively to environment variables, e.g.
    ``STORAGE_BACKEND=mysql`` or ``LLM_MODEL=deepseek-chat``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    storage_backend: StorageBackend = "sqlite"
    database_url: str | None = None
    sqlite_path: str = "./data/mythledger.db"
    redis_url: str = ""

    llm_api_key: str | None = Field(default=None, repr=False)
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_referee_model: str | None = None
    mock_llm: bool = False

    version: str = "1.0.0"

    # ---- Derived configuration -------------------------------------------------

    @property
    def sqlite_absolute_path(self) -> Path:
        """Absolute SQLite file path, resolving relative paths from project root."""

        path = Path(self.sqlite_path).expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def effective_database_url(self) -> str:
        """Explicit ``DATABASE_URL`` wins; otherwise derive from the backend."""

        if self.database_url:
            return self.database_url
        if self.storage_backend == "mysql":
            return _DEFAULT_MYSQL_DSN
        if self.sqlite_path in (":memory:", "file::memory:"):
            return "sqlite+aiosqlite:///:memory:"
        if self.sqlite_path.startswith("sqlite"):
            return self.sqlite_path
        # sqlite+aiosqlite:///<absolute path> (four slashes total for /abs/path)
        return f"sqlite+aiosqlite:///{self.sqlite_absolute_path.as_posix()}"

    @property
    def is_mysql(self) -> bool:
        return self.effective_database_url.startswith("mysql")

    @property
    def is_sqlite(self) -> bool:
        return self.effective_database_url.startswith("sqlite")

    @property
    def redis_enabled(self) -> bool:
        """Redis is used only when a real URL is configured.

        Empty string and ``memory://`` both mean the clean in-memory fallback.
        """

        return bool(self.redis_url) and not self.redis_url.startswith("memory://")

    @property
    def redis_mode(self) -> str:
        return "redis" if self.redis_enabled else "memory"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide cached settings instance."""

    return Settings()


def clear_settings_cache() -> None:
    """Test helper: forget cached settings after changing the environment."""

    get_settings.cache_clear()


__all__ = ["PROJECT_ROOT", "Settings", "get_settings", "clear_settings_cache"]
