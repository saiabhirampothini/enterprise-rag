"""Batch processing of immutable M5 chunk artifacts into the vector index."""

import asyncio
import json
import logging
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from enterprise_rag.application.errors import (
    RetryableIngestionFailure,
)
from enterprise_rag.application.ingestion_messages import DocumentIndexingEvent
from enterprise_rag.application.ports import (
    BulkIndexResult,
    EmbeddingInputTooLong,
    EmbeddingProvider,
    IndexedChunk,
    ObjectStorage,
    UnitOfWork,
    VectorIndexConfigurationError,
    VectorIndexPort,
)
from enterprise_rag.domain.indexing import DocumentIndexing, IndexingStatus
from enterprise_rag.domain.processing import ProcessingStatus

logger = logging.getLogger(__name__)


class PermanentIndexingFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class DocumentIndexingService:
    def __init__(
        self,
        *,
        unit_of_work_factory: Callable[[], Awaitable[UnitOfWork]],
        storage: ObjectStorage,
        embeddings: EmbeddingProvider,
        vector_index: VectorIndexPort,
        batch_size: int,
        processing_revision: str,
        lease_seconds: int,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._storage = storage
        self._embeddings = embeddings
        self._vector_index = vector_index
        self._batch_size = batch_size
        self._processing_revision = processing_revision
        self._lease_seconds = lease_seconds

    async def process(self, event: DocumentIndexingEvent) -> int:
        process_record = await self._validate_event(event)
        if process_record.status is not ProcessingStatus.COMPLETED:
            raise PermanentIndexingFailure("chunk_processing_not_completed")
        if process_record.artifact_key != event.chunk_artifact_key:
            raise PermanentIndexingFailure("chunk_artifact_mismatch")
        version = await self._latest_version(event.document_id)
        now = datetime.now(UTC)
        async with await self._unit_of_work_factory() as uow:
            record = await uow.indexings.get_for_update(
                event.document_version_id,
                event.processing_revision,
                self._embeddings.model_identifier,
                self._embeddings.model_revision,
            )
            is_new = record is None
            if is_new:
                record = DocumentIndexing.create(
                    event.document_version_id,
                    event.processing_revision,
                    self._embeddings.model_identifier,
                    self._embeddings.model_revision,
                    self._vector_index.index_name,
                )
            if record.status is IndexingStatus.COMPLETED:
                return record.indexed_chunk_count
            if version is None or version.id != event.document_version_id:
                record.supersede(now)
                if is_new:
                    await uow.indexings.add(record)
                else:
                    await uow.indexings.update(record)
                await uow.commit()
                return 0
            if (
                record.status is IndexingStatus.PROCESSING
                and record.lease_expires_at is not None
                and record.lease_expires_at > now
            ):
                raise RetryableIngestionFailure("Another indexing worker holds the lease")
            record.start(now, self._lease_seconds)
            if is_new:
                await uow.indexings.add(record)
            else:
                await uow.indexings.update(record)
            await uow.commit()

        indexed_count = 0
        failed_count = 0
        try:
            await self._vector_index.ensure_index(self._embeddings.dimension)
            with tempfile.TemporaryDirectory(prefix="enterprise-rag-indexing-") as temp_dir:
                artifact = Path(temp_dir) / "chunks.jsonl"
                with artifact.open("wb") as target:
                    await self._storage.download(event.chunk_artifact_key, target)
                batch: list[dict[str, object]] = []
                with artifact.open(encoding="utf-8") as source:
                    for line in source:
                        if not line.strip():
                            continue
                        try:
                            raw = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise PermanentIndexingFailure("invalid_chunk_artifact_json") from exc
                        if not isinstance(raw, dict):
                            raise PermanentIndexingFailure("invalid_chunk_artifact_record")
                        self._validate_chunk(raw, event)
                        batch.append(cast(dict[str, object], raw))
                        if len(batch) == self._batch_size:
                            indexed, failed = await self._index_batch(batch, event)
                            indexed_count += indexed
                            failed_count += failed
                            batch = []
                    if batch:
                        indexed, failed = await self._index_batch(batch, event)
                        indexed_count += indexed
                        failed_count += failed
            if failed_count:
                raise RetryableIngestionFailure(
                    f"{failed_count} OpenSearch bulk items failed; retry is idempotent"
                )
            if indexed_count == 0:
                raise PermanentIndexingFailure("empty_chunk_artifact")
            current = await self._latest_version(event.document_id)
            if current is None or current.id != event.document_version_id:
                await self._supersede(event)
                return 0
            await self._vector_index.activate_document_version(
                tenant_id=str(event.tenant_id),
                document_id=str(event.document_id),
                document_version_id=str(event.document_version_id),
            )
            await self._finish(event, indexed_count, failed_count, None)
            logger.info(
                "Document version indexing completed",
                extra={
                    "event_id": str(event.event_id),
                    "correlation_id": event.correlation_id,
                    "tenant_id": str(event.tenant_id),
                    "document_id": str(event.document_id),
                    "document_version_id": str(event.document_version_id),
                    "embedding_model": self._embeddings.model_identifier,
                    "embedding_model_revision": self._embeddings.model_revision,
                    "indexed_chunk_count": indexed_count,
                    "failed_chunk_count": failed_count,
                },
            )
            return indexed_count
        except EmbeddingInputTooLong as exc:
            await self._finish(event, indexed_count, failed_count + 1, "model_token_limit")
            raise PermanentIndexingFailure("model_token_limit") from exc
        except VectorIndexConfigurationError as exc:
            await self._finish(event, indexed_count, failed_count, "index_mapping_mismatch")
            raise PermanentIndexingFailure("index_mapping_mismatch") from exc
        except PermanentIndexingFailure as exc:
            await self._finish(event, indexed_count, failed_count, exc.code)
            raise
        except RetryableIngestionFailure:
            await self._finish(event, indexed_count, failed_count, "partial_bulk_failure")
            raise
        except Exception as exc:
            await self._finish(event, indexed_count, failed_count, "indexing_dependency_error")
            raise RetryableIngestionFailure("Indexing dependency failed") from exc

    async def renew_lease(self, event: DocumentIndexingEvent) -> None:
        async with await self._unit_of_work_factory() as uow:
            record = await uow.indexings.get_for_update(
                event.document_version_id,
                event.processing_revision,
                self._embeddings.model_identifier,
                self._embeddings.model_revision,
            )
            if record is None or record.status is not IndexingStatus.PROCESSING:
                return
            record.renew_lease(now=datetime.now(UTC), lease_seconds=self._lease_seconds)
            await uow.indexings.update(record)
            await uow.commit()

    async def _index_batch(
        self, batch: list[dict[str, object]], event: DocumentIndexingEvent
    ) -> tuple[int, int]:
        texts = [str(item["text"]) for item in batch]
        vectors = await asyncio.to_thread(self._embeddings.embed_batch, texts)
        if len(vectors) != len(batch) or any(len(v) != self._embeddings.dimension for v in vectors):
            raise PermanentIndexingFailure("embedding_dimension_mismatch")
        docs: list[IndexedChunk] = []
        for item, vector in zip(batch, vectors, strict=True):
            metadata = item.get("source_metadata", {})
            if not isinstance(metadata, dict):
                raise PermanentIndexingFailure("invalid_chunk_source_metadata")
            docs.append(
                IndexedChunk(
                    chunk_id=str(item["chunk_id"]),
                    chunk_index=int(item["chunk_index"]),
                    tenant_id=str(event.tenant_id),
                    document_id=str(event.document_id),
                    document_version_id=str(event.document_version_id),
                    text=str(item["text"]),
                    embedding=tuple(vector),
                    source_metadata=cast(dict[str, str | int | float | bool | None], metadata),
                    embedding_model=self._embeddings.model_identifier,
                    embedding_model_revision=self._embeddings.model_revision,
                    processing_revision=event.processing_revision,
                )
            )
        result: BulkIndexResult = await self._vector_index.bulk_index(docs)
        if result.failures:
            logger.error(
                "OpenSearch rejected bulk indexing items",
                extra={
                    "failure_count": len(result.failures),
                    "failure_reasons": [failure.reason[:300] for failure in result.failures[:5]],
                    "correlation_id": event.correlation_id,
                },
            )
        return len(result.indexed_ids), len(result.failures)

    @staticmethod
    def _validate_chunk(item: dict[str, object], event: DocumentIndexingEvent) -> None:
        required = {
            "chunk_id",
            "chunk_index",
            "text",
            "document_id",
            "document_version_id",
            "tenant_id",
            "processing_revision",
        }
        if not required.issubset(item):
            raise PermanentIndexingFailure("chunk_metadata_missing")
        if (
            str(item["tenant_id"]) != str(event.tenant_id)
            or str(item["document_id"]) != str(event.document_id)
            or str(item["document_version_id"]) != str(event.document_version_id)
            or str(item["processing_revision"]) != event.processing_revision
            or not isinstance(item["text"], str)
            or not item["text"].strip()
            or int(item["chunk_index"]) < 0
        ):
            raise PermanentIndexingFailure("chunk_metadata_mismatch")

    async def _validate_event(self, event: DocumentIndexingEvent):
        async with await self._unit_of_work_factory() as uow:
            document = await uow.documents.get(event.document_id)
            version = await uow.versions.get(event.document_version_id)
            process = await uow.processings.get(
                event.document_version_id, event.processing_revision
            )
        if (
            document is None
            or document.tenant_id != event.tenant_id
            or version is None
            or version.document_id != event.document_id
            or process is None
        ):
            raise PermanentIndexingFailure("message_reference_mismatch")
        return process

    async def _latest_version(self, document_id):
        async with await self._unit_of_work_factory() as uow:
            versions = await uow.versions.list_for_document(document_id)
        return versions[-1] if versions else None

    async def _finish(
        self, event: DocumentIndexingEvent, indexed: int, failed: int, failure_code: str | None
    ) -> None:
        async with await self._unit_of_work_factory() as uow:
            record = await uow.indexings.get_for_update(
                event.document_version_id,
                event.processing_revision,
                self._embeddings.model_identifier,
                self._embeddings.model_revision,
            )
            if record is None:
                return
            if failure_code:
                record.fail(
                    code=failure_code, indexed=indexed, failed=failed, now=datetime.now(UTC)
                )
            else:
                record.complete(indexed=indexed, failed=failed, now=datetime.now(UTC))
            await uow.indexings.update(record)
            await uow.commit()

    async def _supersede(self, event: DocumentIndexingEvent) -> None:
        async with await self._unit_of_work_factory() as uow:
            record = await uow.indexings.get_for_update(
                event.document_version_id,
                event.processing_revision,
                self._embeddings.model_identifier,
                self._embeddings.model_revision,
            )
            if record is None:
                return
            record.supersede(datetime.now(UTC))
            await uow.indexings.update(record)
            await uow.commit()
