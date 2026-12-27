from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
SQLITE = f"sqlite+aiosqlite:///{ROOT / 'twiggy.db'}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # SQLite keeps setup to zero steps. Postgres keeps the data when a host restarts the app.
    database_url: str = SQLITE
    data_dir: Path = ROOT / "data"
    cookie_secure: bool = False
    token_ttl_days: int = 30

    # Travel time = straight-line km x road factor / speed.
    road_factor: float = 1.3
    rider_kmph: float = 25.0

    confirmation_ttl_seconds: int = 600
    high_value_threshold: int = 2000
    max_quantity: int = 50

    # Order simulator, in real seconds. Cancelling is allowed until PREPARING.
    sim_enabled: bool = True
    sim_accept_after: float = 15
    sim_prepare_after: float = 90
    sim_seconds_per_minute: float = 2

    # Any OpenAI-compatible provider works. Groq is the default.
    groq_api_key: SecretStr | None = None
    llm_base_url: str = "https://api.groq.com/openai/v1"
    # In order of preference. Later ones step in when an earlier one is rate limited.
    llm_models: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b"
    # Optional second provider, used when every model above is out of quota.
    backup_llm_api_key: SecretStr | None = None
    backup_llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    backup_llm_models: str = "gemini-3.5-flash-lite"

    @field_validator("database_url")
    @classmethod
    def _none_means_sqlite(cls, value: str) -> str:
        """Hosting forms insist on a value, so "none" or a blank is a way to say "no Postgres"."""
        return value.strip() if "://" in value else SQLITE


@lru_cache
def get_settings() -> Settings:
    return Settings()
