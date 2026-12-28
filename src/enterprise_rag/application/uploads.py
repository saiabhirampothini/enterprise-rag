"""Coordinate file validation, object persistence, version persistence, and dispatch."""

import asyncio
import hashlib
import logging
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import PurePath
from typing import BinaryIO
from uuid import UUID, uuid4

from enterprise_rag.application.commands import CreateDocumentVersionCommand
from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.application.errors import DuplicateDocumentVersion, UploadRejected
from enterprise_rag.application.ports import (
    DocumentIngestionRequested,
    MessagePublisher,
    ObjectStorage,
)
from enterprise_rag.domain.documents import DocumentVersion

logger = logging.getLogger(__name__)


def _safe_filename(raw_name: str) -> str:
    normalized = unicodedata.normalize("NFKC", raw_name.replace("\\", "/"))
    name = PurePath(normalized).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-")[:128]
    return name or "document"


def _measure_and_hash(content: BinaryIO, max_bytes: int) -> tuple[int, str]:
    content.seek(0)
    digest = hashlib.sha256()
    size = 0
    while block := content.read(1024 * 1024):
        size += len(block)
        if size > max_bytes:
            content.seek(0)
            raise UploadRejected("Uploaded file exceeds the configured size limit")
        digest.update(block)
    content.seek(0)
    return size, f"sha256:{digest.hexdigest()}"


class DocumentUploadService:
    def __init__(
        self,
        *,
        documents: DocumentManagementService,
        storage: ObjectStorage,
        publisher: MessagePublisher,
        max_upload_bytes: int,
        allowed_content_types: frozenset[str],
    ) -> None:
        self._documents = documents
        self._storage = storage
        self._publisher = publisher
        self._max_upload_bytes = max_upload_bytes
        self._allowed_content_types = allowed_content_types

    async def upload(
        self,
        *,
        document_id: UUID,
        tenant_id: UUID,
        version_number: int,
        filename: str,
        content_type: str,
        content: BinaryIO,
        correlation_id: str | None = None,
    ) -> DocumentVersion:
        normalized_type = content_type.split(";", maxsplit=1)[0].strip().lower()
        if normalized_type not in self._allowed_content_types:
            raise UploadRejected("Uploaded file type is not allowed")
        # Confirm tenant scope and reject known duplicates before external I/O.
        await self._documents.get_document(document_id, tenant_id)
        existing = await self._documents.get_document_versions(document_id, tenant_id)
        if any(item.version_number == version_number for item in existing):
            raise DuplicateDocumentVersion(
                f"Document {document_id} already has version {version_number}"
            )
        size, checksum = await asyncio.to_thread(_measure_and_hash, content, self._max_upload_bytes)
        object_id = uuid4()
        safe_name = _safe_filename(filename)
        storage_key = f"documents/{tenant_id}/{document_id}/{object_id}/{safe_name}"
        stored = await self._storage.upload(storage_key, content, content_type=normalized_type)
        try:
            version = await self._documents.create_document_version(
                CreateDocumentVersionCommand(
                    document_id=document_id,
                    tenant_id=tenant_id,
                    version_number=version_number,
                    source_checksum=checksum,
                    storage_key=stored.storage_key,
                    content_type=stored.content_type,
                    file_name=safe_name,
                    size_bytes=size,
                )
            )
        except Exception:
            try:
                await self._storage.delete(stored.storage_key)
            except Exception:
                logger.exception(
                    "Uploaded object cleanup failed",
                    extra={"document_id": str(document_id), "tenant_id": str(tenant_id)},
                )
            raise
        event = DocumentIngestionRequested(
            event_id=uuid4(),
            tenant_id=tenant_id,
            document_id=document_id,
            document_version_id=version.id,
            storage_key=stored.storage_key,
            correlation_id=correlation_id or str(uuid4()),
            created_at=datetime.now(UTC),
        )
        await self._publisher.publish(event)
        return version
