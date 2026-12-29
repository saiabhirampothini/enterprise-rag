"""Indexing state transition and lease rules."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from enterprise_rag.domain.errors import DomainValidationError
from enterprise_rag.domain.indexing import DocumentIndexing, IndexingStatus


def test_indexing_lease_prevents_duplicate_claim_until_expiry() -> None:
    now = datetime.now(UTC)
    record = DocumentIndexing.create(uuid4(), "m5-v1", "model", "revision", "index-v1")
    record.start(now, lease_seconds=60)
    with pytest.raises(DomainValidationError, match="live lease"):
        record.start(now + timedelta(seconds=10), lease_seconds=60)
    record.start(now + timedelta(seconds=61), lease_seconds=60)
    assert record.attempt_count == 2
    assert record.status is IndexingStatus.PROCESSING


def test_indexing_completion_clears_lease_and_records_counts() -> None:
    now = datetime.now(UTC)
    record = DocumentIndexing.create(uuid4(), "m5-v1", "model", "revision", "index-v1")
    record.start(now, lease_seconds=60)
    record.complete(indexed=7, failed=0, now=now + timedelta(seconds=2))
    assert record.status is IndexingStatus.COMPLETED
    assert record.indexed_chunk_count == 7
    assert record.lease_expires_at is None
