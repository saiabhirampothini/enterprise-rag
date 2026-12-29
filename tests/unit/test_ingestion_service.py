import copy
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from enterprise_rag.application.errors import (
    ObjectNotFound,
    PermanentIngestionFailure,
    RetryableIngestionFailure,
    StorageFailure,
)
from enterprise_rag.application.ingestion import DocumentIngestionService, IngestionOutcome
from enterprise_rag.application.ingestion_messages import DocumentIngestionEvent
from enterprise_rag.application.ports import DocumentIndexingRequested, StoredObject
from enterprise_rag.application.processing_pipeline import (
    ParserRegistry,
    RecursiveCharacterChunker,
    TextPreprocessor,
)
from enterprise_rag.domain.documents import Document, DocumentVersion
from enterprise_rag.domain.processing import DocumentProcessing, ProcessingStatus
from enterprise_rag.infrastructure.parsers.docx import DocxDocumentParser
from enterprise_rag.infrastructure.parsers.pdf import PdfDocumentParser
from enterprise_rag.infrastructure.parsers.text import PlainTextDocumentParser


class MemoryDocuments:
    def __init__(self, document: Document, version: DocumentVersion) -> None:
        self.document = document
        self.version = version

    async def get(self, document_id):
        return self.document if document_id == self.document.id else None


class MemoryVersions:
    def __init__(self, version: DocumentVersion) -> None:
        self.version = version

    async def get(self, version_id):
        return self.version if version_id == self.version.id else None


class MemoryProcessings:
    def __init__(self) -> None:
        self.by_key: dict[tuple, DocumentProcessing] = {}
        self.by_id: dict = {}

    async def get(self, version_id, processing_revision):
        return self.by_key.get((version_id, processing_revision))

    async def get_for_update(self, version_id, processing_revision):
        return await self.get(version_id, processing_revision)

    async def get_by_id_for_update(self, processing_id):
        return self.by_id.get(processing_id)

    async def add(self, record):
        self.by_key[(record.document_version_id, record.processing_revision)] = record
        self.by_id[record.id] = record

    async def update(self, record):
        await self.add(record)


class MemoryUnitOfWork:
    def __init__(self, document: Document, version: DocumentVersion) -> None:
        self.documents = MemoryDocuments(document, version)
        self.versions = MemoryVersions(version)
        self.processings = MemoryProcessings()
        self.commits = 0
        self.fail_commit_numbers: set[int] = set()
        self._processing_snapshot = None

    async def __aenter__(self):
        self._processing_snapshot = copy.deepcopy((self.processings.by_key, self.processings.by_id))
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        if exc_type is not None and self._processing_snapshot is not None:
            self.processings.by_key, self.processings.by_id = self._processing_snapshot
        return None

    async def commit(self):
        self.commits += 1
        if self.commits in self.fail_commit_numbers:
            raise RuntimeError("injected database commit failure")


class MemoryStorage:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.uploaded_keys: list[str] = []
        self.fail_upload = False

    async def exists(self, key):
        return key in self.objects

    async def download(self, key, destination):
        if key not in self.objects:
            raise ObjectNotFound("source object missing")
        destination.write(self.objects[key])

    async def upload(self, key, content, *, content_type):
        if self.fail_upload:
            raise StorageFailure("injected artifact upload failure")
        content.seek(0)
        self.objects[key] = content.read()
        self.uploaded_keys.append(key)
        return StoredObject(key, len(self.objects[key]), content_type)


class MemoryPublisher:
    def __init__(self) -> None:
        self.events: list[DocumentIndexingRequested] = []

    async def publish(self, event):
        self.events.append(event)
        return str(event.event_id)


def make_service(*, source_exists: bool = True, indexing_publisher: MemoryPublisher | None = None):
    tenant_id = uuid4()
    document = Document.register(tenant_id, "external", "Title", "upload://source")
    storage_key = f"documents/{tenant_id}/{document.id}/version/source.txt"
    version = DocumentVersion.create(
        document.id,
        1,
        "sha256:source",
        storage_key=storage_key,
        content_type="text/plain",
        file_name="source.txt",
        size_bytes=30,
    )
    uow = MemoryUnitOfWork(document, version)

    async def make_uow():
        return uow

    objects = {storage_key: b"Policy title\n\nText for durable chunking."} if source_exists else {}
    storage = MemoryStorage(objects)
    parsers = ParserRegistry(
        pdf_parser=PdfDocumentParser(),
        docx_parser=DocxDocumentParser(),
        text_parser=PlainTextDocumentParser(),
    )
    service = DocumentIngestionService(
        unit_of_work_factory=make_uow,
        storage=storage,
        parsers=parsers,
        preprocessor=TextPreprocessor(),
        chunker=RecursiveCharacterChunker(chunk_size=20, overlap=4),
        processing_revision="m5-v1",
        lease_seconds=90,
        indexing_publisher=indexing_publisher,
    )
    event = DocumentIngestionEvent(
        event_id=uuid4(),
        event_type="document.ingestion_requested",
        schema_version=1,
        tenant_id=tenant_id,
        document_id=document.id,
        document_version_id=version.id,
        storage_key=storage_key,
        correlation_id="test-correlation",
        created_at=datetime.now(UTC),
    )
    return service, event, storage, uow


