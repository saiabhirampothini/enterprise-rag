# Enterprise RAG Platform

M1 established the Python/FastAPI foundation. M2 adds PostgreSQL persistence for tenant and document management, SQLAlchemy async repositories, a Unit of Work, and Alembic migrations. It does not include RAG processing or search integration.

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

Settings use the `ENTERPRISE_RAG_` prefix and can be set in the environment or `.env`. `ENTERPRISE_RAG_ENVIRONMENT` accepts `local`, `test`, or `aws`. AWS region, named profile, and optional endpoint fields remain available for future infrastructure adapters. Set the database URL as a secret environment value and tune the pool with `ENTERPRISE_RAG_DATABASE_POOL_SIZE` and `ENTERPRISE_RAG_DATABASE_MAX_OVERFLOW`.

## Database and migrations

```sh
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic revision --autogenerate -m "describe schema change"
```

The app verifies database connectivity during startup and readiness checks. It does not create or alter the production schema; Alembic owns schema changes. M3 adds `0002_document_revision` for optimistic document updates.

## Document management API

The API supports tenant create/retrieve, tenant-scoped document register/list/retrieve/update, and document version create/list. Document-ID endpoints require a `tenant_id` query parameter; a document that is missing or belongs to another tenant returns 404. `PATCH /documents/{document_id}` requires `expected_revision`, and stale updates return 409. Pagination uses `offset` and `limit` (`1`–`100`). OpenAPI documentation is available at `/docs`.

See [document management](docs/document-management.md) for invariants, endpoint details, transaction boundaries, and tenant-scoping behavior.

## Dependency lifecycle

- `Configuration`: projects the validated Pydantic settings into the DI graph.
- `Singleton`: one settings object per application container.
- `Resource`: configures JSON logging at lifespan startup and participates in explicit resource shutdown.
- `Factory`: not used in M1 because there are no transient services to construct.
- `Selector`: intentionally not used in M1 because there are no alternate infrastructure implementations to choose between.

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

Compose runs PostgreSQL and the API. Set a local `POSTGRES_PASSWORD` in `.env` using the placeholder from `.env.example`, then apply the initial schema with `docker compose exec api uv run --no-sync alembic upgrade head`. Compose binds port 8000 to localhost and probes `/ready`.

## Tests

Unit and API tests use fake repositories or temporary SQLite files. PostgreSQL integration tests require a dedicated test database whose name ends with `_test`:

```sh
TEST_DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@localhost:5432/enterprise_rag_test uv run pytest tests/integration
```

The integration fixture refuses to run against a database without that suffix and creates/drops tables only in the named test database. See [database design](docs/database-design.md) and [architecture](docs/architecture.md).
