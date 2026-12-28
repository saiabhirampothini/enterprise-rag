"""FastAPI application factory and explicit process lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from enterprise_rag.api.errors import register_exception_handlers
from enterprise_rag.api.routes import router
from enterprise_rag.container import Container


def create_app(container: Container | None = None) -> FastAPI:
    """Create an independently configured FastAPI application."""
    app_container = container or Container()
    settings = app_container.settings()
    config_values = settings.model_dump()
    config_values["database_url"] = (
        settings.database_url.get_secret_value() if settings.database_url else None
    )
    app_container.config.from_dict(config_values)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        try:
            await app_container.init_resources()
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
            await app_container.shutdown_resources()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.include_router(router)
    register_exception_handlers(app)
    app.state.ready = False
    app.state.container = app_container
    return app
