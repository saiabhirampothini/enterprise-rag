"""Unit coverage for local embedding constraints and output dimensions."""

import contextlib
import sys
from types import SimpleNamespace

import pytest

from enterprise_rag.application.ports import EmbeddingInputTooLong
from enterprise_rag.infrastructure.embeddings.sentence_transformers import (
    SentenceTransformersEmbeddingProvider,
)


class FakeTokenizer:
    def __call__(self, text: str, **_: object) -> dict[str, list[int]]:
        return {"input_ids": list(range(len(text.split())))}


class FakeModel:
    tokenizer = FakeTokenizer()
    max_seq_length = 4

    def get_embedding_dimension(self) -> int:
        return 3

    def encode(self, texts: list[str], **_: object) -> list[tuple[float, ...]]:
        return [(float(len(text)), 0.0, 1.0) for text in texts]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> SentenceTransformersEmbeddingProvider:
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(inference_mode=contextlib.nullcontext)
    )
    return SentenceTransformersEmbeddingProvider(
        FakeModel(), model_identifier="test-model", model_revision="test-rev"
    )


def test_embedding_batch_and_model_metadata(
    provider: SentenceTransformersEmbeddingProvider,
) -> None:
    assert provider.dimension == 3
    assert provider.model_identifier == "test-model"
    assert provider.model_revision == "test-rev"
    assert provider.max_tokens == 4
    assert provider.embed_batch(["one", "two words"]) == [(3.0, 0.0, 1.0), (9.0, 0.0, 1.0)]
    assert provider.embed("one") == (3.0, 0.0, 1.0)
    assert provider.embed_batch([]) == []


def test_embedding_rejects_empty_and_over_limit_inputs(
    provider: SentenceTransformersEmbeddingProvider,
) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        provider.embed_batch(["  "])
    with pytest.raises(EmbeddingInputTooLong, match="model limit is 4"):
        provider.embed("one two three four five")
