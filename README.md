# Enterprise RAG Platform

For the complete system design, dependency flow, data model, and end-to-end
processing paths, start with the [architecture guide](ARCHITECTURE.md).

M1 established the Python/FastAPI foundation. M2 adds PostgreSQL persistence for tenant and document management, SQLAlchemy async repositories, a Unit of Work, and Alembic migrations. M3 adds document revisions and version metadata. M4 adds S3-compatible object storage and SQS ingestion dispatch. M5 adds a separate worker that parses supported documents and stores chunk artifacts; it does not include embeddings or search integration.

## Requirements

- Python 3.14
- uv

## Local development

```sh
uv sync --group dev
cp .env.example .env
uv run uvicorn enterprise_rag.main:app --reload
```

Set `ENTERPRISE_RAG_DATABASE_URL` before starting the API. The API listens on `http://localhost:8000`. `GET /health` checks HTTP process health. `GET /ready` checks that startup completed and PostgreSQL responds.

## Configuration

Settings use the `ENTERPRISE_RAG_` prefix and can be set in the environment or `.env`. `ENTERPRISE_RAG_CLOUD_BACKEND` selects `localstack` or `aws`; the LocalStack endpoint is used for local S3/SQS, while AWS uses the configured region, optional profile, and optional custom endpoint. Set the database URL as a secret environment value and tune the pool with `ENTERPRISE_RAG_DATABASE_POOL_SIZE` and `ENTERPRISE_RAG_DATABASE_MAX_OVERFLOW`. Upload MIME types and maximum bytes use `ENTERPRISE_RAG_ALLOWED_UPLOAD_CONTENT_TYPES` and `ENTERPRISE_RAG_MAX_UPLOAD_BYTES`. Worker concurrency, SQS long-polling/visibility, processing revision, and chunk sizing are configurable with `ENTERPRISE_RAG_WORKER_CONCURRENCY`, `ENTERPRISE_RAG_SQS_WAIT_TIME_SECONDS`, `ENTERPRISE_RAG_SQS_VISIBILITY_TIMEOUT_SECONDS`, `ENTERPRISE_RAG_PROCESSING_REVISION`, `ENTERPRISE_RAG_CHUNK_SIZE`, and `ENTERPRISE_RAG_CHUNK_OVERLAP`.

## Database and migrations

```sh
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic revision --autogenerate -m "describe schema change"
```

The app and workers verify database connectivity during startup. They do not create or alter the production schema; Alembic owns schema changes. M3 adds `0002_document_revision` for optimistic document updates. M4 adds `0003_document_storage_metadata` for document version storage metadata. M5 adds `0004_document_processing` for durable per-version processing attempts and artifact metadata. M6 adds `0005_document_indexing` for model-specific indexing state.

## Document management API

The API supports tenant create/retrieve, tenant-scoped document register/list/retrieve/update, document version create/list, and multipart upload at `POST /documents/{document_id}/versions/upload?tenant_id=...`. Upload fields are `version_number` and `file`; an optional `X-Correlation-ID` is copied into the event. A successful upload stores the file, records its version and metadata, then publishes a metadata-only ingestion event and returns 202. boto3 calls run in worker threads so they do not block the async event loop. Document-ID endpoints require `tenant_id`; a document that is missing or belongs to another tenant returns 404. `PATCH /documents/{document_id}` requires `expected_revision`, and stale updates return 409. Pagination uses `offset` and `limit` (`1`–`100`). OpenAPI documentation is available at `/docs`.

The upload spans S3, PostgreSQL, and SQS, which do not share one transaction. A database failure triggers best-effort object cleanup. If SQS publishing fails after the version commit, the API returns 503 and leaves the stored version available for retry or reconciliation. See [storage and messaging](docs/storage-and-messaging.md).

The ingestion worker runs as a separate Compose service and long-polls the same queue. It supports PDF, DOCX, and UTF-8 TXT. It stores deterministic JSONL chunk artifacts in S3 and processing state in PostgreSQL. Failed messages remain in SQS for redelivery and the configured dead-letter policy. See [ingestion worker](docs/ingestion-worker.md).

See [document management](docs/document-management.md) for invariants, endpoint details, transaction boundaries, and tenant-scoping behavior.

## Dependency lifecycle

- `Configuration`: projects the validated Pydantic settings into the DI graph.
- `Singleton`: one settings object per application container.
- `Resource`: configures JSON logging and owns the database engine and S3/SQS clients for application lifespan.
- `Factory`: creates session factories, repositories, units of work, adapters, and application services at their use boundaries.
- `Selector`: chooses LocalStack or AWS endpoint URLs in the composition root.

## Checks

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Docker

```sh
docker compose up --build
```

Compose runs PostgreSQL, LocalStack (S3/SQS), OpenSearch, the API, the ingestion worker, and the indexing worker. Set a local `POSTGRES_PASSWORD` in `.env` using the placeholder from `.env.example`, then apply schema changes with `docker compose run --rm api uv run --no-sync alembic upgrade head`. Ports bind to localhost. A LocalStack ready hook creates the document bucket and both work queues with dead-letter queues. The API and indexing worker install PyTorch and Sentence Transformers for retrieval and indexing. OpenSearch security is disabled for localhost development. The embedding model is cached in a named volume.

For M6 design and operator details, see [embeddings and indexing](docs/embeddings-and-indexing.md), [ADR 0010](docs/architecture-decisions/0010-embedding-provider-abstraction.md), and [ADR 0011](docs/architecture-decisions/0011-opensearch-vector-index.md).

For M7 search modes, tenant credentials, configuration and API examples, see [retrieval](docs/retrieval.md).

## Tests

Unit and API tests use fake repositories or temporary SQLite files. PostgreSQL integration tests require a dedicated test database whose name ends with `_test`:

```sh
TEST_DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@localhost:5432/enterprise_rag_test uv run pytest tests/integration
```

The integration fixture refuses to run against a database without that suffix and creates/drops tables only in the named test database. See [database design](docs/database-design.md) and [architecture](docs/architecture.md).

## M8 RAG generation

The local RAG API adds hybrid retrieval, cross encoder reranking, Ollama generation, citations and conversations. See [RAG generation and conversations](docs/rag-generation.md) for setup, migration, configuration, API examples and limitations.

Start the optional Ollama profile and pull `qwen2.5:3b` before calling `POST /rag/query`. Apply Alembic migration `0006_conversations` for conversation endpoints.
