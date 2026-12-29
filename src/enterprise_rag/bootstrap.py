"""FastAPI application factory and explicit process lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from inspect import isawaitable

from fastapi import FastAPI

from enterprise_rag.api.errors import register_exception_handlers
from enterprise_rag.api.rag import rag_router
from enterprise_rag.api.retrieval import retrieval_router
from enterprise_rag.api.routes import router
from enterprise_rag.container import (
    Container,
    configure_container,
    initialize_resources,
    shutdown_resources,
)

API_RESOURCES = ("logging", "database_engine", "s3_client", "sqs_client")
RETRIEVAL_RESOURCES = ("embedding_model_resource", "opensearch_client")


def create_app(container: Container | None = None) -> FastAPI:
    """Create an independently configured FastAPI application."""
    app_container = container or Container()
    settings = configure_container(app_container)
    retrieval_resources = RETRIEVAL_RESOURCES if settings.retrieval_enabled else ()
    if settings.retrieval_enabled and settings.reranking_strategy == "cross_encoder":
        retrieval_resources += ("cross_encoder_model",)
    if settings.rag_enabled:
        if settings.rag_reranking_enabled and "cross_encoder_model" not in retrieval_resources:
            retrieval_resources += ("cross_encoder_model",)
        retrieval_resources += ("ollama_client",)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        try:
            await initialize_resources(app_container, API_RESOURCES)
            await initialize_resources(app_container, retrieval_resources)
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
            if settings.retrieval_enabled:
                index = app_container.vector_index()
                if isawaitable(index):
                    index = await index
                await index.ensure_index(app_container.embedding_provider().dimension)
                service = app_container.retrieval_service()
                application.state.retrieval_service = (
                    await service if isawaitable(service) else service
                )
                application.state.tenant_context_resolver = app_container.tenant_context_resolver()
                application.state.retrieval_default_candidates = (
                    settings.retrieval_default_candidates
                )
            if settings.rag_enabled:
                rag = app_container.rag_service()
                conversations = app_container.conversation_service()
                application.state.rag_service = await rag if isawaitable(rag) else rag
                application.state.conversation_service = (
                    await conversations if isawaitable(conversations) else conversations
                )
                application.state.rag_default_top_k = settings.rag_default_top_k
            application.state.ready = True
            yield
        finally:
            application.state.ready = False
            await shutdown_resources(app_container, retrieval_resources)
            await shutdown_resources(app_container, API_RESOURCES)

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.include_router(router)
    app.include_router(retrieval_router)
    app.include_router(rag_router)
    register_exception_handlers(app)
    app.state.ready = False
    app.state.container = app_container
    return app
