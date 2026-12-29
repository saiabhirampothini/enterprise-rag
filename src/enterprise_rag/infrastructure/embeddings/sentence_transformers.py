"""Local Sentence Transformers adapter. Model objects never cross the application port."""

from collections.abc import Iterator
from typing import Any

from enterprise_rag.application.ports import EmbeddingInputTooLong


class SentenceTransformersEmbeddingProvider:
    def __init__(self, model: Any, *, model_identifier: str, model_revision: str) -> None:
        self._model = model
        self._model_identifier = model_identifier
        self._model_revision = model_revision
        self._dimension = int(model.get_embedding_dimension())
        self._max_tokens = int(model.max_seq_length)
        if self._dimension < 1 or self._max_tokens < 1:
            raise ValueError("Embedding model reports invalid dimension or token limit")

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def model_identifier(self) -> str:
        return self._model_identifier

    @property
    def model_revision(self) -> str:
        return self._model_revision

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    def embed(self, text: str) -> tuple[float, ...]:
        vectors = self.embed_batch([text])
        return vectors[0]

    def embed_batch(self, texts: list[str]) -> list[tuple[float, ...]]:
        if not texts:
            return []
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise ValueError("Embedding inputs must be non-empty text")
        tokenizer = self._model.tokenizer
        for position, text in enumerate(texts):
            tokens = tokenizer(text, add_special_tokens=True, truncation=False)["input_ids"]
            if len(tokens) > self._max_tokens:
                raise EmbeddingInputTooLong(
                    f"Input {position} has {len(tokens)} tokens; model limit is {self._max_tokens}"
                )
        import torch

        with torch.inference_mode():
            vectors = self._model.encode(
                texts,
                batch_size=len(texts),
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        result = [tuple(float(value) for value in vector) for vector in vectors]
        if len(result) != len(texts) or any(len(vector) != self._dimension for vector in result):
            raise ValueError("Embedding model returned an unexpected vector count or dimension")
        return result


def sentence_transformer_model_resource(
    model_identifier: str, model_revision: str, device: str
) -> Iterator[Any]:
    """Load the model exactly once for the indexing process and release it on shutdown."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(
        model_identifier,
        device=device,
        revision=model_revision,
    )
    try:
        yield model
    finally:
        del model
