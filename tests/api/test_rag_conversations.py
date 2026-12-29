from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from enterprise_rag.api.errors import register_exception_handlers
from enterprise_rag.api.rag import rag_router
from enterprise_rag.application.conversations import ConversationService
from enterprise_rag.application.rag import ContextBuilder, RagService
from enterprise_rag.application.rag_ports import Generation, LLMUnavailable
from enterprise_rag.application.retrieval import ReciprocalRankFusion, RetrievalService
from enterprise_rag.domain.documents import Tenant
from enterprise_rag.domain.retrieval import RetrievalChunk, RetrievalHit
from enterprise_rag.infrastructure.auth.tenant_token import LocalTenantHeaderResolver
from enterprise_rag.infrastructure.database.models import Base
from enterprise_rag.infrastructure.database.repositories import SqlAlchemyRepositoryFactory
from enterprise_rag.infrastructure.database.unit_of_work import SqlAlchemyUnitOfWork


class Embeddings:
    dimension = 2
    model_identifier = "model"
    model_revision = "revision"
    max_tokens = 512

    def embed(self, text):
        return (1.0, 0.0)


class Search:
    async def vector_search(self, vector, filters, limit):
        return self.results(filters)

    async def keyword_search(self, query, filters, limit):
        return self.results(filters)

    def results(self, filters):
        if filters.tenant_id != UUID(int=1):
            return []
        chunk = RetrievalChunk(
            "chunk",
            "doc",
            "version",
            "Leave is 20 days.",
            {"file_name": "policy.txt"},
            "model",
            "revision",
            "proc",
        )
        return [RetrievalHit(chunk, 1, "bm25")]


class LLM:
    fail = False

    async def generate(self, messages):
        if self.fail:
            raise LLMUnavailable()
        return Generation("Leave is 20 days [1].", "test", 10, 5)


@pytest.mark.asyncio
async def test_conversation_api_persistence_ownership_and_failure(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'rag.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    def uow():
        return SqlAlchemyUnitOfWork(sessions, SqlAlchemyRepositoryFactory())

    async def async_uow():
        return uow()

    async with uow() as transaction:
        for number in (1, 2):
            tenant = Tenant.create(f"Tenant {number}", f"tenant-{number}")
            tenant.id = UUID(int=number)
            await transaction.tenants.add(tenant)
        await transaction.commit()

    llm = LLM()
    retrieval = RetrievalService(
        Search(), Embeddings(), ReciprocalRankFusion(60), None, max_candidates=100, max_top_k=20
    )
    rag = RagService(
        retrieval,
        llm,
        ContextBuilder(8192, 512, 2048),
        vector_k=30,
        keyword_k=30,
        fusion_k=20,
        rerank_default=False,
        rerank_fallback=False,
    )
    app = FastAPI()
    app.include_router(rag_router)
    register_exception_handlers(app)
    app.state.rag_service = rag
    app.state.conversation_service = ConversationService(async_uow, rag, 12)
    app.state.tenant_context_resolver = LocalTenantHeaderResolver()
    app.state.rag_default_top_k = 5
    a, b = ({"X-Tenant-ID": str(UUID(int=n))} for n in (1, 2))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.post("/rag/query", json={"query": "leave"})).status_code == 401
            assert (
                await client.post("/rag/query", headers=a, json={"query": " "})
            ).status_code == 422
            direct = await client.post("/rag/query", headers=a, json={"query": "leave"})
            assert direct.status_code == 200
            assert direct.json()["citations"][0]["filename"] == "policy.txt"
            empty = await client.post("/rag/query", headers=b, json={"query": "leave"})
            assert empty.json()["citations"] == []
            created = await client.post("/conversations", headers=a, json={"title": "Leave"})
            assert created.status_code == 201
            cid = created.json()["id"]
            assert (await client.get("/conversations", headers=b)).json() == []
            assert (
                await client.get(f"/conversations/{cid}/messages", headers=b)
            ).status_code == 404
            assert (
                await client.post(
                    f"/conversations/{cid}/messages", headers=b, json={"query": "leave"}
                )
            ).status_code == 404
            turn = await client.post(
                f"/conversations/{cid}/messages", headers=a, json={"query": "leave"}
            )
            assert turn.status_code == 200
            history = (await client.get(f"/conversations/{cid}/messages", headers=a)).json()
            assert [m["role"] for m in history] == ["user", "assistant"]
            assert history[1]["citations"][0]["reference"] == 1
            page = await client.get(f"/conversations/{cid}/messages?offset=1&limit=1", headers=a)
            assert [m["role"] for m in page.json()] == ["assistant"]
            llm.fail = True
            failed = await client.post(
                f"/conversations/{cid}/messages", headers=a, json={"query": "again"}
            )
            assert failed.status_code == 503
            history = (await client.get(f"/conversations/{cid}/messages", headers=a)).json()
            assert [m["role"] for m in history] == ["user", "assistant", "user"]
    finally:
        await engine.dispose()
