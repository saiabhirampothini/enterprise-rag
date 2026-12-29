"""Versioned SQS event schema consumed by the ingestion worker."""

import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from enterprise_rag.application.errors import InvalidIngestionMessage


class DocumentIngestionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: Literal["document.ingestion_requested"]
    schema_version: int
    tenant_id: UUID
    document_id: UUID
    document_version_id: UUID
    storage_key: str = Field(min_length=1, max_length=1024)
    correlation_id: str = Field(min_length=1, max_length=200)
    created_at: datetime

    @model_validator(mode="after")
    def validate_supported_schema(self) -> DocumentIngestionEvent:
        if self.schema_version != 1:
            raise ValueError("Unsupported ingestion event schema version")
        if not self.storage_key.strip() or not self.correlation_id.strip():
            raise ValueError("storage_key and correlation_id must not be empty")
        return self

    @classmethod
    def parse_body(cls, body: str) -> DocumentIngestionEvent:
        try:
            raw = json.loads(body)
            return cls.model_validate(raw)
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
            raise InvalidIngestionMessage("Message body is invalid or unsupported") from exc


class DocumentIndexingEvent(BaseModel):
    """Versioned request to index an immutable M5 chunk artifact."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: Literal["document.indexing_requested"]
    schema_version: int
    tenant_id: UUID
    document_id: UUID
    document_version_id: UUID
    chunk_artifact_key: str = Field(min_length=1, max_length=1024)
    processing_revision: str = Field(min_length=1, max_length=100)
    correlation_id: str = Field(min_length=1, max_length=200)
    created_at: datetime

    @model_validator(mode="after")
    def validate_supported_schema(self) -> DocumentIndexingEvent:
        if self.schema_version != 1:
            raise ValueError("Unsupported indexing event schema version")
        return self

    @classmethod
    def parse_body(cls, body: str) -> DocumentIndexingEvent:
        try:
            return cls.model_validate_json(body)
        except (ValidationError, ValueError, TypeError) as exc:
            raise InvalidIngestionMessage("Message body is invalid or unsupported") from exc
