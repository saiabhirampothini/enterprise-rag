from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from enterprise_rag.domain.errors import DomainValidationError
from enterprise_rag.domain.processing import DocumentProcessing, ProcessingStatus


def test_processing_state_transitions_complete_and_replay_idempotently() -> None:
    record = DocumentProcessing.create(uuid4(), "m5-v1")
    now = datetime.now(UTC)

    assert record.status is ProcessingStatus.PENDING
    assert record.claim(now=now, lease_seconds=60)
    assert record.status is ProcessingStatus.PROCESSING
    assert record.attempt_count == 1
    assert not record.claim(now=now + timedelta(seconds=10), lease_seconds=60)

    record.complete(artifact_key="chunks/v1.jsonl", chunk_count=2, now=now)
    assert record.status is ProcessingStatus.COMPLETED
    assert record.completed_at == now
    assert not record.claim(now=now + timedelta(seconds=1), lease_seconds=60)


def test_failed_processing_can_retry_and_tracks_attempt_count() -> None:
    record = DocumentProcessing.create(uuid4(), "m5-v1")
    now = datetime.now(UTC)
    record.claim(now=now, lease_seconds=60)
    record.fail(failure_code="malformed_pdf", now=now)
    assert record.status is ProcessingStatus.FAILED
    assert record.failure_code == "malformed_pdf"
    assert record.claim(now=now + timedelta(seconds=1), lease_seconds=60)
    assert record.attempt_count == 2
    assert record.failure_code is None


def test_processing_rejects_invalid_completion_and_overlap_lease() -> None:
    record = DocumentProcessing.create(uuid4(), "m5-v1")
    with pytest.raises(DomainValidationError):
        record.complete(artifact_key="", chunk_count=0, now=datetime.now(UTC))
    with pytest.raises(DomainValidationError):
        record.claim(now=datetime.now(UTC), lease_seconds=0)
