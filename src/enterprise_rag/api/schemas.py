"""Pydantic request and response contracts for document management."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TenantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*$")


class TenantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    created_at: datetime


class DocumentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    source_uri: str = Field(min_length=1, max_length=2048)


class DocumentPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    source_uri: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def has_metadata_change(self) -> DocumentPatchRequest:
        if self.title is None and self.source_uri is None:
            raise ValueError("At least one of title or source_uri must be provided")
        return self


class DocumentVersionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_number: int = Field(ge=1)
    source_checksum: str = Field(min_length=1, max_length=256)


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    external_id: str
    title: str
    source_uri: str
    status: str
    revision: int
    created_at: datetime
    updated_at: datetime


class DocumentVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    version_number: int
    source_checksum: str
    content_type: str | None = None
    file_name: str | None = None
    size_bytes: int | None = None
    created_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    offset: int
    limit: int
