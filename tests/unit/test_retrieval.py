from dataclasses import replace
from uuid import UUID

import pytest

from enterprise_rag.application.retrieval import (
    InvalidRetrievalQuery,
    ReciprocalRankFusion,
    RetrievalService,
    RetrievalUnavailable,
)
from enterprise_rag.domain.retrieval import (
    RetrievalChunk,
    RetrievalFilters,
    RetrievalHit,
    RetrievalQuery,
    SearchMode,
)
from enterprise_rag.infrastructure.reranking.cross_encoder import CrossEncoderReranker
from enterprise_rag.infrastructure.search.retrieval import build_filters

TENANT = UUID(int=1)


def hit(name: str, score: float = 1.0) -> RetrievalHit:
    return RetrievalHit(
        RetrievalChunk(name, "doc", "version", name, {"page_number": 2}, "model", "rev", "proc"),
        score,
        "vector",
    )


class Embeddings:
    dimension = 2
    model_identifier = "model"
    model_revision = "rev"
    max_tokens = 10

    def __init__(self):
        self.calls = []

    def embed(self, text):
        self.calls.append(text)
        return (1.0, 0.0)

    def embed_batch(self, texts):
        return [self.embed(text) for text in texts]


class Search:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def vector_search(self, vector, filters, limit):
        self.calls.append(("vector", vector, filters, limit))
        if self.fail:
            raise TimeoutError
        return [hit("a"), hit("b")]

    async def keyword_search(self, query, filters, limit):
        self.calls.append(("keyword", query, filters, limit))
        if self.fail:
            raise TimeoutError
        return [hit("b"), hit("c")]


def service(search=None, embeddings=None, reranker=None):
    return RetrievalService(
        search or Search(),
        embeddings or Embeddings(),
        ReciprocalRankFusion(60),
        reranker,
        max_candidates=100,
        max_top_k=20,
    )


def query(mode=SearchMode.HYBRID, **kwargs):
    return replace(RetrievalQuery("policy", mode, 2, 5, RetrievalFilters(TENANT)), **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [SearchMode.VECTOR, SearchMode.KEYWORD, SearchMode.HYBRID])
async def test_modes_use_scoped_filters_and_compatible_embeddings(mode):
    search, embeddings = Search(), Embeddings()
    hits = await service(search, embeddings).search(query(mode), "test")
    assert len(hits) == 2
    assert {call[0] for call in search.calls} == (
        {"vector", "keyword"} if mode == SearchMode.HYBRID else {mode.value}
    )
    assert all(call[2].tenant_id == TENANT for call in search.calls)
    if mode != SearchMode.KEYWORD:
        assert embeddings.calls == ["policy"]
        assert search.calls[0][2].embedding_model == "model"
        assert search.calls[0][2].embedding_model_revision == "rev"
    else:
        assert embeddings.calls == []


def test_rrf_deduplicates_and_preserves_metadata():
    fused = ReciprocalRankFusion(60).fuse([[hit("a"), hit("b"), hit("b")], [hit("b"), hit("c")]], 5)
    assert [item.chunk.chunk_id for item in fused] == ["b", "a", "c"]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[0].score_type == "rrf"
    assert fused[0].chunk.source_metadata == {"page_number": 2}


@pytest.mark.asyncio
async def test_validation_and_failures():
    search = Search()
    retrieval = service(search)
    for invalid in (
        query(text="  "),
        query(top_k=0),
        query(candidate_k=1),
        query(candidate_k=101),
        query(filters=RetrievalFilters(TENANT, embedding_model="other")),
    ):
        with pytest.raises(InvalidRetrievalQuery):
            await retrieval.search(invalid, "test")
    search.fail = True
    with pytest.raises(RetrievalUnavailable):
        await retrieval.search(query(), "test")


def test_filter_construction():
    filters = RetrievalFilters(TENANT, (UUID(int=2),), (UUID(int=3),), "proc", "model", "rev", True)
    clauses = build_filters(filters)
    assert {"term": {"tenant_id": str(TENANT)}} in clauses
    assert {"term": {"is_active": True}} in clauses
    assert {"terms": {"document_id": [str(UUID(int=2))]}} in clauses
    assert {"terms": {"document_version_id": [str(UUID(int=3))]}} in clauses
    assert {"term": {"processing_revision": "proc"}} in clauses
    assert {"term": {"embedding_model": "model"}} in clauses
    assert {"term": {"embedding_model_revision": "rev"}} in clauses
    assert {"term": {"is_active": True}} not in build_filters(
        replace(filters, current_version_only=False)
    )


@pytest.mark.asyncio
async def test_reranker_only_sees_candidates_and_preserves_original_score():
    class Model:
        def predict(self, pairs, **kwargs):
            assert pairs == [("policy", "a"), ("policy", "b")]
            return [0.1, 0.9]

    reranker = CrossEncoderReranker(Model(), 2)
    hits = await service(reranker=reranker).search(query(SearchMode.VECTOR), "test")
    assert [item.chunk.chunk_id for item in hits] == ["b", "a"]
    assert hits[0].rerank_score == 0.9
    assert hits[0].score_type == "vector"


@pytest.mark.asyncio
async def test_empty_results_do_not_call_reranker():
    class Empty(Search):
        async def keyword_search(self, *args):
            return []

    class BrokenReranker:
        async def rerank(self, *args):
            raise AssertionError

    assert (
        await service(Empty(), reranker=BrokenReranker()).search(query(SearchMode.KEYWORD), "x")
        == []
    )
