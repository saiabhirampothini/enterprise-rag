# Enterprise RAG Platform architecture

This guide describes the system through M8. It follows a document from upload to a cited answer and explains how the code, processes and data stores work together. The linked design documents and ADRs provide implementation details.

## System overview

The platform is a modular monolith with a shared Python package and three process types. The API serves requests, the ingestion worker parses documents, and the indexing worker embeds chunks and publishes them to OpenSearch. PostgreSQL holds durable application state, object storage holds files and chunk artifacts, and queues deliver work between processes.

```mermaid
flowchart LR
    Client --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> S3[(S3 / LocalStack)]
    API --> IQ[Ingestion queue]
    IQ --> IW[Ingestion worker]
    IW --> S3
    IW --> PG
    IW --> XQ[Indexing queue]
    XQ --> XW[Indexing worker]
    XW --> S3
    XW --> PG
    XW --> OS[(OpenSearch)]
    API --> OS
    API --> LLM[Ollama]
```

Local Compose runs PostgreSQL, LocalStack, OpenSearch, the API and both workers. Ollama is an optional Compose profile. AWS deployments can use S3 and SQS through the cloud adapters. The application also supports a managed OpenSearch endpoint. Deployment security and identity integration still need production hardening.

## Code organization

| Location | Responsibility |
| --- | --- |
| [domain](src/enterprise_rag/domain/) | Business entities, value objects, invariants and repository contracts. |
| [application](src/enterprise_rag/application/) | Use cases, orchestration and ports for persistence, storage, messaging, search and models. |
| [infrastructure](src/enterprise_rag/infrastructure/) | SQLAlchemy, cloud clients, parsers, model implementations, OpenSearch and authentication adapters. |
| [api](src/enterprise_rag/api/) | HTTP routes, request and response schemas, and centralized error handling. |
| [config](src/enterprise_rag/config/) | Validated environment settings. |
| [container.py](src/enterprise_rag/container.py) | Composition root that selects implementations and injects dependencies. |
| [bootstrap.py](src/enterprise_rag/bootstrap.py) | FastAPI creation, resource startup and shutdown. |
| [observability](src/enterprise_rag/observability/) | Structured application logging. |
| [worker_entrypoint.py](src/enterprise_rag/worker_entrypoint.py) and [indexing_worker_entrypoint.py](src/enterprise_rag/indexing_worker_entrypoint.py) | Independent worker process entry points. |

The domain expresses business rules without importing infrastructure. Application use cases depend on domain objects and useful interfaces, commonly Python Protocols. Infrastructure implements those contracts. HTTP routes translate requests into use case calls. The composition root connects the pieces using constructor injection.

```mermaid
flowchart TD
    API[HTTP adapter] --> APP[Application use cases]
    APP --> DOM[Domain]
    APP --> PORT[Ports and repository contracts]
    INF[Infrastructure adapters] -. implements .-> PORT
    ROOT[Composition root] --> API
    ROOT --> APP
    ROOT --> INF
```

## Dependency injection and lifecycle

The container uses dependency-injector providers according to their lifetime.

| Provider | Use |
| --- | --- |
| Configuration | Supplies validated settings to the dependency graph. |
| Singleton | Keeps one settings instance per container. |
| Factory | Builds services, repositories and units of work when needed. A database session belongs to a unit of work. |
| Resource | Owns long-lived resources such as the database engine, cloud clients and enabled model or search clients. Startup initializes them and shutdown releases them. |
| Selector | Selects the configured cloud endpoint or backend in the composition root. |

A FastAPI application has its own container. Startup initializes resources, checks database connectivity and provisions or validates the search index when retrieval is enabled. Enabled local models load during startup and can take time or require an initial download. Shutdown closes resources. Workers manage their own resources for the lifetime of their processes.

`GET /health` reports that the HTTP process is alive. `GET /ready` checks readiness, including PostgreSQL connectivity. Readiness does not continuously verify every external dependency or model. See [configuration and lifecycle ADR](docs/adr/0002-configuration-and-lifecycle.md).

## Data ownership

| Store | Contents |
| --- | --- |
| PostgreSQL | Tenants, documents, versions, processing and indexing records, conversations and messages. Messages retain resolved citations. |
| S3 | Uploaded source files and deterministic JSONL chunk artifacts. |
| OpenSearch | Searchable chunk text, vector embeddings, identifiers, source metadata and active flags. |
| SQS | Ingestion and indexing event delivery, retry visibility and dead-letter queues. |

Documents own versions. Processing and indexing records track work for a version, including revisions, status and attempts. Indexing records also identify the embedding model and revision. Chunk artifacts live in object storage and search records live in OpenSearch. PostgreSQL is not the vector store.

SQLAlchemy repositories share an async session within a unit of work. The use case decides when to commit. Leaving the unit of work without a commit rolls back and closes the session. The engine manages a connection pool, and a session obtains a connection when database work requires one. Alembic owns schema changes. Startup checks connectivity and does not run migrations.

See [database design](docs/database-design.md) and [document management](docs/document-management.md).

## Upload and ingestion

1. A client registers a document and uploads a version through the API.
2. The API stores the source file in S3 and commits version metadata in PostgreSQL.
3. The API publishes an ingestion event containing metadata and returns an accepted response.
4. The ingestion worker receives the event, claims a processing lease, downloads the file and parses PDF, DOCX or UTF-8 text.
5. It chunks the extracted text, writes a JSONL artifact to S3 and records processing status.
6. It publishes an indexing event. The indexing worker consumes it independently.

S3, PostgreSQL and SQS do not share a transaction. A database failure after upload triggers best-effort object cleanup. If publishing fails after the database commit, the stored version remains and the API reports a failure. Recovery may require retry or reconciliation.

