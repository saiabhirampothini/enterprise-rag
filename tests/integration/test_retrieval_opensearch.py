"""Retrieval against a disposable OpenSearch index."""

import os
from urllib.parse import urlparse
from uuid import UUID, uuid4

import pytest

from enterprise_rag.application.ports import IndexedChunk
from enterprise_rag.application.retrieval import ReciprocalRankFusion, RetrievalService
from enterprise_rag.domain.retrieval import RetrievalFilters, RetrievalQuery, SearchMode
from enterprise_rag.infrastructure.search.opensearch import OpenSearchVectorIndex
from enterprise_rag.infrastructure.search.retrieval import OpenSearchRetrievalAdapter

endpoint = os.getenv("OPENSEARCH_ENDPOINT")
pytestmark = pytest.mark.skipif(
    not endpoint, reason="Set OPENSEARCH_ENDPOINT for OpenSearch integration"
)


class Embeddings:
    dimension = 384
    model_identifier = "test-model"
    model_revision = "test-revision"
    max_tokens = 100

    def embed(self, text):
        return (1.0,) + (0.0,) * 383

    def embed_batch(self, texts):
        return [self.embed(text) for text in texts]


@pytest.mark.asyncio
async def test_vector_bm25_hybrid_and_tenant_metadata_filters():
    from opensearchpy import OpenSearch

    parsed = urlparse(endpoint or "")
    client = OpenSearch(hosts=[{"host": parsed.hostname, "port": parsed.port or 9200}])
    index_name = f"m7-test-{uuid4().hex}"
    index = OpenSearchVectorIndex(client, index_name)
    tenant_a, tenant_b = UUID(int=1), UUID(int=2)
    document_a, document_b = UUID(int=3), UUID(int=4)
    version_a, version_b, old_version = UUID(int=5), UUID(int=6), UUID(int=7)
    try:
        await index.ensure_index(384)
        chunks = [
            IndexedChunk(
                chunk_id=chunk_id,
                chunk_index=0,
                tenant_id=str(tenant),
                document_id=str(doc),
                document_version_id=str(version),
                text=text,
                embedding=Embeddings().embed(text),
                source_metadata={"page_number": 1},
                embedding_model="test-model",
                embedding_model_revision="test-revision",
                processing_revision="proc",
            )
            for chunk_id, tenant, doc, version, text in (
                ("a", tenant_a, document_a, version_a, "holiday policy benefits"),
                ("b", tenant_b, document_b, version_b, "holiday policy confidential"),
                ("old", tenant_a, document_a, old_version, "holiday policy old"),
            )
        ]
        assert len((await index.bulk_index(chunks)).indexed_ids) == 3
        await index.activate_document_version(
            tenant_id=str(tenant_a), document_id=str(document_a), document_version_id=str(version_a)
        )
        await index.activate_document_version(
            tenant_id=str(tenant_b), document_id=str(document_b), document_version_id=str(version_b)
        )
        service = RetrievalService(
            OpenSearchRetrievalAdapter(client, index_name),
            Embeddings(),
            ReciprocalRankFusion(60),
            None,
            max_candidates=100,
            max_top_k=10,
        )
        filters = RetrievalFilters(
            tenant_a,
            document_ids=(document_a,),
            document_version_ids=(version_a,),
            processing_revision="proc",
            embedding_model="test-model",
            embedding_model_revision="test-revision",
        )
        for mode in SearchMode:
            hits = await service.search(
                RetrievalQuery("holiday policy", mode, 5, 10, filters), "test"
            )
            assert [hit.chunk.chunk_id for hit in hits] == ["a"]
            assert (
                hits[0].score_type
                == {
                    SearchMode.VECTOR: "vector",
                    SearchMode.KEYWORD: "bm25",
                    SearchMode.HYBRID: "rrf",
                }[mode]
            )
            assert hits[0].chunk.source_metadata["page_number"] == 1
        current = RetrievalFilters(tenant_a)
        hits = await service.search(
            RetrievalQuery("holiday", SearchMode.KEYWORD, 5, 10, current), "test"
        )
        assert [hit.chunk.chunk_id for hit in hits] == ["a"]
        historical = RetrievalFilters(tenant_a, current_version_only=False)
        hits = await service.search(
            RetrievalQuery("holiday", SearchMode.KEYWORD, 5, 10, historical), "test"
        )
        assert {hit.chunk.chunk_id for hit in hits} == {"a", "old"}
    finally:
        client.indices.delete(index=index_name, ignore=[404])
        client.close()
