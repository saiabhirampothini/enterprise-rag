"""SQLAlchemy repository adapters and domain/ORM data mapping."""

from dataclasses import asdict, dataclass
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from enterprise_rag.domain.conversations import Citation, Conversation, Message, MessageRole
from enterprise_rag.domain.documents import (
    Document,
    DocumentChunk,
    DocumentStatus,
    DocumentVersion,
    Tenant,
)
from enterprise_rag.domain.errors import ConcurrentModification
from enterprise_rag.domain.indexing import DocumentIndexing, IndexingStatus
from enterprise_rag.domain.processing import DocumentProcessing, ProcessingStatus
from enterprise_rag.domain.value_objects import TenantSlug
from enterprise_rag.infrastructure.database.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentIndexingModel,
    DocumentModel,
    DocumentProcessingModel,
    DocumentVersionModel,
    MessageModel,
    TenantModel,
)


class SqlAlchemyTenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, tenant: Tenant) -> None:
        self._session.add(
            TenantModel(
                id=tenant.id,
                name=tenant.name,
                slug=tenant.slug.value,
                created_at=tenant.created_at,
            )
        )

    async def get(self, tenant_id: UUID) -> Tenant | None:
        model = await self._session.get(TenantModel, tenant_id)
        return self._to_domain(model) if model else None

    async def get_by_slug(self, slug: TenantSlug) -> Tenant | None:
        model = await self._session.scalar(
            select(TenantModel).where(TenantModel.slug == slug.value)
        )
        return self._to_domain(model) if model else None

    async def update(self, tenant: Tenant) -> None:
        model = await self._session.get(TenantModel, tenant.id)
        if model is None:
            raise LookupError(f"Tenant {tenant.id} does not exist")
        model.name = tenant.name
        model.slug = tenant.slug

    async def delete(self, tenant_id: UUID) -> bool:
        result = await self._session.execute(delete(TenantModel).where(TenantModel.id == tenant_id))
        return bool(result.rowcount)

    @staticmethod
    def _to_domain(model: TenantModel) -> Tenant:
        return Tenant(model.id, model.name, model.slug, model.created_at)


class SqlAlchemyDocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, document: Document) -> None:
        self._session.add(self._to_model(document))

    async def get(self, document_id: UUID) -> Document | None:
        model = await self._session.get(DocumentModel, document_id)
        return self._to_domain(model) if model else None

    async def get_for_tenant(self, tenant_id: UUID, external_id: str) -> Document | None:
        model = await self._session.scalar(
            select(DocumentModel).where(
                DocumentModel.tenant_id == tenant_id,
                DocumentModel.external_id == external_id,
            )
        )
        return self._to_domain(model) if model else None

    async def list_for_tenant(
        self, tenant_id: UUID, *, offset: int = 0, limit: int = 100
    ) -> list[Document]:
        models = await self._session.scalars(
            select(DocumentModel)
            .where(DocumentModel.tenant_id == tenant_id)
            .order_by(DocumentModel.created_at, DocumentModel.id)
            .offset(offset)
            .limit(limit)
        )
        return [self._to_domain(model) for model in models]

    async def update(self, document: Document) -> None:
        model = await self._session.get(DocumentModel, document.id)
        if model is None:
            raise LookupError(f"Document {document.id} does not exist")
        if model.revision != document.revision - 1:
            raise ConcurrentModification(f"Document {document.id} has changed")
        model.external_id = document.external_id
        model.title = document.title
        model.source_uri = document.source_uri
        model.status = document.status.value
        model.updated_at = document.updated_at

    async def delete(self, document_id: UUID) -> bool:
        result = await self._session.execute(
            delete(DocumentModel).where(DocumentModel.id == document_id)
        )
        return bool(result.rowcount)

    @staticmethod
    def _to_model(document: Document) -> DocumentModel:
        return DocumentModel(
            id=document.id,
            tenant_id=document.tenant_id,
            external_id=document.external_id,
            title=document.title,
            source_uri=document.source_uri,
            status=document.status.value,
            created_at=document.created_at,
            updated_at=document.updated_at,
            revision=document.revision,
        )

    @staticmethod
    def _to_domain(model: DocumentModel) -> Document:
        return Document(
            id=model.id,
            tenant_id=model.tenant_id,
            external_id=model.external_id,
            title=model.title,
            source_uri=model.source_uri,
            status=DocumentStatus(model.status),
            created_at=model.created_at,
            updated_at=model.updated_at,
            revision=model.revision,
        )


class SqlAlchemyDocumentVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, version: DocumentVersion) -> None:
        self._session.add(
            DocumentVersionModel(
                id=version.id,
                document_id=version.document_id,
                version_number=version.version_number,
                source_checksum=version.source_checksum,
                created_at=version.created_at,
                storage_key=version.storage_key,
                content_type=version.content_type,
                file_name=version.file_name,
                size_bytes=version.size_bytes,
            )
        )

    async def get(self, version_id: UUID) -> DocumentVersion | None:
        model = await self._session.get(DocumentVersionModel, version_id)
        return self._to_domain(model) if model else None

    async def get_version(self, document_id: UUID, version_number: int) -> DocumentVersion | None:
        model = await self._session.scalar(
            select(DocumentVersionModel).where(
                DocumentVersionModel.document_id == document_id,
                DocumentVersionModel.version_number == version_number,
            )
        )
        return self._to_domain(model) if model else None

    async def list_for_document(self, document_id: UUID) -> list[DocumentVersion]:
        models = await self._session.scalars(
            select(DocumentVersionModel)
            .where(DocumentVersionModel.document_id == document_id)
            .order_by(DocumentVersionModel.version_number)
        )
        return [self._to_domain(model) for model in models]

    async def delete(self, version_id: UUID) -> bool:
        result = await self._session.execute(
            delete(DocumentVersionModel).where(DocumentVersionModel.id == version_id)
        )
        return bool(result.rowcount)

    @staticmethod
    def _to_domain(model: DocumentVersionModel) -> DocumentVersion:
        return DocumentVersion(
            model.id,
            model.document_id,
            model.version_number,
            model.source_checksum,
            model.created_at,
            model.storage_key,
            model.content_type,
            model.file_name,
            model.size_bytes,
        )


class SqlAlchemyDocumentChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, chunk: DocumentChunk) -> None:
        self._session.add(
            DocumentChunkModel(
                id=chunk.id,
                document_version_id=chunk.document_version_id,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                search_record_id=chunk.search_record_id,
                created_at=chunk.created_at,
            )
        )

    async def get(self, chunk_id: UUID) -> DocumentChunk | None:
        model = await self._session.get(DocumentChunkModel, chunk_id)
        return self._to_domain(model) if model else None

    async def list_for_version(
        self, version_id: UUID, *, offset: int = 0, limit: int = 100
    ) -> list[DocumentChunk]:
        models = await self._session.scalars(
            select(DocumentChunkModel)
            .where(DocumentChunkModel.document_version_id == version_id)
            .order_by(DocumentChunkModel.chunk_index)
            .offset(offset)
            .limit(limit)
        )
        return [self._to_domain(model) for model in models]

    async def delete(self, chunk_id: UUID) -> bool:
        result = await self._session.execute(
            delete(DocumentChunkModel).where(DocumentChunkModel.id == chunk_id)
        )
        return bool(result.rowcount)

    @staticmethod
    def _to_domain(model: DocumentChunkModel) -> DocumentChunk:
        return DocumentChunk(
            model.id,
            model.document_version_id,
            model.chunk_index,
            model.content,
            model.search_record_id,
            model.created_at,
        )


class SqlAlchemyDocumentProcessingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id_for_update(self, processing_id: UUID) -> DocumentProcessing | None:
        model = await self._session.scalar(
            select(DocumentProcessingModel)
            .where(DocumentProcessingModel.id == processing_id)
            .with_for_update()
        )
        return self._to_domain(model) if model else None

    async def get(
        self, document_version_id: UUID, processing_revision: str
    ) -> DocumentProcessing | None:
        model = await self._session.scalar(
            select(DocumentProcessingModel).where(
                DocumentProcessingModel.document_version_id == document_version_id,
                DocumentProcessingModel.processing_revision == processing_revision,
            )
        )
        return self._to_domain(model) if model else None

    async def get_for_update(
        self, document_version_id: UUID, processing_revision: str
    ) -> DocumentProcessing | None:
        model = await self._session.scalar(
            select(DocumentProcessingModel)
            .where(
                DocumentProcessingModel.document_version_id == document_version_id,
                DocumentProcessingModel.processing_revision == processing_revision,
            )
            .with_for_update()
        )
        return self._to_domain(model) if model else None

    async def add(self, processing: DocumentProcessing) -> None:
        self._session.add(self._to_model(processing))

    async def update(self, processing: DocumentProcessing) -> None:
        model = await self._session.get(DocumentProcessingModel, processing.id)
        if model is None:
            raise LookupError(f"Processing record {processing.id} does not exist")
        if model.revision != processing.revision - 1:
            raise ConcurrentModification(f"Processing record {processing.id} has changed")
        model.status = processing.status.value
        model.attempt_count = processing.attempt_count
        model.artifact_key = processing.artifact_key
        model.chunk_count = processing.chunk_count
        model.failure_code = processing.failure_code
        model.started_at = processing.started_at
        model.completed_at = processing.completed_at
        model.lease_expires_at = processing.lease_expires_at
        model.updated_at = processing.updated_at

    @staticmethod
    def _to_model(processing: DocumentProcessing) -> DocumentProcessingModel:
        return DocumentProcessingModel(
            id=processing.id,
            document_version_id=processing.document_version_id,
            processing_revision=processing.processing_revision,
            status=processing.status.value,
            attempt_count=processing.attempt_count,
            artifact_key=processing.artifact_key,
            chunk_count=processing.chunk_count,
            failure_code=processing.failure_code,
            started_at=processing.started_at,
            completed_at=processing.completed_at,
            lease_expires_at=processing.lease_expires_at,
            updated_at=processing.updated_at,
            revision=processing.revision,
        )

    @staticmethod
    def _to_domain(model: DocumentProcessingModel) -> DocumentProcessing:
        return DocumentProcessing(
            id=model.id,
            document_version_id=model.document_version_id,
            processing_revision=model.processing_revision,
            status=ProcessingStatus(model.status),
            attempt_count=model.attempt_count,
            artifact_key=model.artifact_key,
            chunk_count=model.chunk_count,
            failure_code=model.failure_code,
            started_at=model.started_at,
            completed_at=model.completed_at,
            lease_expires_at=model.lease_expires_at,
            updated_at=model.updated_at,
            revision=model.revision,
        )


class SqlAlchemyDocumentIndexingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_for_update(
        self,
        document_version_id: UUID,
        processing_revision: str,
        model_identifier: str,
        model_revision: str,
    ) -> DocumentIndexing | None:
        model = await self._session.scalar(
            select(DocumentIndexingModel)
            .where(
                DocumentIndexingModel.document_version_id == document_version_id,
                DocumentIndexingModel.processing_revision == processing_revision,
                DocumentIndexingModel.model_identifier == model_identifier,
                DocumentIndexingModel.model_revision == model_revision,
            )
            .with_for_update()
        )
        return self._to_domain(model) if model else None

    async def add(self, indexing: DocumentIndexing) -> None:
        self._session.add(self._to_model(indexing))

    async def update(self, indexing: DocumentIndexing) -> None:
        model = await self._session.get(DocumentIndexingModel, indexing.id)
        if model is None:
            raise LookupError(f"Indexing record {indexing.id} does not exist")
        if model.revision != indexing.revision - 1:
            raise ConcurrentModification(f"Indexing record {indexing.id} has changed")
        model.status = indexing.status.value
        model.attempt_count = indexing.attempt_count
        model.indexed_chunk_count = indexing.indexed_chunk_count
        model.failed_chunk_count = indexing.failed_chunk_count
        model.failure_code = indexing.failure_code
        model.started_at = indexing.started_at
        model.completed_at = indexing.completed_at
        model.lease_expires_at = indexing.lease_expires_at
        model.updated_at = indexing.updated_at

    @staticmethod
    def _to_model(value: DocumentIndexing) -> DocumentIndexingModel:
        return DocumentIndexingModel(
            id=value.id,
            document_version_id=value.document_version_id,
            processing_revision=value.processing_revision,
            model_identifier=value.model_identifier,
            model_revision=value.model_revision,
            index_name=value.index_name,
            status=value.status.value,
            attempt_count=value.attempt_count,
            indexed_chunk_count=value.indexed_chunk_count,
            failed_chunk_count=value.failed_chunk_count,
            failure_code=value.failure_code,
            started_at=value.started_at,
            completed_at=value.completed_at,
            lease_expires_at=value.lease_expires_at,
            updated_at=value.updated_at,
            revision=value.revision,
        )

    @staticmethod
    def _to_domain(model: DocumentIndexingModel) -> DocumentIndexing:
        return DocumentIndexing(
            id=model.id,
            document_version_id=model.document_version_id,
            processing_revision=model.processing_revision,
            model_identifier=model.model_identifier,
            model_revision=model.model_revision,
            index_name=model.index_name,
            status=IndexingStatus(model.status),
            attempt_count=model.attempt_count,
            indexed_chunk_count=model.indexed_chunk_count,
            failed_chunk_count=model.failed_chunk_count,
            failure_code=model.failure_code,
            started_at=model.started_at,
            completed_at=model.completed_at,
            lease_expires_at=model.lease_expires_at,
            updated_at=model.updated_at,
            revision=model.revision,
        )


