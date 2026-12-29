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
    retrieval_enabled: bool = False
    retrieval_max_top_k: int = Field(default=50, ge=1, le=100)
    retrieval_max_candidates: int = Field(default=200, ge=1, le=1000)
    retrieval_default_candidates: int = Field(default=30, ge=1, le=1000)
    retrieval_rrf_smoothing: int = Field(default=60, ge=1, le=10000)
    retrieval_token_secret: SecretStr | None = None
    retrieval_tenant_auth_mode: Literal["signed_token", "local_header"] = "signed_token"
    retrieval_token_issuer: str = "enterprise-rag"
    retrieval_token_audience: str = "enterprise-rag-retrieval"
    reranking_strategy: Literal["none", "cross_encoder"] = "none"
    reranking_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranking_model_revision: str = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    reranking_device: str = "cpu"
    reranking_batch_size: int = Field(default=16, ge=1, le=128)
    rag_enabled: bool = False
    rag_vector_candidates: int = Field(default=30, ge=1, le=1000)
    rag_keyword_candidates: int = Field(default=30, ge=1, le=1000)
    rag_fusion_candidates: int = Field(default=20, ge=1, le=1000)
    rag_default_top_k: int = Field(default=5, ge=1, le=100)
    rag_reranking_enabled: bool = True
    rag_reranking_fallback: bool = False
    rag_history_messages: int = Field(default=12, ge=1, le=100)
    rag_history_tokens: int = Field(default=2048, ge=256, le=100000)
    llm_provider: Literal["ollama"] = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen2.5:3b"
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_max_output_tokens: int = Field(default=512, ge=1, le=8192)
    llm_context_window: int = Field(default=8192, ge=1024, le=131072)
    llm_timeout_seconds: int = Field(default=120, ge=1, le=1800)
    chunk_size: int = Field(default=1200, ge=100, le=20_000)
    chunk_overlap: int = Field(default=200, ge=0, le=10_000)
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    @model_validator(mode="after")
    def validate_chunk_overlap(self) -> Settings:
        if self.rag_enabled and not self.retrieval_enabled:
            raise ValueError("RAG requires retrieval to be enabled")
        if self.rag_default_top_k > self.rag_fusion_candidates:
            raise ValueError("RAG top_k exceeds fusion candidates")
        if (
            max(self.rag_vector_candidates, self.rag_keyword_candidates, self.rag_fusion_candidates)
            > self.retrieval_max_candidates
        ):
            raise ValueError("RAG candidates exceed retrieval maximum")
        if self.llm_max_output_tokens + 256 >= self.llm_context_window:
            raise ValueError("LLM output reserve leaves no context budget")
        if self.retrieval_tenant_auth_mode == "local_header" and self.environment != "local":
            raise ValueError("Local tenant headers are only allowed in the local environment")
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        if self.retrieval_default_candidates > self.retrieval_max_candidates:
            raise ValueError("Default retrieval candidates exceed the maximum")
        if self.retrieval_max_top_k > self.retrieval_max_candidates:
            raise ValueError("Maximum top_k exceeds maximum candidates")
        if (
            self.retrieval_token_secret
            and len(self.retrieval_token_secret.get_secret_value().encode()) < 32
        ):
            raise ValueError("Retrieval token secret must contain at least 32 bytes")
        return self