Workers use durable state, leases and SQS visibility heartbeats to handle long-running work and redelivery. Successful messages are acknowledged. Failed messages can be retried and eventually sent to a dead-letter queue. Deterministic artifact and record identifiers make repeated processing safer. Publishing after a database commit still leaves a cross-system failure window.

See [storage and messaging](docs/storage-and-messaging.md) and [ingestion worker](docs/ingestion-worker.md).

## Embeddings and indexing

The indexing worker reads the chunk artifact in batches, generates normalized vectors and bulk-upserts records into OpenSearch. The initial embedding model is BAAI/bge-small-en-v1.5, with 384 dimensions and a pinned revision. Oversized model inputs are rejected rather than silently truncated.

The index stores tenant, document, version, processing and model metadata alongside text and vectors. It supports BM25 keyword search and HNSW vector search. The worker checks whether the version is still current and activates the completed version while marking older versions inactive. PostgreSQL and OpenSearch can temporarily disagree during concurrent updates or failures.

A model dimension change requires a compatible new index and a planned reindex and cutover. Index provisioning validates existing mappings and does not delete an incompatible index.

See [embeddings and indexing](docs/embeddings-and-indexing.md).

## Retrieval and generation

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant S as OpenSearch
    participant R as Cross encoder
    participant L as Ollama
    C->>A: Question and tenant credential
    A->>A: Resolve tenant and validate filters
    A->>S: Tenant-scoped keyword and vector searches
    S-->>A: Ranked candidates
    A->>A: Fuse rankings and deduplicate
    opt Reranking enabled
        A->>R: Score question and candidate pairs
        R-->>A: Scores
    end
    A->>L: Question and bounded source context
    L-->>A: Answer with source references
    A->>A: Resolve references to citations
    A-->>C: Answer and citations
```

The retrieval endpoint supports vector, keyword and hybrid search. Vector search embeds the question with the configured model. Keyword search uses OpenSearch BM25. Hybrid search runs both branches concurrently and combines ranks with reciprocal rank fusion. An optional cross encoder scores candidate text against the question. Scores from different ranking stages have different meanings.

RAG reuses retrieval, limits source context to the configured budget and sends a versioned prompt to Ollama. The default local model is qwen2.5:3b. Sources receive request-local numeric references. The service resolves references only against the context sent to the model and rejects unknown references. Empty retrieval returns an insufficient-information response without generation. Valid citations do not guarantee factual accuracy, and prompt instructions alone cannot prevent prompt injection.

Conversations store messages in PostgreSQL. A user message is committed before generation and the assistant response afterward, without holding a database session during inference. A failed generation can leave the user message in history. Concurrent turns can produce a conflict. Optional query rewriting uses recent bounded history and adds an LLM call.

See [retrieval](docs/retrieval.md) and [RAG generation](docs/rag-generation.md).

## Tenant isolation and security

Retrieval and RAG resolve the tenant from a signed bearer token by default. The verifier checks the signature and required claims. Local development can explicitly enable the X-Tenant-ID header mode. Anyone who can reach the API can impersonate a tenant in that mode, so keep it local.

Search always filters by tenant and normally by active version. Historical search can include incomplete indexing output when active filtering is disabled. Earlier document-management endpoints retain their existing tenant ID handling and need a trusted authorization boundary before public deployment.

Keep credentials in environment configuration or a secret manager. Avoid logging secrets, document content and raw prompts. Restrict direct access to databases, queues and OpenSearch, and use TLS in deployed environments. Local OpenSearch runs with its security plugin disabled and is intended for development only.

## Configuration and operations

Settings use Pydantic Settings and the `ENTERPRISE_RAG_` prefix. Environment variables and the local `.env` file supply values. Cloud backend selection determines whether clients use LocalStack or AWS. Separate settings control queue visibility, worker concurrency, chunk sizes, model revisions, index names, reranking and LLM limits. See [.env.example](.env.example) for available options.

The API exposes document management, `POST /retrieval/search`, `POST /rag/query` and conversation endpoints. Swagger is available at `/docs`. Centralized exception handlers translate expected errors into HTTP responses. Worker errors are recorded in durable state and handled through queue retry and dead-letter behavior. Structured logs help correlate processing stages using correlation IDs.

For local operation, configure `.env` from [.env.example](.env.example) and set the required local credentials. To use Compose Ollama, set `ENTERPRISE_RAG_OLLAMA_BASE_URL=http://ollama:11434`. Then run

```sh
docker compose --profile ollama up -d ollama
docker compose exec ollama ollama pull qwen2.5:3b
docker compose build
docker compose up -d postgres localstack opensearch
docker compose run --rm api uv run --no-sync alembic upgrade head
docker compose --profile ollama up -d
curl -f http://localhost:8000/health
curl -f http://localhost:8000/ready
docker compose logs -f ingestion-worker indexing-worker
```

Model weights may download on first startup. For a host Ollama instance, use the endpoint described in [RAG local setup](docs/rag-generation.md). Generation returns an unavailable response when the model service is unavailable.

## Further reading

- [Architecture foundation](docs/architecture.md)
- [Database design](docs/database-design.md)
- [Document management](docs/document-management.md)
- [Storage and messaging](docs/storage-and-messaging.md)
- [Ingestion worker](docs/ingestion-worker.md)
- [Embeddings and indexing](docs/embeddings-and-indexing.md)
- [Retrieval](docs/retrieval.md)
- [RAG generation and conversations](docs/rag-generation.md)
- [Foundation ADRs](docs/adr/) and [later architecture decisions](docs/architecture-decisions/)
