import base64
import hashlib
import hmac
import json
import time
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from enterprise_rag.api.errors import register_exception_handlers
from enterprise_rag.api.retrieval import retrieval_router
from enterprise_rag.application.retrieval import RetrievalUnavailable
from enterprise_rag.domain.retrieval import RetrievalChunk, RetrievalHit
from enterprise_rag.infrastructure.auth.tenant_token import SignedTenantTokenResolver

SECRET = "test-secret-with-at-least-32-bytes"


def token(tenant: UUID, *, secret: str = SECRET, expires: int | None = None) -> str:
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    header = encode({"alg": "HS256", "typ": "JWT"})
    payload = encode(
        {
            "tenant_id": str(tenant),
            "iss": "issuer",
            "aud": "audience",
            "exp": expires if expires is not None else int(time.time()) + 60,
        }
    )
    signature = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}." + base64.urlsafe_b64encode(signature).decode().rstrip("=")


class Service:
    def __init__(self):
        self.queries = []
        self.failure = False

    async def search(self, query, correlation_id):
        self.queries.append(query)
        if self.failure:
            raise RetrievalUnavailable()
        if query.filters.tenant_id == UUID(int=2):
            return []
        chunk = RetrievalChunk(
            "chunk", "doc", "ver", "text", {"page_number": 1}, "model", "rev", "p"
        )
        return [RetrievalHit(chunk, 0.5, "bm25")]


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(retrieval_router)
    register_exception_handlers(app)
    app.state.retrieval_service = Service()
    app.state.tenant_context_resolver = SignedTenantTokenResolver(SECRET, "issuer", "audience")
    app.state.retrieval_default_candidates = 30
    return TestClient(app), app.state.retrieval_service


def auth(tenant=None, **kwargs):
    tenant = tenant or UUID(int=1)
    return {"Authorization": f"Bearer {token(tenant, **kwargs)}"}


def test_success_and_tenant_isolation(client):
    http, service = client
    response = http.post("/retrieval/search", json={"query": "policy"}, headers=auth())
    assert response.status_code == 200
    assert response.json()["results"][0]["chunk_id"] == "chunk"
    assert service.queries[-1].filters.tenant_id == UUID(int=1)
    other = http.post("/retrieval/search", json={"query": "policy"}, headers=auth(UUID(int=2)))
    assert other.json()["results"] == []
    assert service.queries[-1].filters.tenant_id == UUID(int=2)


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer invalid"}, auth(secret="wrong-secret"), auth(expires=1)],
)
def test_invalid_credentials_fail_closed(client, headers):
    http, service = client
    assert http.post("/retrieval/search", json={"query": "x"}, headers=headers).status_code == 401
    assert service.queries == []


@pytest.mark.parametrize(
    "payload",
    [
        {"query": " "},
        {"query": "x", "search_mode": "bad"},
        {"query": "x", "top_k": 0},
        {"query": "x", "tenant_id": str(UUID(int=2))},
        {"query": "x", "document_ids": ["invalid"]},
    ],
)
def test_invalid_requests(client, payload):
    http, service = client
    assert http.post("/retrieval/search", json=payload, headers=auth()).status_code == 422
    assert service.queries == []


def test_dependency_failure(client):
    http, service = client
    service.failure = True
    response = http.post("/retrieval/search", json={"query": "x"}, headers=auth())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "retrieval_unavailable"
