from io import BytesIO
from uuid import uuid4

import pytest

from enterprise_rag.application.errors import UploadRejected
from enterprise_rag.application.ports import StoredObject
from enterprise_rag.application.uploads import DocumentUploadService
from enterprise_rag.domain.documents import Document, DocumentVersion


class FakeDocuments:
    def __init__(self) -> None:
        self.tenant_id = uuid4()
        self.document = Document.register(self.tenant_id, "external", "Title", "file:///source")
        self.versions: list[DocumentVersion] = []

    async def get_document(self, document_id, tenant_id):
        assert document_id == self.document.id and tenant_id == self.tenant_id
        return self.document

    async def get_document_versions(self, document_id, tenant_id):
        return self.versions

    async def create_document_version(self, command):
        version = DocumentVersion.create(
            command.document_id,
            command.version_number,
            command.source_checksum,
            storage_key=command.storage_key,
            content_type=command.content_type,
            file_name=command.file_name,
            size_bytes=command.size_bytes,
        )
        self.versions.append(version)
        return version


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def upload(self, storage_key, content, *, content_type):
        self.objects[storage_key] = content.read()
        return StoredObject(storage_key, len(self.objects[storage_key]), content_type)

    async def delete(self, storage_key):
        self.deleted.append(storage_key)
        self.objects.pop(storage_key, None)


class FakePublisher:
    def __init__(self) -> None:
        self.events = []

    async def publish(self, event):
        self.events.append(event)
        return "message-id"


@pytest.mark.asyncio
async def test_upload_stores_version_and_publishes_metadata_only_event() -> None:
    documents, storage, publisher = FakeDocuments(), FakeStorage(), FakePublisher()
    service = DocumentUploadService(
        documents=documents,
        storage=storage,
        publisher=publisher,
        max_upload_bytes=100,
        allowed_content_types=frozenset({"text/plain"}),
    )
    version = await service.upload(
        document_id=documents.document.id,
        tenant_id=documents.tenant_id,
        version_number=1,
        filename="../../policy.txt",
        content_type="text/plain; charset=utf-8",
        content=BytesIO(b"policy content"),
    )
    assert version.file_name == "policy.txt"
    assert version.size_bytes == len(b"policy content")
    assert version.storage_key in storage.objects
    assert len(publisher.events) == 1
    assert publisher.events[0].document_version_id == version.id
    assert b"policy content" not in str(publisher.events[0]).encode()


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_type_and_oversize_content() -> None:
    documents = FakeDocuments()
    service = DocumentUploadService(
        documents=documents,
        storage=FakeStorage(),
        publisher=FakePublisher(),
        max_upload_bytes=4,
        allowed_content_types=frozenset({"text/plain"}),
    )
    kwargs = {
        "document_id": documents.document.id,
        "tenant_id": documents.tenant_id,
        "version_number": 1,
        "filename": "doc.txt",
        "content_type": "text/plain",
    }
    with pytest.raises(UploadRejected):
        await service.upload(**kwargs, content=BytesIO(b"12345"))
    with pytest.raises(UploadRejected):
        await service.upload(
            **(kwargs | {"content_type": "application/zip"}), content=BytesIO(b"x")
        )
