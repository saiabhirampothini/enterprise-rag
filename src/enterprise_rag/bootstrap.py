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
    app_container.config.from_dict(settings.model_dump())

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        app_container.init_resources()
        application.state.ready = True
        try:
            yield
        finally:
            application.state.ready = False
            app_container.shutdown_resources()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.include_router(router)
    register_exception_handlers(app)
    app.state.ready = False
    app.state.container = app_container
    return app
