# Embeddings and indexing (M6)

## Flow

After M5 writes the versioned JSONL chunk artifact to S3 and commits the processing record, it publishes `document.indexing_requested` to the indexing queue. The indexing worker validates that event against PostgreSQL, downloads the artifact to temporary disk, reads bounded batches, embeds each batch, bulk indexes the chunks, refreshes OpenSearch, records the model/revision and counts in PostgreSQL, then acknowledges SQS. It uses the existing S3 and SQS adapters. The API and M5 ingestion worker do not load the model or connect to OpenSearch.

The PostgreSQL commit and SQS publish are separate systems and are not atomic. If the publish fails after M5 commits, the M5 queue message is retried and its deterministic indexing event is published again. A dedicated transactional outbox remains a future option if this retry coupling becomes insufficient.

## Embeddings

The initial model is `BAAI/bge-small-en-v1.5`, an English sentence embedding model with 384-dimensional vectors and a 512-token model sequence limit. M5 emits 1,200-character chunks. Character count is not a safe token bound, so the adapter counts tokens before calling the model and rejects oversized input instead of silently accepting Sentence Transformers truncation. No chunk size change is required for normal English text; unusually token-dense chunks are recorded as `model_token_limit` and sent through the normal SQS redrive/DLQ flow for operator review.

Model id, model revision, device (`cpu` or a supported PyTorch device), and batch size are settings. The `Resource` loads one model per indexing process and disposes it when that worker shuts down. `EmbeddingProvider` is application-facing; the Sentence Transformers and PyTorch types stay in infrastructure. Batches use `torch.inference_mode()`, normalized embeddings, and verify the number and dimension of returned vectors. Empty batches return an empty list; blank strings are rejected.

The default revision is pinned to model commit `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, verified from the local model load. Deployments can override `ENTERPRISE_RAG_EMBEDDING_MODEL_REVISION` to another reviewed immutable model commit. The model identifier/revision are stored per indexing record and on every OpenSearch chunk.

## OpenSearch index

The shared index defaults to `enterprise-rag-v1`. Chunk ids are deterministic from the M5 artifact and processing revision; OpenSearch `_id` also includes that revision, so retries upsert the same records. Root mappings are strict and include keyword tenant/document/version ids, an `is_active` boolean, text, integer chunk/page numbers, model and processing revisions, source metadata, and a `knn_vector` field. Nested source metadata is retained in `_source` with dynamic indexing disabled; page number has its own integer mapping. Vectors use cosine similarity and Lucene HNSW with `m=16` and `ef_construction=128`. The model dimension is explicitly set to 384 at first provisioning.

Provisioning creates a missing index and checks an existing index's vector type and dimension. It never deletes or recreates an incompatible index. A model with a different dimension needs a new versioned index (for example `enterprise-rag-v2`), reindexing, validation, then an explicit alias or application configuration cutover. M6 does not manage aliases or delete old indexes.

The vector port's search method always applies a tenant and `is_active` filter. M6 does not expose retrieval APIs. Indexing checks that the event version is the latest PostgreSQL version before and after writing; old queued versions are marked `superseded`. After successful indexing, OpenSearch marks the latest indexed version active and older versions inactive. During concurrent uploads, consumers should still use PostgreSQL's current document version when M7 retrieval is introduced because PostgreSQL and OpenSearch do not share a transaction.

## Bulk behavior and status

The worker downloads each artifact to temporary disk instead of holding the full artifact or all vectors in memory. It embeds and bulk indexes at most `ENTERPRISE_RAG_EMBEDDING_BATCH_SIZE` chunks at a time. Each response item is inspected. Transient item failures (429 and 5xx) retry the message; replay is safe because writes are deterministic upserts. Permanent malformed artifact or metadata failures are left for SQS redrive. Successful chunks, failed chunks, attempt count, model/revision, index name, and timestamps are stored in `document_indexings`; vectors are not stored in PostgreSQL.

`ENTERPRISE_RAG_INDEXING_CONCURRENCY` controls in-flight messages. Each batch is sequential within its message to limit model memory. The worker heartbeats both SQS visibility and the PostgreSQL indexing lease while processing. `ENTERPRISE_RAG_INDEXING_LEASE_SECONDS` bounds recovery if a worker exits without cleanup.

## Local stack and AWS

`docker compose up --build` runs PostgreSQL, LocalStack, OpenSearch, API, M5 ingestion worker, and indexing worker. Local OpenSearch has its security plugin disabled and must remain local development only. The adapter supports HTTPS certificate verification, basic auth, and AWS SigV4 for the `es` service using the configured AWS profile/credential chain. Set a trusted endpoint and TLS verification for a remote domain. For Amazon OpenSearch Serverless, change the signer service to `aoss` before using it; this configuration currently targets managed OpenSearch domains.

## Verify locally

```bash
cp .env.example .env
# Set POSTGRES_PASSWORD to a local value.
docker compose up --build -d
docker compose exec api uv run alembic upgrade head
docker compose logs -f ingestion-worker indexing-worker
curl -f http://localhost:8000/health
curl -f http://localhost:8000/ready
curl -f http://localhost:9200/enterprise-rag-v1/_mapping
```

The default model revision downloads model weights the first time the indexing worker starts. Compose keeps Hugging Face weights in the `embedding_model_cache` volume across container recreation.
