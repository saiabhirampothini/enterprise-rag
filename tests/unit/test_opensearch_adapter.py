"""OpenSearch adapter tests with a transport-free fake client."""

import pytest

from enterprise_rag.application.ports import IndexedChunk
from enterprise_rag.infrastructure.search.opensearch import (
    IndexMappingMismatch,
    OpenSearchVectorIndex,
)


class FakeIndices:
    def __init__(self, exists: bool = False, dimension: int = 384) -> None:
        self.exists_value = exists
        self.dimension = dimension
        self.created: dict[str, object] | None = None

    def exists(self, *, index: str) -> bool:
        return self.exists_value

    def create(self, *, index: str, body: dict[str, object]) -> None:
        self.created = body
        self.exists_value = True

    def get_mapping(self, *, index: str) -> dict[str, object]:
        return {
            index: {
                "mappings": {
                    "properties": {
                        "is_active": {"type": "boolean"},
                        "source_metadata": {"type": "object", "dynamic": "false"},
                        "embedding": {"type": "knn_vector", "dimension": self.dimension},
                    }
                }
            }
        }

    def refresh(self, *, index: str) -> dict[str, object]:
        return {"_shards": {"successful": 1}}


class FakeClient:
    def __init__(self, *, exists: bool = False, dimension: int = 384) -> None:
        self.indices = FakeIndices(exists, dimension)
        self.bulk_body: list[dict[str, object]] | None = None
        self.search_body: dict[str, object] | None = None
        self.update_bodies: list[dict[str, object]] = []

    def bulk(self, *, body: list[dict[str, object]], refresh: bool = False) -> dict[str, object]:
        self.bulk_body = body
        return {
            "errors": True,
            "items": [
                {"index": {"status": 201}},
                {"index": {"status": 429, "error": "busy"}},
            ],
        }

    def search(self, *, index: str, body: dict[str, object]) -> dict[str, object]:
        self.search_body = body
        return {"hits": {"hits": []}}

    def update_by_query(
        self, *, index: str, body: dict[str, object], conflicts: str, refresh: bool
    ) -> dict[str, object]:
        self.update_bodies.append(body)
        return {"updated": 1}


def chunk(chunk_id: str) -> IndexedChunk:
    return IndexedChunk(
        chunk_id=chunk_id,
        chunk_index=0,
        tenant_id="tenant-a",
        document_id="doc-a",
        document_version_id="version-a",
        text="text",
        embedding=(0.1, 0.2, 0.3),
        source_metadata={"page_number": 4},
        embedding_model="model",
        embedding_model_revision="revision",
        processing_revision="processing-v1",
    )


@pytest.mark.asyncio
async def test_provisioning_sets_dimension_hnsw_and_rejects_mismatch() -> None:
    client = FakeClient()
    index = OpenSearchVectorIndex(client, "tenant-shared-v1")
    await index.ensure_index(384)
    assert client.indices.created is not None
    mapping = client.indices.created["mappings"]["properties"]
    assert mapping["embedding"]["dimension"] == 384
    assert mapping["embedding"]["method"]["space_type"] == "cosinesimil"
    assert mapping["embedding"]["method"]["parameters"] == {"m": 16, "ef_construction": 128}
    assert mapping["source_metadata"]["dynamic"] is False

    with pytest.raises(IndexMappingMismatch, match="dimension"):
        await OpenSearchVectorIndex(
            FakeClient(exists=True, dimension=768), "tenant-shared-v1"
        ).ensure_index(384)


@pytest.mark.asyncio
async def test_concurrent_index_creation_checks_existing_mapping() -> None:
    class AlreadyExists(Exception):
        info = {"error": {"type": "resource_already_exists_exception"}}

    class ConcurrentIndices(FakeIndices):
        def create(self, *, index: str, body: dict[str, object]) -> None:
            self.exists_value = True
            raise AlreadyExists()

    client = FakeClient()
    client.indices = ConcurrentIndices()
    await OpenSearchVectorIndex(client, "shared").ensure_index(384)


@pytest.mark.asyncio
async def test_bulk_inspects_each_response_and_uses_deterministic_ids() -> None:
    client = FakeClient()
    index = OpenSearchVectorIndex(client, "tenant-shared-v1")
    result = await index.bulk_index([chunk("chunk-a"), chunk("chunk-b")])
    assert result.indexed_ids == ("chunk-a:processing-v1",)
    assert len(result.failures) == 1
    assert result.failures[0].retryable is True
    assert client.bulk_body is not None
    assert client.bulk_body[0]["index"]["_id"] == "chunk-a:processing-v1"


@pytest.mark.asyncio
async def test_vector_search_always_filters_by_tenant() -> None:
    client = FakeClient()
    await OpenSearchVectorIndex(client, "tenant-shared-v1").search(
        (0.1, 0.2), tenant_id="tenant-a", limit=5
    )
    assert client.search_body is not None
    filters = client.search_body["query"]["knn"]["embedding"]["filter"]["bool"]["filter"]
    assert {"term": {"tenant_id": "tenant-a"}} in filters
    assert {"term": {"is_active": True}} in filters


@pytest.mark.asyncio
async def test_activation_scopes_updates_to_tenant_and_document() -> None:
    client = FakeClient()
    index = OpenSearchVectorIndex(client, "tenant-shared-v1")
    await index.activate_document_version(
        tenant_id="tenant-a", document_id="doc-a", document_version_id="version-a"
    )
    assert len(client.update_bodies) == 1
    filters = client.update_bodies[0]["query"]["bool"]["filter"]
    assert {"term": {"tenant_id": "tenant-a"}} in filters
    assert {"term": {"document_id": "doc-a"}} in filters
    script = client.update_bodies[0]["script"]
    assert (
        script["source"]
        == "ctx._source.is_active = ctx._source.document_version_id == params.version_id"
    )
    assert script["params"] == {"version_id": "version-a"}
