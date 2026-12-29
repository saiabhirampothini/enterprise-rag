"""OpenSearch retrieval adapter using the existing M6 index and client."""

import asyncio
from typing import Any

from enterprise_rag.domain.retrieval import RetrievalChunk, RetrievalFilters, RetrievalHit


def build_filters(filters: RetrievalFilters) -> list[dict[str, object]]:
    clauses: list[dict[str, object]] = [{"term": {"tenant_id": str(filters.tenant_id)}}]
    if filters.current_version_only:
        clauses.append({"term": {"is_active": True}})
    for field, values in (
        ("document_id", filters.document_ids),
        ("document_version_id", filters.document_version_ids),
    ):
        if values:
            clauses.append({"terms": {field: [str(value) for value in values]}})
    for field, value in (
        ("processing_revision", filters.processing_revision),
        ("embedding_model", filters.embedding_model),
        ("embedding_model_revision", filters.embedding_model_revision),
    ):
        if value is not None:
            clauses.append({"term": {field: value}})
    return clauses


_SOURCE_FIELDS = [
    "chunk_id",
    "document_id",
    "document_version_id",
    "text",
    "source_metadata",
    "embedding_model",
    "embedding_model_revision",
    "processing_revision",
]


class OpenSearchRetrievalAdapter:
    def __init__(self, client: Any, index_name: str) -> None:
        self._client = client
        self._index_name = index_name

    async def _search(self, body: dict[str, object], score_type: str) -> list[RetrievalHit]:
        response = await asyncio.to_thread(self._client.search, index=self._index_name, body=body)
        if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
            raise RuntimeError("OpenSearch returned incomplete search results")
        hits = []
        for item in response["hits"]["hits"]:
            source = item["_source"]
            chunk = RetrievalChunk(
                chunk_id=source["chunk_id"],
                document_id=source["document_id"],
                document_version_id=source["document_version_id"],
                text=source["text"],
                source_metadata=source.get("source_metadata") or {},
                embedding_model=source["embedding_model"],
                embedding_model_revision=source["embedding_model_revision"],
                processing_revision=source["processing_revision"],
            )
            hits.append(RetrievalHit(chunk, float(item["_score"]), score_type))
        return hits

    async def vector_search(
        self, vector: tuple[float, ...], filters: RetrievalFilters, limit: int
    ) -> list[RetrievalHit]:
        body = {
            "size": limit,
            "_source": _SOURCE_FIELDS,
            "query": {
                "knn": {
                    "embedding": {
                        "vector": list(vector),
                        "k": limit,
                        "filter": {"bool": {"filter": build_filters(filters)}},
                    }
                }
            },
        }
        return await self._search(body, "vector")

    async def keyword_search(
        self, query: str, filters: RetrievalFilters, limit: int
    ) -> list[RetrievalHit]:
        body = {
            "size": limit,
            "_source": _SOURCE_FIELDS,
            "query": {
                "bool": {
                    "must": [{"match": {"text": {"query": query}}}],
                    "filter": build_filters(filters),
                }
            },
        }
        return await self._search(body, "bm25")
