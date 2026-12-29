"""RAG orchestration, bounded context and citation resolution."""

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter

from enterprise_rag.application.prompts import build_prompt, rewrite_prompt
from enterprise_rag.application.rag_ports import ChatMessage, LLMPort, LLMUnavailable
from enterprise_rag.application.retrieval import InvalidRetrievalQuery, RetrievalService
from enterprise_rag.domain.conversations import Citation
from enterprise_rag.domain.retrieval import (
    RetrievalFilters,
    RetrievalHit,
    RetrievalQuery,
    SearchMode,
    TenantContext,
)

logger = logging.getLogger(__name__)


class ContextBudgetExceeded(ValueError):
    """The request cannot fit in the configured context window."""


class InvalidCitation(Exception):
    """The model cited a source that was not provided."""


@dataclass(frozen=True)
class SourceContext:
    sources: tuple[tuple[int, str, dict[str, object]], ...]
    citations: tuple[Citation, ...]
    history: tuple[ChatMessage, ...]


@dataclass(frozen=True)
class RagResult:
    answer: str
    citations: tuple[Citation, ...]
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    retrieved_count: int
    context_count: int
    reranked: bool


def estimate_tokens(messages: tuple[ChatMessage, ...]) -> int:
    """Conservative byte based estimate plus chat template overhead."""
    return 128 + sum(len(message.content.encode("utf-8")) + 16 for message in messages)


