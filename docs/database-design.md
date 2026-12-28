# Database design

M2 uses PostgreSQL as the authoritative store for tenant identity, document registration, document versions, and chunk metadata. Document and chunk text is stored as metadata/content; embeddings are not stored here. `search_record_id` is an optional external reference for a future search index.

## Relational model

```text
Tenant 1 ─── * Document 1 ─── * DocumentVersion 1 ─── * DocumentChunk
```

- Tenant slug is unique.
- A tenant cannot be deleted while documents still reference it (`RESTRICT`).
- A tenant cannot register the same `external_id` twice.
- A document version number is unique within a document and must be positive.
- A chunk index is unique within a version and must be nonnegative.
- Document status is constrained to `registered`, `processing`, `ready`, `failed`, or `archived`.
- Deleting a document cascades through its versions and chunks.
- Tenant document listing and version/chunk ordering have supporting indexes.
- All database timestamps are timezone-aware UTC values.

## Domain and persistence models

`enterprise_rag.domain.documents` defines Python dataclass entities and domain validation without SQLAlchemy or Pydantic. The SQLAlchemy typed mappings in `infrastructure.database.models` are separate persistence records. Repositories map between the two, so storage concerns and ORM identity tracking do not leak into business objects.

SQLAlchemy Core constructs (`select`, `delete`, and SQL expression objects) are used by the adapters. ORM mappings define tables and relationships; no application service or domain rule depends on an ORM session.

## Repositories and transaction boundaries

Each repository has a domain-facing Protocol. Its SQLAlchemy adapter implements lookups and mapping for one aggregate collection. Repositories stage adds, updates, and deletes in the shared session; they never commit.

`SqlAlchemyUnitOfWork` opens one `AsyncSession` and transaction, creates all four repositories against that exact session, then owns commit, rollback, and close. Application use cases call `commit()` once after successful work. Exiting without commit rolls back. Exceptions trigger rollback and session cleanup. The session factory is process-safe; each UoW creates a fresh session, so there is no global mutable session.

## Connection and session lifecycle

Pydantic Settings reads `ENTERPRISE_RAG_DATABASE_URL` as a secret and supports pool-size controls. The dependency-injector `Resource` creates the async engine when FastAPI lifespan starts and disposes the pool at shutdown. The readiness use case makes a `SELECT 1` connectivity check at startup and on each `/ready` request. A failed startup connectivity check prevents the app from becoming ready.

`async_sessionmaker` is created from the initialized engine. A Factory provider constructs each UoW and repository factory. The UoW creates a session only when entered and always closes it on exit.

## Migrations

Alembic owns production schema changes. It loads the same `ENTERPRISE_RAG_DATABASE_URL` and imports the SQLAlchemy metadata for autogeneration. `Base.metadata.create_all()` is used only to prepare the isolated integration-test database; app startup never creates or mutates schema.

```sh
# Configure ENTERPRISE_RAG_DATABASE_URL in the environment or .env first.
uv run alembic revision --autogenerate -m "describe schema change"
uv run alembic upgrade head
uv run alembic downgrade -1
```

The integration suite requires a separate PostgreSQL database whose name ends in `_test`, supplied as `TEST_DATABASE_URL`. The fixture refuses other database names and only drops/creates tables in that explicitly named test database.
