"""Retrieval orchestration and reciprocal rank fusion."""

import asyncio
import logging
import math
from dataclasses import replace

from enterprise_rag.application.ports import EmbeddingInputTooLong, EmbeddingProvider
from enterprise_rag.application.retrieval_ports import RerankerPort, SearchPort
from enterprise_rag.domain.retrieval import RetrievalHit, RetrievalQuery, SearchMode

logger = logging.getLogger(__name__)


class RetrievalUnavailable(Exception):
    """A retrieval dependency failed."""


class InvalidRetrievalQuery(ValueError):
    """The request cannot be processed with the configured limits or model."""


class TenantAuthenticationError(Exception):
    """The caller has no valid tenant credential."""


class TenantAuthenticationUnavailable(Exception):
    """Tenant authentication has not been configured."""


class ReciprocalRankFusion:
    def __init__(self, smoothing: int) -> None:
        if smoothing < 1:
            raise ValueError("RRF smoothing must be positive")
        self._smoothing = smoothing

    def fuse(self, rankings: list[list[RetrievalHit]], limit: int) -> list[RetrievalHit]:
        scores: dict[str, float] = {}
        hits: dict[str, RetrievalHit] = {}
        for ranking in rankings:
            seen: set[str] = set()
            for rank, hit in enumerate(ranking, start=1):
                key = hit.chunk.chunk_id
                if key in seen:
                    continue
                seen.add(key)
                hits.setdefault(key, hit)
                scores[key] = scores.get(key, 0.0) + 1 / (self._smoothing + rank)
        keys = sorted(scores, key=lambda key: (-scores[key], key))[:limit]
        return [replace(hits[key], score=scores[key], score_type="rrf") for key in keys]


class RetrievalService:
    def __init__(
        self,
        search: SearchPort,
        embeddings: EmbeddingProvider,
        fusion: ReciprocalRankFusion,
        reranker: RerankerPort | None,
        *,
        max_candidates: int,
        max_top_k: int,
    ) -> None:
        self._search = search
        self._embeddings = embeddings
        self._fusion = fusion
        self._reranker = reranker
        self._max_candidates = max_candidates
        self._max_top_k = max_top_k

    async def search(
        self,
        query: RetrievalQuery,
        correlation_id: str,
        *,
        rerank: bool = True,
        rerank_fallback: bool = False,
    ) -> list[RetrievalHit]:
        if not query.text.strip() or not 1 <= query.top_k <= self._max_top_k:
            raise InvalidRetrievalQuery("Invalid query or top_k")
        if not query.top_k <= query.candidate_k <= self._max_candidates:
            raise InvalidRetrievalQuery(
                "candidate_k must be between top_k and the configured limit"
            )
        if any(
            k is not None and not 1 <= k <= self._max_candidates
            for k in (query.vector_k, query.keyword_k)
        ):
            raise InvalidRetrievalQuery("Search candidate count exceeds configured limits")
        filters = query.filters
        if query.mode in (SearchMode.VECTOR, SearchMode.HYBRID):
            if filters.embedding_model not in (
                None,
                self._embeddings.model_identifier,
            ) or (filters.embedding_model_revision not in (None, self._embeddings.model_revision)):
                raise InvalidRetrievalQuery(
                    "Requested embedding model is incompatible with query model"
                )
            filters = replace(
                filters,
                embedding_model=self._embeddings.model_identifier,
                embedding_model_revision=self._embeddings.model_revision,
            )
        try:

            async def vector() -> list[RetrievalHit]:
                embedding = await asyncio.to_thread(self._embeddings.embed, query.text)
                if len(embedding) != self._embeddings.dimension or not all(
                    map(math.isfinite, embedding)
                ):
                    raise ValueError("Invalid query embedding")
                return await self._search.vector_search(
                    embedding, filters, query.vector_k or query.candidate_k
                )

            async def keyword() -> list[RetrievalHit]:
                return await self._search.keyword_search(
                    query.text, filters, query.keyword_k or query.candidate_k
                )

            if query.mode == SearchMode.HYBRID:
                rankings = await asyncio.gather(vector(), keyword())
                hits = self._fusion.fuse(list(rankings), query.candidate_k)
            elif query.mode == SearchMode.VECTOR:
                hits = await vector()
            else:
                hits = await keyword()
            unique: dict[str, RetrievalHit] = {}
            for hit in hits:
                unique.setdefault(hit.chunk.chunk_id, hit)
            hits = list(unique.values())[: query.candidate_k]
            if rerank and self._reranker and hits:
                try:
                    hits = await self._reranker.rerank(query.text, hits)
                except Exception as exc:
                    if not rerank_fallback or query.mode != SearchMode.HYBRID:
                        raise
                    logger.warning(
                        "Reranking failed, using RRF order",
                        extra={
                            "correlation_id": correlation_id,
                            "failure_type": type(exc).__name__,
                        },
                    )
            result = hits[: query.top_k]
        except EmbeddingInputTooLong as exc:
            raise InvalidRetrievalQuery("Query exceeds the embedding model token limit") from exc
        except Exception as exc:
            logger.warning(
                "Retrieval dependency failed",
                extra={
                    "correlation_id": correlation_id,
                    "failure_type": type(exc).__name__,
                },
            )
            raise RetrievalUnavailable("Retrieval is temporarily unavailable") from exc
        logger.info(
            "Retrieval completed",
            extra={
                "correlation_id": correlation_id,
                "tenant_id": str(filters.tenant_id),
                "chunk_count": len(result),
            },
        )
        return result
