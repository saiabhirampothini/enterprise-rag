import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from enterprise_rag.application.errors import RetryableIngestionFailure
from enterprise_rag.application.ingestion import IngestionOutcome
from enterprise_rag.application.ingestion_messages import DocumentIngestionEvent
from enterprise_rag.application.ports import ReceivedMessage
from enterprise_rag.application.worker import IngestionWorker


class FakeConsumer:
    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.visibility_changes: list[tuple[str, int]] = []

    async def receive_messages(self, **kwargs):
        return []

    async def delete_message(self, receipt_handle):
        self.deleted.append(receipt_handle)

    async def change_visibility(self, receipt_handle, visibility_timeout):
        self.visibility_changes.append((receipt_handle, visibility_timeout))


class FakeIngestion:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.processed = []

    async def process(self, event):
        self.processed.append(event)
        if self.error:
            raise self.error
        return IngestionOutcome.COMPLETED

    async def renew_lease(self, event):
        return None


def make_message(body: str) -> ReceivedMessage:
    return ReceivedMessage("message-1", "receipt-1", body, 2)


def make_event_body() -> str:
    return DocumentIngestionEvent(
        event_id=uuid4(),
        event_type="document.ingestion_requested",
        schema_version=1,
        tenant_id=uuid4(),
        document_id=uuid4(),
        document_version_id=uuid4(),
        storage_key="documents/source.txt",
        correlation_id="correlation-test",
        created_at=datetime.now(UTC),
    ).model_dump_json()


def make_worker(consumer: FakeConsumer, ingestion: FakeIngestion) -> IngestionWorker:
    return IngestionWorker(
        consumer=consumer,
        ingestion=ingestion,
        concurrency=2,
        wait_seconds=1,
        visibility_timeout=10,
    )


class StopAfterFirstReceive(FakeConsumer):
    def __init__(self, stop_event, message):
        super().__init__()
        self.stop_event = stop_event
        self.message = message
        self.receives = 0

    async def receive_messages(self, **kwargs):
        self.receives += 1
        if self.receives == 1:
            return [self.message]
        self.stop_event.set()
        return []


@pytest.mark.asyncio
async def test_worker_deletes_message_only_after_successful_processing() -> None:
    consumer, ingestion = FakeConsumer(), FakeIngestion()
    worker = make_worker(consumer, ingestion)
    await worker._handle(make_message(make_event_body()))
    assert consumer.deleted == ["receipt-1"]
    assert len(ingestion.processed) == 1


@pytest.mark.asyncio
async def test_worker_leaves_malformed_and_retryable_messages_for_redrive() -> None:
    consumer, ingestion = FakeConsumer(), FakeIngestion(RetryableIngestionFailure("temporary"))
    worker = make_worker(consumer, ingestion)
    await worker._handle(make_message("not-json"))
    await worker._handle(make_message(make_event_body()))
    assert consumer.deleted == []
    assert len(ingestion.processed) == 1


@pytest.mark.asyncio
async def test_worker_stops_intake_and_drains_received_messages() -> None:
    stop_event = asyncio.Event()
    consumer = StopAfterFirstReceive(stop_event, make_message(make_event_body()))
    ingestion = FakeIngestion()
    await make_worker(consumer, ingestion).run(stop_event)
    assert consumer.deleted == ["receipt-1"]
    assert len(ingestion.processed) == 1
