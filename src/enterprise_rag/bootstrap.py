"""FastAPI application factory and explicit process lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from enterprise_rag.api.errors import register_exception_handlers
from enterprise_rag.api.routes import router
from enterprise_rag.container import (
    Container,
    configure_container,
    initialize_resources,
    shutdown_resources,
)

API_RESOURCES = ("logging", "database_engine", "s3_client", "sqs_client")


def create_app(container: Container | None = None) -> FastAPI:
    """Create an independently configured FastAPI application."""
    app_container = container or Container()
    settings = configure_container(app_container)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        try:
            await initialize_resources(app_container, API_RESOURCES)
            readiness_service = await app_container.readiness_service()
            if not await readiness_service.is_ready():
                raise RuntimeError("Database connectivity check failed during startup")
            application.state.document_management_service = (
                app_container.document_management_service()
            )
            application.state.document_upload_service = (
                await app_container.document_upload_service()
            )
            application.state.readiness_service = readiness_service
            application.state.ready = True
            yield
        finally:
            application.state.ready = False
            await shutdown_resources(app_container, API_RESOURCES)

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.include_router(router)
    register_exception_handlers(app)
    app.state.ready = False
    app.state.container = app_container
    return app
