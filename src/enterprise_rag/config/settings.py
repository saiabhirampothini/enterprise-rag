"""Typed environment configuration."""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment and an optional dotenv file."""

    model_config = SettingsConfigDict(
        env_prefix="ENTERPRISE_RAG_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Enterprise RAG Platform"
    environment: Literal["local", "test", "aws"] = "local"
    log_level: str = "INFO"
    aws_region: str | None = None
    aws_profile: str | None = None
    aws_endpoint_url: str | None = None
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