@pytest.mark.asyncio
async def test_ingestion_persists_jsonl_artifact_and_duplicate_is_idempotent() -> None:
    service, event, storage, uow = make_service()

    assert await service.process(event) is IngestionOutcome.COMPLETED
    record = await uow.processings.get(event.document_version_id, "m5-v1")
    assert record is not None
    assert record.status is ProcessingStatus.COMPLETED
    assert record.attempt_count == 1
    assert record.chunk_count and record.chunk_count > 1
    artifact = storage.objects[record.artifact_key]
    lines = [line for line in artifact.decode().splitlines() if line]
    assert len(lines) == record.chunk_count
    assert '"tenant_id"' in lines[0]
    upload_count = len(storage.uploaded_keys)

    assert await service.process(event) is IngestionOutcome.ALREADY_COMPLETED
    assert len(storage.uploaded_keys) == upload_count
    assert record.attempt_count == 1


@pytest.mark.asyncio
async def test_completed_chunk_artifact_publishes_idempotent_index_request() -> None:
    publisher = MemoryPublisher()
    service, event, _, _ = make_service(indexing_publisher=publisher)
    assert await service.process(event) is IngestionOutcome.COMPLETED
    assert len(publisher.events) == 1
    request = publisher.events[0]
    assert request.event_type == "document.indexing_requested"
    assert request.schema_version == 1
    assert request.tenant_id == event.tenant_id
    assert request.document_version_id == event.document_version_id
    assert request.chunk_artifact_key.startswith("chunks/")
    assert request.processing_revision == "m5-v1"

    assert await service.process(event) is IngestionOutcome.ALREADY_COMPLETED
    assert len(publisher.events) == 2
    assert publisher.events[1].event_id == request.event_id


@pytest.mark.asyncio
async def test_missing_source_fails_durably_and_can_be_retried() -> None:
    service, event, _, uow = make_service(source_exists=False)
    with pytest.raises(PermanentIngestionFailure, match="source_object_missing"):
        await service.process(event)
    record = await uow.processings.get(event.document_version_id, "m5-v1")
    assert record is not None
    assert record.status is ProcessingStatus.FAILED
    assert record.failure_code == "source_object_missing"
    assert record.attempt_count == 1


@pytest.mark.asyncio
async def test_artifact_upload_failure_is_retryable() -> None:
    service, event, storage, uow = make_service()
    storage.fail_upload = True
    with pytest.raises(RetryableIngestionFailure):
        await service.process(event)
    failed = await uow.processings.get(event.document_version_id, "m5-v1")
    assert failed is not None
    assert failed.status is ProcessingStatus.FAILED
    assert failed.failure_code == "retryable_processing_error"

    storage.fail_upload = False
    assert await service.process(event) is IngestionOutcome.COMPLETED
    completed = await uow.processings.get(event.document_version_id, "m5-v1")
    assert completed is not None and completed.attempt_count == 2


@pytest.mark.asyncio
async def test_database_failure_after_artifact_upload_recovers_on_redelivery() -> None:
    service, event, storage, uow = make_service()
    uow.fail_commit_numbers.add(2)  # fail completion after artifact upload
    with pytest.raises(RetryableIngestionFailure):
        await service.process(event)
    failed = await uow.processings.get(event.document_version_id, "m5-v1")
    assert failed is not None
    assert failed.status is ProcessingStatus.FAILED
    first_artifact_key = storage.uploaded_keys[-1]

    assert await service.process(event) is IngestionOutcome.COMPLETED
    completed = await uow.processings.get(event.document_version_id, "m5-v1")
    assert completed is not None
    assert completed.status is ProcessingStatus.COMPLETED
    assert completed.attempt_count == 2
    assert storage.uploaded_keys[-1] == first_artifact_key


def test_ingestion_event_validates_schema_versions_and_references() -> None:
    payload = {
        "event_id": str(uuid4()),
        "event_type": "document.ingestion_requested",
        "schema_version": 2,
        "tenant_id": str(uuid4()),
        "document_id": str(uuid4()),
        "document_version_id": str(uuid4()),
        "storage_key": "documents/key",
        "correlation_id": "correlation",
        "created_at": datetime.now(UTC).isoformat(),
    }
    with pytest.raises(Exception, match="invalid or unsupported"):
        DocumentIngestionEvent.parse_body(__import__("json").dumps(payload))
    with pytest.raises(Exception, match="invalid or unsupported"):
        DocumentIngestionEvent.parse_body("not-json")
