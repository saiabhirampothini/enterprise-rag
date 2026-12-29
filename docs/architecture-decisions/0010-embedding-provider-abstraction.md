# ADR 0010: Embedding provider boundary

- Status: Accepted for M6
- Date: 2026-12-28

## Context

Indexing needs model loading, tokenization, inference device selection, batching, and vector validation. Those details are library-specific and must not enter the domain or application use case.

## Decision

Define the application-owned `EmbeddingProvider` Protocol with single/batch embedding methods and model dimension/id/revision/token limit metadata. Implement it in infrastructure with Sentence Transformers and PyTorch. Configure model, revision, device, and batch size through Pydantic Settings. Load the model once as a dependency-injector `Resource` in the indexing worker lifecycle. Reject text over the model token limit before encode so no content is silently truncated.

Use `BAAI/bge-small-en-v1.5` as the initial 384-dimensional English model. Its 512-token context accommodates the usual M5 1,200-character chunks, while a token count check protects unusual text.

## Consequences

Application services can use fakes in unit tests and can change model libraries without changing the domain. Model weights add a large first-start download and model-specific revisions must be recorded with indexing state. A different vector dimension needs a new OpenSearch index and an explicit migration.
