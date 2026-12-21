from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_UPLOAD = 25 * 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SF_", env_file=".env", extra="ignore")

    database_url: SecretStr
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    qdrant_url: str = "http://127.0.0.1:6333"
    signing_key: SecretStr
    workspace_dir: Path = Path("var/workspaces")
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_model: str = "cross-encoder/ms-marco-TinyBERT-L2-v2"
    model_threads: int = 2
    model_api_key: SecretStr | None = None
    model_base_url: str = "https://api.openai.com/v1"
    model_name: str = "gpt-4.1-mini"
    mcp_servers: dict[str, dict] = {}
    skills_dir: Path = Path("../../skills")
    sandbox_python_image: str = "specforge-python-runner:local"
    sandbox_node_image: str = "specforge-node-runner:local"

    @field_validator("database_url")
    @classmethod
    def postgres_only(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("SF_DATABASE_URL must use postgresql+psycopg")
        return value

    @field_validator("signing_key")
    @classmethod
    def strong_key(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("SF_SIGNING_KEY must be at least 32 characters")
        return value


@lru_cache
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