class SqlAlchemyConversationRepository:
    """Map conversation records and serialize appends under a conversation row lock."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, conversation: Conversation) -> None:
        self._session.add(ConversationModel(**asdict(conversation)))

    async def get(
        self, tenant_id: UUID, conversation_id: UUID, *, for_update: bool = False
    ) -> Conversation | None:
        statement = select(ConversationModel).where(
            ConversationModel.id == conversation_id, ConversationModel.tenant_id == tenant_id
        )
        if for_update:
            statement = statement.with_for_update()
        model = await self._session.scalar(statement)
        return self._conversation(model) if model else None

    async def list_for_tenant(self, tenant_id: UUID, offset: int, limit: int) -> list[Conversation]:
        models = await self._session.scalars(
            select(ConversationModel)
            .where(ConversationModel.tenant_id == tenant_id)
            .order_by(ConversationModel.updated_at.desc(), ConversationModel.id)
            .offset(offset)
            .limit(limit)
        )
        return [self._conversation(model) for model in models]

    async def messages(self, conversation_id: UUID, limit: int | None = None) -> list[Message]:
        statement = select(MessageModel).where(MessageModel.conversation_id == conversation_id)
        if limit is None:
            statement = statement.order_by(MessageModel.created_at, MessageModel.id)
        else:
            statement = statement.order_by(
                MessageModel.created_at.desc(), MessageModel.id.desc()
            ).limit(limit)
        models = list(await self._session.scalars(statement))
        if limit is not None:
            models.reverse()
        return [self._message(model) for model in models]

    async def list_messages(self, conversation_id: UUID, offset: int, limit: int) -> list[Message]:
        models = await self._session.scalars(
            select(MessageModel)
            .where(MessageModel.conversation_id == conversation_id)
            .order_by(MessageModel.created_at, MessageModel.id)
            .offset(offset)
            .limit(limit)
        )
        return [self._message(model) for model in models]

    async def append(self, message: Message, *, expected_last_id: UUID | None) -> bool:
        # The caller first locks the tenant scoped conversation in this transaction.
        last = await self.messages(message.conversation_id, 1)
        if (last[-1].id if last else None) != expected_last_id:
            return False
        self._session.add(
            MessageModel(
                id=message.id,
                conversation_id=message.conversation_id,
                role=message.role.value,
                content=message.content,
                citations=[asdict(c) for c in message.citations],
                created_at=message.created_at,
            )
        )
        model = await self._session.get(ConversationModel, message.conversation_id)
        if model is None:
            raise LookupError("Conversation does not exist")
        model.updated_at = message.created_at
        return True

    @staticmethod
    def _conversation(model: ConversationModel) -> Conversation:
        return Conversation(
            model.id, model.tenant_id, model.title, model.created_at, model.updated_at
        )

    @staticmethod
    def _message(model: MessageModel) -> Message:
        return Message(
            model.id,
            model.conversation_id,
            MessageRole(model.role),
            model.content,
            tuple(Citation(**c) for c in model.citations),
            model.created_at,
        )


@dataclass(frozen=True)
class RepositorySet:
    conversations: SqlAlchemyConversationRepository
    tenants: SqlAlchemyTenantRepository
    documents: SqlAlchemyDocumentRepository
    versions: SqlAlchemyDocumentVersionRepository
    chunks: SqlAlchemyDocumentChunkRepository
    processings: SqlAlchemyDocumentProcessingRepository
    indexings: SqlAlchemyDocumentIndexingRepository


class SqlAlchemyRepositoryFactory:
    """Create repositories bound to one shared SQLAlchemy session."""

    def __call__(self, session: AsyncSession) -> RepositorySet:
        return RepositorySet(
            conversations=SqlAlchemyConversationRepository(session),
            tenants=SqlAlchemyTenantRepository(session),
            documents=SqlAlchemyDocumentRepository(session),
            versions=SqlAlchemyDocumentVersionRepository(session),
            chunks=SqlAlchemyDocumentChunkRepository(session),
            processings=SqlAlchemyDocumentProcessingRepository(session),
            indexings=SqlAlchemyDocumentIndexingRepository(session),
        )