class ContextBuilder:
    def __init__(self, context_window: int, output_tokens: int, history_tokens: int) -> None:
        self._budget = context_window - output_tokens
        self._history_tokens = history_tokens
        if self._budget < 256:
            raise ValueError("Context window is too small for the output reserve")

    def fits(self, messages: tuple[ChatMessage, ...]) -> bool:
        return estimate_tokens(messages) <= self._budget

    def bounded_history(self, history: tuple[ChatMessage, ...]) -> tuple[ChatMessage, ...]:
        # Keep complete recent messages within the history allowance.
        bounded: tuple[ChatMessage, ...] = ()
        for message in reversed(history):
            proposed = (message, *bounded)
            if estimate_tokens(proposed) > self._history_tokens:
                break
            bounded = proposed
        return bounded

    def build(
        self, query: str, history: tuple[ChatMessage, ...], hits: list[RetrievalHit]
    ) -> SourceContext:
        bounded = self.bounded_history(history)
        while bounded and estimate_tokens(build_prompt(query, bounded, ())) > self._budget:
            bounded = bounded[1:]
        if estimate_tokens(build_prompt(query, bounded, ())) > self._budget:
            raise ContextBudgetExceeded("Question and instructions exceed the context budget")
        sources: tuple[tuple[int, str, dict[str, object]], ...] = ()
        citations: list[Citation] = []
        seen: set[str] = set()
        for hit in hits:
            chunk = hit.chunk
            if chunk.chunk_id in seen:
                continue
            seen.add(chunk.chunk_id)
            metadata = chunk.source_metadata
            page = metadata.get("page_number")
            filename = metadata.get("file_name")
            uri = metadata.get("source_uri")
            ref = len(citations) + 1
            citation = Citation(
                ref,
                chunk.document_id,
                chunk.document_version_id,
                chunk.chunk_id,
                page if type(page) is int else None,
                filename if isinstance(filename, str) else None,
                uri if isinstance(uri, str) else None,
                chunk.processing_revision or None,
            )
            source_metadata: dict[str, object] = {
                key: value
                for key, value in (
                    ("page_number", citation.page_number),
                    ("filename", citation.filename),
                    ("source_uri", citation.source_uri),
                )
                if value is not None
            }
            proposed = (*sources, (ref, chunk.text, source_metadata))
            if estimate_tokens(build_prompt(query, bounded, proposed)) > self._budget:
                # Include the longest fitting prefix, if any, so citations match actual context.
                lo, hi = 0, len(chunk.text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    trial = (*sources, (ref, chunk.text[:mid], source_metadata))
                    if estimate_tokens(build_prompt(query, bounded, trial)) <= self._budget:
                        lo = mid
                    else:
                        hi = mid - 1
                if not lo:
                    continue
                proposed = (*sources, (ref, chunk.text[:lo], source_metadata))
            sources = proposed
            citations.append(citation)
        return SourceContext(sources, tuple(citations), bounded)


def resolve_citations(answer: str, sources: tuple[Citation, ...]) -> tuple[Citation, ...]:
    available = {source.reference: source for source in sources}
    references = list(dict.fromkeys(int(value) for value in re.findall(r"\[(\d+)\]", answer)))
    if any(reference not in available for reference in references):
        raise InvalidCitation("The model returned an unknown source reference")
    return tuple(available[reference] for reference in references)


@contextmanager
def stage(name: str, correlation_id: str) -> Iterator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        logger.info(
            "RAG stage completed",
            extra={
                "stage": name,
                "correlation_id": correlation_id,
                "latency_ms": round((perf_counter() - started) * 1000, 2),
            },
        )


class RagService:
    def __init__(
        self,
        retrieval: RetrievalService,
        llm: LLMPort,
        context: ContextBuilder,
        *,
        vector_k: int,
        keyword_k: int,
        fusion_k: int,
        rerank_default: bool,
        rerank_fallback: bool,
    ) -> None:
        self._retrieval = retrieval
        self._llm = llm
        self._context = context
        self._vector_k = vector_k
        self._keyword_k = keyword_k
        self._fusion_k = fusion_k
        self._rerank_default = rerank_default
        self._rerank_fallback = rerank_fallback

    async def answer(
        self,
        query: str,
        tenant: TenantContext,
        correlation_id: str,
        *,
        mode: SearchMode = SearchMode.HYBRID,
        top_k: int = 5,
        rerank: bool | None = None,
        filters: RetrievalFilters | None = None,
        history: tuple[ChatMessage, ...] = (),
        rewrite: bool = False,
    ) -> RagResult:
        query = query.strip()
        if not query or len(query) > 2000 or not 1 <= top_k <= self._fusion_k:
            raise InvalidRetrievalQuery("Invalid query or top_k")
        if filters and filters.tenant_id != tenant.tenant_id:
            raise InvalidRetrievalQuery("Tenant filter does not match context")
        filters = filters or RetrievalFilters(tenant.tenant_id)
        search_text = query
        if rewrite and history:
            with stage("rewrite", correlation_id):
                bounded = self._context.bounded_history(history)
                prompt = rewrite_prompt(query, bounded)
                while bounded and not self._context.fits(prompt):
                    bounded = bounded[1:]
                    prompt = rewrite_prompt(query, bounded)
                if not self._context.fits(prompt):
                    raise ContextBudgetExceeded("Rewrite prompt exceeds the context budget")
                rewritten = await self._llm.generate(prompt)
                search_text = rewritten.text.strip()
                if not search_text or len(search_text) > 2000:
                    raise LLMUnavailable("Query rewriting returned an invalid query")
        enabled = self._rerank_default if rerank is None else rerank
        if enabled and not self._rerank_default:
            raise InvalidRetrievalQuery("Reranking is disabled by configuration")
        with stage("retrieval", correlation_id):
            hits = await self._retrieval.search(
                RetrievalQuery(
                    search_text,
                    mode,
                    top_k,
                    self._fusion_k,
                    filters,
                    self._vector_k,
                    self._keyword_k,
                ),
                correlation_id,
                rerank=enabled,
                rerank_fallback=self._rerank_fallback,
            )
        with stage("context", correlation_id):
            context = self._context.build(query, history, hits)
        if not context.sources:
            return RagResult(
                "The available sources contain insufficient information.",
                (),
                None,
                None,
                None,
                len(hits),
                0,
                False,
            )
        with stage("generation", correlation_id):
            result = await self._llm.generate(build_prompt(query, context.history, context.sources))
        with stage("citations", correlation_id):
            citations = resolve_citations(result.text, context.citations)
        return RagResult(
            result.text,
            citations,
            result.model,
            result.input_tokens,
            result.output_tokens,
            len(hits),
            len(context.sources),
            any(hit.rerank_score is not None for hit in hits),
        )
