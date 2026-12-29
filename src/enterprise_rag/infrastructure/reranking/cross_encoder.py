"""Optional local cross encoder for reranking a bounded candidate list."""

import asyncio
import math
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

from enterprise_rag.domain.retrieval import RetrievalHit


def cross_encoder_resource(model: str, revision: str, device: str) -> Iterator[Any]:
    from sentence_transformers import CrossEncoder

    encoder = CrossEncoder(model, revision=revision, device=device, max_length=512)
    try:
        yield encoder
    finally:
        del encoder


class CrossEncoderReranker:
    def __init__(self, model: Any, batch_size: int) -> None:
        self._model = model
        self._batch_size = batch_size

    async def rerank(self, query: str, candidates: list[RetrievalHit]) -> list[RetrievalHit]:
        if not candidates:
            return []
        pairs = [(query, hit.chunk.text) for hit in candidates]
        scores = await asyncio.to_thread(
            self._model.predict, pairs, batch_size=self._batch_size, show_progress_bar=False
        )
        values = [float(score) for score in scores]
        if len(values) != len(candidates) or not all(map(math.isfinite, values)):
            raise ValueError("Cross encoder returned invalid scores")
        ranked = [
            replace(hit, rerank_score=score) for hit, score in zip(candidates, values, strict=True)
        ]
        return sorted(ranked, key=lambda hit: (-float(hit.rerank_score or 0), hit.chunk.chunk_id))
