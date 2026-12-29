"""Durable state for indexing a processed document version with a model revision."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from enterprise_rag.domain.errors import DomainValidationError


class IndexingStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    SUPERSEDED = "superseded"


@dataclass
class DocumentIndexing:
    id: UUID
    document_version_id: UUID
    processing_revision: str
    model_identifier: str
    model_revision: str
    index_name: str
    status: IndexingStatus = IndexingStatus.PENDING
    attempt_count: int = 0
    indexed_chunk_count: int = 0
    failed_chunk_count: int = 0
    failure_code: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revision: int = 1

    def __post_init__(self) -> None:
        for value in (
            self.processing_revision,
            self.model_identifier,
            self.model_revision,
            self.index_name,
        ):
            if not value.strip():
                raise DomainValidationError("Indexing metadata must not be empty")
        self.status = IndexingStatus(self.status)

    @classmethod
    def create(
        cls,
        document_version_id: UUID,
        processing_revision: str,
        model_identifier: str,
        model_revision: str,
        index_name: str,
    ) -> DocumentIndexing:
        return cls(
            uuid4(),
            document_version_id,
            processing_revision,
            model_identifier,
            model_revision,
            index_name,
        )

    def start(self, now: datetime, lease_seconds: int) -> None:
        if (
            self.status is IndexingStatus.PROCESSING
            and self.lease_expires_at
            and self.lease_expires_at > now
        ):
            raise DomainValidationError("Indexing record already has a live lease")
        if lease_seconds < 1:
            raise DomainValidationError("Indexing lease must be positive")
        self.status = IndexingStatus.PROCESSING
        self.attempt_count += 1
        self.started_at = now
        self.completed_at = None
        self.failure_code = None
        self.lease_expires_at = now + timedelta(seconds=lease_seconds)
        self.updated_at = now
        self.revision += 1

    def complete(self, *, indexed: int, failed: int, now: datetime) -> None:
        if indexed < 0 or failed < 0:
            raise DomainValidationError("Index counts cannot be negative")
        self.status = IndexingStatus.COMPLETED
        self.indexed_chunk_count = indexed
        self.failed_chunk_count = failed
        self.completed_at = now
        self.lease_expires_at = None
        self.updated_at = now
        self.revision += 1

    def renew_lease(self, *, now: datetime, lease_seconds: int) -> None:
        if self.status is not IndexingStatus.PROCESSING or lease_seconds < 1:
            raise DomainValidationError("Only active indexing can renew a positive lease")
        self.lease_expires_at = now + timedelta(seconds=lease_seconds)
        self.updated_at = now
        self.revision += 1

    def fail(self, *, code: str, indexed: int, failed: int, now: datetime) -> None:
        self.status = IndexingStatus.FAILED
        self.failure_code = code[:100]
        self.indexed_chunk_count = indexed
        self.failed_chunk_count = failed
        self.completed_at = now
        self.lease_expires_at = None
        self.updated_at = now
        self.revision += 1

    def supersede(self, now: datetime) -> None:
        self.status = IndexingStatus.SUPERSEDED
        self.completed_at = now
        self.lease_expires_at = None
        self.updated_at = now
        self.revision += 1
