"""Idempotent document ingestion use case, independent of SQS and cloud SDKs."""

import asyncio
import hashlib
import json
import logging
import re
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from enterprise_rag.application.errors import (
    ObjectNotFound,
    PermanentIngestionFailure,
    ProcessingAlreadyInProgress,
    RetryableIngestionFailure,
)
from enterprise_rag.application.ingestion_messages import DocumentIngestionEvent
from enterprise_rag.application.ports import (
    DocumentIndexingRequested,
    MessagePublisher,
    ObjectStorage,
    UnitOfWork,
)
from enterprise_rag.application.processing_pipeline import (
    Chunker,
    ParserRegistry,
    TextPreprocessor,
)
from enterprise_rag.domain.errors import DuplicateProcessingRecord
from enterprise_rag.domain.processing import DocumentProcessing, ProcessingStatus

logger = logging.getLogger(__name__)


class IngestionOutcome(StrEnum):
    COMPLETED = "completed"
    ALREADY_COMPLETED = "already_completed"


class DocumentIngestionService:
    def __init__(
        self,
        *,
        unit_of_work_factory: Callable[[], Awaitable[UnitOfWork]],
        storage: ObjectStorage,
        parsers: ParserRegistry,
        preprocessor: TextPreprocessor,
        chunker: Chunker,
        processing_revision: str,
        lease_seconds: int,
        indexing_publisher: MessagePublisher | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._storage = storage
        self._parsers = parsers
        self._preprocessor = preprocessor
        self._chunker = chunker
        self._processing_revision = processing_revision
        self._lease_seconds = lease_seconds
        self._indexing_publisher = indexing_publisher

    async def process(self, event: DocumentIngestionEvent) -> IngestionOutcome:
        version = await self._validate_references(event)
        expected_artifact_key = self._artifact_key(event)
        claim = await self._claim(event, expected_artifact_key)
        if claim is None:
            await self._publish_indexing_request(event, expected_artifact_key)
            return IngestionOutcome.ALREADY_COMPLETED
        processing_id, attempt_count = claim
        try:
            parser = self._parsers.select(
                content_type=version.content_type,
                file_name=version.file_name,
            )
            with tempfile.TemporaryDirectory(prefix="enterprise-rag-ingestion-") as temp_dir:
                source_name = Path(version.file_name or "source-document").name
                source_path = Path(temp_dir) / (source_name or "source-document")
                with source_path.open("wb") as source_file:
                    await self._storage.download(event.storage_key, source_file)
                parsed = await asyncio.to_thread(parser.parse, source_path)
                parsed = await asyncio.to_thread(self._preprocessor.process, parsed)
                chunks = await asyncio.to_thread(self._chunker.chunk, parsed)
                if not chunks:
                    raise PermanentIngestionFailure("empty_document")
                artifact_path = Path(temp_dir) / "chunks.jsonl"
                with artifact_path.open("w", encoding="utf-8", newline="\n") as output:
                    for chunk in chunks:
                        chunk_id = uuid5(
                            NAMESPACE_URL,
                            f"enterprise-rag:{event.document_version_id}:"
                            f"{self._processing_revision}:{chunk.chunk_index}:"
                            f"{hashlib.sha256(chunk.text.encode('utf-8')).hexdigest()}",
                        )
                        record = {
                            "chunk_id": str(chunk_id),
                            "chunk_index": chunk.chunk_index,
                            "text": chunk.text,
                            "document_id": str(event.document_id),
                            "document_version_id": str(event.document_version_id),
                            "tenant_id": str(event.tenant_id),
                            "source_metadata": {
                                **parsed.source_metadata,
                                **chunk.source_metadata,
                                "file_name": version.file_name,
                                "content_type": version.content_type,
                            },
                            "processing_revision": self._processing_revision,
                        }
                        output.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
                        output.write("\n")
                with artifact_path.open("rb") as artifact_file:
                    await self._storage.upload(
                        expected_artifact_key,
                        artifact_file,
                        content_type="application/x-ndjson",
                    )
            await self._complete(
                processing_id,
                attempt_count,
                expected_artifact_key,
                len(chunks),
            )
            await self._publish_indexing_request(event, expected_artifact_key)
            logger.info(
                "Document version processing completed",
                extra=self._log_fields(event, attempt_count, chunk_count=len(chunks)),
            )
            return IngestionOutcome.COMPLETED
        except PermanentIngestionFailure as exc:
            await self._record_failure(processing_id, attempt_count, exc.failure_code)
            raise
        except ObjectNotFound as exc:
            await self._record_failure(processing_id, attempt_count, "source_object_missing")
            raise PermanentIngestionFailure("source_object_missing") from exc
        except Exception as exc:
            await self._record_failure(processing_id, attempt_count, "retryable_processing_error")
            raise RetryableIngestionFailure("Document ingestion dependency failed") from exc

    async def _publish_indexing_request(
        self, event: DocumentIngestionEvent, artifact_key: str
    ) -> None:
        if self._indexing_publisher is None:
            return
        indexing_event = DocumentIndexingRequested(
            event_id=uuid5(
                NAMESPACE_URL,
                f"enterprise-rag:index:{event.document_version_id}:{self._processing_revision}",
            ),
            tenant_id=event.tenant_id,
            document_id=event.document_id,
            document_version_id=event.document_version_id,
            chunk_artifact_key=artifact_key,
            processing_revision=self._processing_revision,
            correlation_id=event.correlation_id,
            created_at=datetime.now(UTC),
        )
        try:
            await self._indexing_publisher.publish(indexing_event)
        except Exception as exc:
            raise RetryableIngestionFailure(
                "Indexing request could not be published after chunk processing"
            ) from exc

    async def renew_lease(self, event: DocumentIngestionEvent) -> None:
        async with await self._unit_of_work_factory() as unit_of_work:
            record = await unit_of_work.processings.get_for_update(
                event.document_version_id, self._processing_revision
            )
            if record is None or record.status is not ProcessingStatus.PROCESSING:
                return
            record.renew_lease(now=datetime.now(UTC), lease_seconds=self._lease_seconds)
            await unit_of_work.processings.update(record)
            await unit_of_work.commit()

    async def _validate_references(self, event: DocumentIngestionEvent):
        async with await self._unit_of_work_factory() as unit_of_work:
            document = await unit_of_work.documents.get(event.document_id)
            version = await unit_of_work.versions.get(event.document_version_id)
        if (
            document is None
            or document.tenant_id != event.tenant_id
            or version is None
            or version.document_id != event.document_id
            or version.storage_key is None
            or version.storage_key != event.storage_key
        ):
            raise PermanentIngestionFailure("message_reference_mismatch")
        return version

    async def _claim(
        self, event: DocumentIngestionEvent, artifact_key: str
    ) -> tuple[UUID, int] | None:
        existing = await self._read_processing(event.document_version_id)
        artifact_missing = False
        if existing is not None and existing.status is ProcessingStatus.COMPLETED:
            if existing.artifact_key and await self._storage.exists(existing.artifact_key):
                return None
            artifact_missing = True

        for retry in range(2):
            try:
                async with await self._unit_of_work_factory() as unit_of_work:
                    document = await unit_of_work.documents.get(event.document_id)
                    version = await unit_of_work.versions.get(event.document_version_id)
                    if (
                        document is None
                        or document.tenant_id != event.tenant_id
                        or version is None
                        or version.document_id != event.document_id
                        or version.storage_key != event.storage_key
                    ):
                        raise PermanentIngestionFailure("message_reference_mismatch")
                    processing = await unit_of_work.processings.get_for_update(
                        event.document_version_id, self._processing_revision
                    )
                    now = datetime.now(UTC)
                    if processing is None:
                        processing = DocumentProcessing.create(
                            event.document_version_id, self._processing_revision
                        )
                        claimed = processing.claim(now=now, lease_seconds=self._lease_seconds)
                        await unit_of_work.processings.add(processing)
                    else:
                        missing = (
                            artifact_missing and processing.status is ProcessingStatus.COMPLETED
                        )
                        claimed = processing.claim(
                            now=now,
                            lease_seconds=self._lease_seconds,
                            artifact_missing=missing,
                        )
                        if claimed:
                            await unit_of_work.processings.update(processing)
                        elif processing.status is ProcessingStatus.COMPLETED:
                            return None
                    await unit_of_work.commit()
                if not claimed:
                    raise ProcessingAlreadyInProgress("Another worker holds the processing lease")
                return processing.id, processing.attempt_count
            except DuplicateProcessingRecord:
                if retry:
                    raise
        raise ProcessingAlreadyInProgress("Another worker claimed this document version")

    async def _read_processing(self, document_version_id: UUID) -> DocumentProcessing | None:
        async with await self._unit_of_work_factory() as unit_of_work:
            return await unit_of_work.processings.get(
                document_version_id, self._processing_revision
            )

    async def _complete(
        self,
        processing_id: UUID,
        attempt_count: int,
        artifact_key: str,
        chunk_count: int,
    ) -> None:
        async with await self._unit_of_work_factory() as unit_of_work:
            record = await unit_of_work.processings.get_by_id_for_update(processing_id)
            if record is None or record.attempt_count != attempt_count:
                raise RetryableIngestionFailure("Processing record disappeared")
            record.complete(
                artifact_key=artifact_key,
                chunk_count=chunk_count,
                now=datetime.now(UTC),
            )
            await unit_of_work.processings.update(record)
            await unit_of_work.commit()

    async def _record_failure(
        self, processing_id: UUID, attempt_count: int, failure_code: str
    ) -> None:
        try:
            async with await self._unit_of_work_factory() as unit_of_work:
                record = await unit_of_work.processings.get_by_id_for_update(processing_id)
                if (
                    record is None
                    or record.status is not ProcessingStatus.PROCESSING
                    or record.attempt_count != attempt_count
                ):
                    return
                record.fail(failure_code=failure_code, now=datetime.now(UTC))
                await unit_of_work.processings.update(record)
                await unit_of_work.commit()
        except Exception as exc:
            logger.error(
                "Could not persist ingestion failure state",
                extra={"failure_type": type(exc).__name__},
            )

    def _artifact_key(self, event: DocumentIngestionEvent) -> str:
        safe_revision = re.sub(r"[^A-Za-z0-9._-]+", "_", self._processing_revision).strip("._-")
        revision_hash = hashlib.sha256(self._processing_revision.encode()).hexdigest()[:12]
        safe_revision = f"{safe_revision[:60] or 'revision'}-{revision_hash}"
        return (
            f"chunks/{event.tenant_id}/{event.document_id}/"
            f"{event.document_version_id}/{safe_revision}.jsonl"
        )

    def _log_fields(
        self, event: DocumentIngestionEvent, attempt_count: int, *, chunk_count: int | None = None
    ) -> dict[str, str | int]:
        fields: dict[str, str | int] = {
            "event_id": str(event.event_id),
            "correlation_id": event.correlation_id,
            "tenant_id": str(event.tenant_id),
            "document_id": str(event.document_id),
            "document_version_id": str(event.document_version_id),
            "processing_revision": self._processing_revision,
            "attempt_count": attempt_count,
        }
        if chunk_count is not None:
            fields["chunk_count"] = chunk_count
        return fields
