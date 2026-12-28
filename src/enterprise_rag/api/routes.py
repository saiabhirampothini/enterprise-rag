"""Thin HTTP adapters for document management use cases."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, File, Form, Header, Query, Request, Response, UploadFile, status

from enterprise_rag.api.schemas import (
    DocumentCreateRequest,
    DocumentListResponse,
    DocumentPatchRequest,
    DocumentResponse,
    DocumentVersionCreateRequest,
    DocumentVersionResponse,
    TenantCreateRequest,
    TenantResponse,
)
from enterprise_rag.application.commands import (
    CreateDocumentVersionCommand,
    CreateTenantCommand,
    RegisterDocumentCommand,
    UpdateDocumentMetadataCommand,
)
from enterprise_rag.application.documents import DocumentManagementService
from enterprise_rag.application.uploads import DocumentUploadService

router = APIRouter()


def _service(request: Request) -> DocumentManagementService:
    return cast(DocumentManagementService, request.app.state.document_management_service)


def _upload_service(request: Request) -> DocumentUploadService:
    return cast(DocumentUploadService, request.app.state.document_upload_service)


@router.get("/health")
def health() -> dict[str, str]:
    """Report that the process can respond to HTTP requests."""
    return {"status": "ok"}


@router.get("/ready")
async def readiness(request: Request, response: Response) -> dict[str, str]:
    """Report whether startup completed and the database is responding."""
    ready = getattr(request.app.state, "ready", False)
    if ready:
        ready = await request.app.state.readiness_service.is_ready()
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready"}


@router.post(
    "/tenants",
    response_model=TenantResponse,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "Tenant slug already exists"}},
)
async def create_tenant(payload: TenantCreateRequest, request: Request) -> TenantResponse:
    tenant = await _service(request).create_tenant(CreateTenantCommand(payload.name, payload.slug))
    return TenantResponse(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug.value,
        created_at=tenant.created_at,
    )


@router.get(
    "/tenants/{tenant_id}",
    response_model=TenantResponse,
    responses={404: {"description": "Tenant not found"}},
)
async def get_tenant(tenant_id: UUID, request: Request) -> TenantResponse:
    tenant = await _service(request).get_tenant(tenant_id)
    return TenantResponse(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug.value,
        created_at=tenant.created_at,
    )


@router.post(
    "/tenants/{tenant_id}/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "Tenant not found"},
        409: {"description": "Duplicate document"},
    },
)
async def register_document(
    tenant_id: UUID,
    payload: DocumentCreateRequest,
    request: Request,
) -> DocumentResponse:
    document = await _service(request).register_document(
        RegisterDocumentCommand(
            tenant_id=tenant_id,
            external_id=payload.external_id,
            title=payload.title,
            source_uri=payload.source_uri,
        )
    )
    return DocumentResponse.model_validate(document)


@router.get(
    "/tenants/{tenant_id}/documents",
    response_model=DocumentListResponse,
    responses={404: {"description": "Tenant not found"}},
)
async def list_documents(
    tenant_id: UUID,
    request: Request,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
) -> DocumentListResponse:
    page = await _service(request).list_documents(tenant_id, offset=offset, limit=limit)
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(document) for document in page.items],
        offset=page.offset,
        limit=page.limit,
    )


@router.get(
    "/documents/{document_id}",
    response_model=DocumentResponse,
    responses={404: {"description": "Document not found for tenant"}},
)
async def get_document(
    document_id: UUID,
    request: Request,
    tenant_id: UUID,
) -> DocumentResponse:
    document = await _service(request).get_document(document_id, tenant_id)
    return DocumentResponse.model_validate(document)


@router.patch(
    "/documents/{document_id}",
    response_model=DocumentResponse,
    responses={
        404: {"description": "Document not found for tenant"},
        409: {"description": "Revision conflict"},
    },
)
async def update_document(
    document_id: UUID,
    payload: DocumentPatchRequest,
    request: Request,
    tenant_id: UUID,
) -> DocumentResponse:
    document = await _service(request).update_document_metadata(
        UpdateDocumentMetadataCommand(
            document_id=document_id,
            tenant_id=tenant_id,
            expected_revision=payload.expected_revision,
            title=payload.title,
            source_uri=payload.source_uri,
        )
    )
    return DocumentResponse.model_validate(document)


@router.post(
    "/documents/{document_id}/versions",
    response_model=DocumentVersionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "Document not found for tenant"},
        409: {"description": "Duplicate version"},
    },
)
async def create_document_version(
    document_id: UUID,
    payload: DocumentVersionCreateRequest,
    request: Request,
    tenant_id: UUID,
) -> DocumentVersionResponse:
    version = await _service(request).create_document_version(
        CreateDocumentVersionCommand(
            document_id=document_id,
            tenant_id=tenant_id,
            version_number=payload.version_number,
            source_checksum=payload.source_checksum,
        )
    )
    return DocumentVersionResponse.model_validate(version)


@router.post(
    "/documents/{document_id}/versions/upload",
    response_model=DocumentVersionResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"description": "Document not found for tenant"},
        409: {"description": "Duplicate version"},
        413: {"description": "Uploaded file exceeds configured size"},
        415: {"description": "Uploaded file type is not allowed"},
        503: {"description": "Storage or message dispatch unavailable"},
    },
)
async def upload_document_version(
    document_id: UUID,
    request: Request,
    tenant_id: UUID,
    file: Annotated[UploadFile, File()],
    version_number: int = Form(ge=1),
    correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
) -> DocumentVersionResponse:
    version = await _upload_service(request).upload(
        document_id=document_id,
        tenant_id=tenant_id,
        version_number=version_number,
        filename=file.filename or "document",
        content_type=file.content_type or "application/octet-stream",
        content=file.file,
        correlation_id=correlation_id,
    )
    return DocumentVersionResponse.model_validate(version)


@router.get(
    "/documents/{document_id}/versions",
    response_model=list[DocumentVersionResponse],
    responses={404: {"description": "Document not found for tenant"}},
)
async def get_document_versions(
    document_id: UUID,
    request: Request,
    tenant_id: UUID,
) -> list[DocumentVersionResponse]:
    versions = await _service(request).get_document_versions(document_id, tenant_id)
    return [DocumentVersionResponse.model_validate(version) for version in versions]
