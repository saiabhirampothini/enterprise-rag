"""Centralized HTTP exception handling."""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from enterprise_rag.application.errors import (
    ConcurrentModification,
    DocumentNotFound,
    DomainError,
    DomainValidationError,
    DuplicateDocument,
    DuplicateDocumentVersion,
    DuplicateTenantSlug,
    MessagePublishFailure,
    ObjectNotFound,
    StorageFailure,
    TenantNotFound,
    UploadRejected,
)

logger = logging.getLogger(__name__)


async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log unexpected failures without exposing internal details to clients."""
    logger.exception("Unhandled request error", exc_info=exc, extra={"path": request.url.path})
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "internal_error", "message": "Internal server error"}},
    )


async def upload_error_handler(request: Request, exc: Exception) -> JSONResponse:
    del request
    if isinstance(exc, UploadRejected):
        code = 413 if "size" in str(exc) else 415
        error_code = "upload_too_large" if code == 413 else "unsupported_media_type"
        message = str(exc)
    elif isinstance(exc, ObjectNotFound):
        code, error_code, message = 404, "object_not_found", "Stored object not found"
    else:
        code, error_code, message = (
            503,
            "infrastructure_unavailable",
            "Storage or ingestion dispatch is temporarily unavailable",
        )
    return JSONResponse(
        status_code=code,
        content={"error": {"code": error_code, "message": message}},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register handlers shared by all API routes."""
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(UploadRejected, upload_error_handler)
    app.add_exception_handler(ObjectNotFound, upload_error_handler)
    app.add_exception_handler(StorageFailure, upload_error_handler)
    app.add_exception_handler(MessagePublishFailure, upload_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)


async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    del request
    if isinstance(exc, (TenantNotFound, DocumentNotFound)):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(
        exc,
        (DuplicateTenantSlug, DuplicateDocument, DuplicateDocumentVersion, ConcurrentModification),
    ):
        code = status.HTTP_409_CONFLICT
    elif isinstance(exc, DomainValidationError):
        code = status.HTTP_422_UNPROCESSABLE_CONTENT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return JSONResponse(
        status_code=code,
        content={"error": {"code": exc.code, "message": str(exc)}},
    )


async def request_validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    del request
    errors = [{"loc": error["loc"], "message": error["msg"]} for error in exc.errors()]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "error": {
                "code": "invalid_request",
                "message": "Request validation failed",
                "details": errors,
            }
        },
    )
