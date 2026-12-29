"""Real OpenSearch vector index checks; set OPENSEARCH_ENDPOINT to enable."""

import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from enterprise_rag.application.ports import IndexedChunk
from enterprise_rag.infrastructure.search.opensearch import (
    IndexMappingMismatch,
    OpenSearchVectorIndex,
)

endpoint = os.getenv("OPENSEARCH_ENDPOINT")
pytestmark = pytest.mark.skipif(
    not endpoint, reason="Set OPENSEARCH_ENDPOINT for OpenSearch integration"
)


@pytest.mark.asyncio
async def test_opensearch_provision_bulk_tenant_filter_activation_and_delete() -> None:
    from opensearchpy import OpenSearch

    assert endpoint is not None
    parsed = urlparse(endpoint)
    client = OpenSearch(
        hosts=[
            {
                "host": parsed.hostname,
                "port": parsed.port or (443 if parsed.scheme == "https" else 80),
            }
        ],
        use_ssl=parsed.scheme == "https",
        verify_certs=False,
    )
    index_name = f"m6-integration-{uuid4().hex}"
    index = OpenSearchVectorIndex(client, index_name)
    try:
        await index.ensure_index(384)
        mapping = client.indices.get_mapping(index=index_name)[index_name]["mappings"]["properties"]
        assert mapping["embedding"]["dimension"] == 384
        assert mapping["embedding"]["method"]["space_type"] == "cosinesimil"
        assert mapping["source_metadata"]["dynamic"] == "false"
        with pytest.raises(IndexMappingMismatch):
            await index.ensure_index(768)

        query_vector = (1.0,) + (0.0,) * 383

        chunks = [
            IndexedChunk(
                chunk_id="m6-chunk-a",
                chunk_index=0,
                tenant_id="m6-tenant-a",
                document_id="m6-document-a",
                document_version_id="m6-version-a",
                text="Tenant A indexing integration check",
                embedding=query_vector,
                source_metadata={"content_type": "text/plain", "page_number": 1},
                embedding_model="m6-test-model",
                embedding_model_revision="m6-test-revision",
                processing_revision="m6-processing-v1",
            ),
            IndexedChunk(
                chunk_id="m6-chunk-b",
                chunk_index=0,
                tenant_id="m6-tenant-b",
                document_id="m6-document-b",
                document_version_id="m6-version-b",
                text="Tenant B must not leak into A search",
                embedding=(0.0, 1.0) + (0.0,) * 382,
                source_metadata={"content_type": "text/plain"},
                embedding_model="m6-test-model",
                embedding_model_revision="m6-test-revision",
                processing_revision="m6-processing-v1",
            ),
        ]
        result = await index.bulk_index(chunks)
        assert len(result.indexed_ids) == 2
        assert result.failures == ()
        await index.activate_document_version(
            tenant_id="m6-tenant-a",
            document_id="m6-document-a",
            document_version_id="m6-version-a",
        )
        await index.refresh()
        active_documents = client.search(
            index=index_name,
            body={
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"tenant_id": "m6-tenant-a"}},
                            {"term": {"is_active": True}},
                        ]
                    }
                }
            },
        )["hits"]["hits"]
        assert len(active_documents) == 1, active_documents

        tenant_a = await index.search(query_vector, tenant_id="m6-tenant-a", limit=1)
        tenant_b = await index.search(query_vector, tenant_id="m6-tenant-b", limit=1)
        assert len(tenant_a) == 1
        assert tenant_a[0].fields["tenant_id"] == "m6-tenant-a"
        assert tenant_b == []

        indexed_id = result.indexed_ids[0]
        assert await index.document_exists(indexed_id)
        assert await index.delete_documents(list(result.indexed_ids)) == 2
        await index.refresh()
        assert not await index.document_exists(indexed_id)
    finally:
        if client.indices.exists(index=index_name):
            client.indices.delete(index=index_name)
        client.close()
