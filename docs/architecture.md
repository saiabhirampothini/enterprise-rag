# Architecture

The application is a modular monolith with ports at its domain and application boundaries.

```text
FastAPI API adapter ──> application use case ──> UnitOfWork / repository Protocols
                                                    ▲
                                                    │ implements
                                  SQLAlchemy repository adapters
                                                    │
                                             AsyncSession
```

The domain package owns Tenant, Document, DocumentVersion, and DocumentChunk invariants, along with the immutable `TenantSlug` value object. It has no SQLAlchemy imports. Application services depend on repository Protocols and the Unit of Work Protocol. SQLAlchemy mappings and adapters live under infrastructure. The declarative dependency-injector container is the composition root and selects concrete adapters.

The persistence path is explicit: a document-management use case asks its injected UoW factory for a unit, repositories operate on the UoW's shared session, and the use case commits once. If it raises or leaves the context without committing, the UoW rolls back and closes the session. Repository methods do not hide transaction boundaries.

FastAPI lifespan initializes and disposes DI Resources. The database engine is an async Resource; session factory, repository factory, UoW, document service, and readiness service use Factory providers as they are built for the active application graph or transaction. Settings use a Singleton provider and the DI Configuration provider exposes validated settings to providers. No AsyncSession is global.

Database schema changes are versioned by Alembic. Production startup verifies connectivity but does not create tables. The `DocumentVersion` and `DocumentChunk` persistence rows reference their parent rows through database foreign keys and relationships. Chunk rows may store a search-system record ID, but embeddings and search backends are outside M2.


## RAG generation

The RAG use case reuses the retrieval service and its tenant filters. It assembles bounded
source context, calls the LLM port and resolves request local citations. Conversations use
the existing Unit of Work and repository pattern with short transactions around inference.
See [RAG generation](rag-generation.md) and
[ADR 0012](architecture-decisions/0012-rag-generation-and-conversations.md).
