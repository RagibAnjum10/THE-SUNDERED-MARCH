"""Central configuration. Everything overridable via environment / .env."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM
    llm_provider: str = "mock"  # anthropic | openai | mock
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    narrator_model: str = "claude-sonnet-4-5"
    router_model: str = "claude-haiku-4-5-20251001"

    # Embeddings
    embedding_provider: str = "local"  # local | openai
    embedding_dim: int = 512

    # Cost control (Phase 7)
    session_budget_usd: float = 2.00
    # USD per 1M tokens (input, output) — editable without code changes
    price_table: dict[str, tuple[float, float]] = {
        "claude-sonnet-4-5": (3.0, 15.0),
        "claude-haiku-4-5-20251001": (1.0, 5.0),
        "mock": (0.0, 0.0),
    }

    # Storage
    database_url: str = "sqlite+aiosqlite:///./dungeon.db"
    redis_url: str = ""

    # Context management
    max_history_messages: int = 30
    summary_trigger_messages: int = 40

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
