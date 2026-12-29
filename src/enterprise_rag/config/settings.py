"""Typed environment configuration."""

from typing import Literal

from pydantic import Field, SecretStr, model_validator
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
    aws_region: str = "us-east-1"
    aws_profile: str | None = None
    aws_endpoint_url: str | None = None
    cloud_backend: Literal["localstack", "aws"] = "localstack"
    localstack_endpoint_url: str = "http://localhost:4566"
    documents_bucket: str = "enterprise-rag-documents"
    sqs_queue_url: str = "http://localhost:4566/queue/us-east-1/000000000000/document-ingestion"
    indexing_queue_url: str = "http://localhost:4566/queue/us-east-1/000000000000/document-indexing"
    max_upload_bytes: int = Field(default=26_214_400, ge=1, le=1_073_741_824)
    allowed_upload_content_types: str = (
        "application/pdf,text/plain,"
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    worker_concurrency: int = Field(default=4, ge=1, le=64)
    sqs_wait_time_seconds: int = Field(default=20, ge=1, le=20)
    sqs_visibility_timeout_seconds: int = Field(default=60, ge=10, le=43_200)
    processing_lease_seconds: int = Field(default=180, ge=30, le=86_400)
    processing_revision: str = Field(default="m5-v1", min_length=1, max_length=100)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_model_revision: str = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    embedding_device: str = "cpu"
    embedding_batch_size: int = Field(default=32, ge=1, le=512)
    indexing_concurrency: int = Field(default=2, ge=1, le=32)
    indexing_lease_seconds: int = Field(default=300, ge=30, le=86_400)
    opensearch_endpoint_url: str = "http://localhost:9200"
    opensearch_username: str | None = None
    opensearch_password: SecretStr | None = None
    opensearch_verify_certs: bool = True
    opensearch_index_name: str = Field(default="enterprise-rag-v1", min_length=1, max_length=200)
    opensearch_timeout_seconds: int = Field(default=10, ge=1, le=120)
    opensearch_max_retries: int = Field(default=3, ge=0, le=10)
    chunk_size: int = Field(default=1200, ge=100, le=20_000)
    chunk_overlap: int = Field(default=200, ge=0, le=10_000)
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    @model_validator(mode="after")
    def validate_chunk_overlap(self) -> Settings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self
