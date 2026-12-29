"""Durable per-document-version processing state and transition rules."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from enterprise_rag.domain.errors import DomainValidationError


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class DocumentProcessing:
    id: UUID
    document_version_id: UUID
    processing_revision: str
    status: ProcessingStatus = ProcessingStatus.PENDING
    attempt_count: int = 0
    artifact_key: str | None = None
    chunk_count: int | None = None
    failure_code: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revision: int = 1

    def __post_init__(self) -> None:
        if not self.processing_revision.strip() or len(self.processing_revision) > 100:
            raise DomainValidationError("processing_revision must contain 1 to 100 characters")
        if self.attempt_count < 0 or self.revision < 1:
            raise DomainValidationError("processing counters must not be negative")
        self.status = ProcessingStatus(self.status)

    @classmethod
    def create(cls, document_version_id: UUID, processing_revision: str) -> DocumentProcessing:
        return cls(
            id=uuid4(),
            document_version_id=document_version_id,
            processing_revision=processing_revision,
            updated_at=datetime.now(UTC),
        )

    def claim(self, *, now: datetime, lease_seconds: int, artifact_missing: bool = False) -> bool:
        if lease_seconds < 1:
            raise DomainValidationError("lease_seconds must be positive")
        if self.status is ProcessingStatus.COMPLETED and not artifact_missing:
            return False
        if (
            self.status is ProcessingStatus.PROCESSING
            and self.lease_expires_at is not None
            and self.lease_expires_at > now
        ):
            return False
        if self.status not in {
            ProcessingStatus.PENDING,
            ProcessingStatus.FAILED,
            ProcessingStatus.PROCESSING,
            ProcessingStatus.COMPLETED,
        }:
            raise DomainValidationError(f"Cannot claim processing record in state {self.status}")
        self.status = ProcessingStatus.PROCESSING
        self.attempt_count += 1
        self.started_at = now
        self.completed_at = None
        self.lease_expires_at = now + timedelta(seconds=lease_seconds)
        self.failure_code = None
        if artifact_missing:
            self.artifact_key = None
            self.chunk_count = None
        self.updated_at = now
        self.revision += 1
        return True

    def renew_lease(self, *, now: datetime, lease_seconds: int) -> None:
        if self.status is not ProcessingStatus.PROCESSING:
            raise DomainValidationError("Only processing records can renew their lease")
        self.lease_expires_at = now + timedelta(seconds=lease_seconds)
        self.updated_at = now
        self.revision += 1

    def complete(self, *, artifact_key: str, chunk_count: int, now: datetime) -> None:
        if self.status is not ProcessingStatus.PROCESSING:
            raise DomainValidationError("Only processing records can complete")
        if not artifact_key.strip() or chunk_count < 1:
            raise DomainValidationError("Completed processing requires an artifact and chunks")
        self.status = ProcessingStatus.COMPLETED
        self.artifact_key = artifact_key
        self.chunk_count = chunk_count
        self.failure_code = None
        self.completed_at = now
        self.lease_expires_at = None
        self.updated_at = now
        self.revision += 1

    def fail(self, *, failure_code: str, now: datetime) -> None:
        if self.status is not ProcessingStatus.PROCESSING:
            raise DomainValidationError("Only processing records can fail")
        if not failure_code.strip() or len(failure_code) > 100:
            raise DomainValidationError("failure_code must contain 1 to 100 characters")
        self.status = ProcessingStatus.FAILED
        self.failure_code = failure_code
        self.completed_at = now
        self.lease_expires_at = None
        self.updated_at = now
        self.revision += 1
