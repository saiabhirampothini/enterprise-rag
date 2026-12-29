"""Conversation records and resolved source references."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class Citation:
    reference: int
    document_id: str
    document_version_id: str
    chunk_id: str
    page_number: int | None = None
    filename: str | None = None
    source_uri: str | None = None
    processing_revision: str | None = None


@dataclass(frozen=True)
class Conversation:
    id: UUID
    tenant_id: UUID
    title: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, tenant_id: UUID, title: str) -> Conversation:
        if not title.strip() or len(title) > 200:
            raise ValueError("Conversation title must contain 1 to 200 characters")
        now = datetime.now(UTC)
        return cls(uuid4(), tenant_id, title.strip(), now, now)


@dataclass(frozen=True)
class Message:
    id: UUID
    conversation_id: UUID
    role: MessageRole
    content: str
    citations: tuple[Citation, ...]
    created_at: datetime

    @classmethod
    def create(
        cls,
        conversation_id: UUID,
        role: MessageRole,
        content: str,
        citations: tuple[Citation, ...] = (),
    ) -> Message:
        if not content.strip():
            raise ValueError("Message content must not be empty")
        return cls(uuid4(), conversation_id, role, content, citations, datetime.now(UTC))
