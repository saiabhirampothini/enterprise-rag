# Document Management

M3 adds tenant and document management use cases to the existing modular monolith. It registers metadata and versions only; file uploads, ingestion, chunk creation, and search indexing remain out of scope.

## Domain model and responsibilities

- `Tenant` owns a normalized name and a `TenantSlug` value object. Names are trimmed; slugs normalize to lowercase letters, digits, and single hyphens. Tenant slugs are unique.
- `Document` belongs to one tenant and carries an external identifier, title, source URI, lifecycle status, update time, and optimistic revision. Metadata changes reject archived documents and require the expected revision.
- `DocumentVersion` belongs to one document. Its number is positive and unique within that document; the checksum identifies the source snapshot.
- `DocumentChunk` is retained from M2 for the persistence relationship and future indexing reference. M3 does not create or process chunks.

Domain entities are dataclasses and do not depend on FastAPI, Pydantic, SQLAlchemy, or infrastructure. Domain exceptions distinguish invalid values, missing resources, duplicates, and stale writes.

## Application services and transactions

`DocumentManagementService` takes an async Unit of Work factory through its constructor. It implements tenant creation/retrieval and document registration/retrieval/list/update/version use cases. It checks tenant and document ownership, duplicate business identifiers, and pagination limits through repository contracts.

Each operation creates one Unit of Work. The Unit of Work gives repositories one shared session and commits once after the use case succeeds. Exceptions or an uncommitted exit roll back; the session always closes. Repositories never commit. The database also enforces unique constraints, and the Unit of Work translates known constraint and stale-write failures into application-facing domain errors to cover concurrent requests.

Document updates use optimistic concurrency. The client sends the `expected_revision` it read; SQLAlchemy also checks the persisted revision when writing. A stale update returns HTTP 409.

## API

| Method and path | Purpose | Success |
| --- | --- | --- |
| `POST /tenants` | Create a tenant | 201 |
| `GET /tenants/{tenant_id}` | Retrieve a tenant | 200 |
| `POST /tenants/{tenant_id}/documents` | Register document metadata | 201 |
| `GET /tenants/{tenant_id}/documents?offset=0&limit=100` | List tenant documents | 200 |
| `GET /documents/{document_id}?tenant_id=...` | Retrieve a tenant-scoped document | 200 |
| `PATCH /documents/{document_id}?tenant_id=...` | Update metadata with an expected revision | 200 |
| `POST /documents/{document_id}/versions?tenant_id=...` | Add a version under the tenant-owned document | 201 |
| `GET /documents/{document_id}/versions?tenant_id=...` | List versions under the tenant-owned document | 200 |

Document-ID routes require `tenant_id`. The application checks the document owner and returns the same 404 when the document is absent or belongs to another tenant, avoiding an ownership disclosure. Authentication is not implemented; callers can still name any tenant ID until a later authentication layer binds identity to tenant context.

All error responses use an `error` object containing a stable code and message. Request validation returns 422, missing resources return 404, and duplicate or stale resources return 409. FastAPI publishes the request/response schemas and endpoint descriptions through OpenAPI.

## Persistence changes

Migration `0002_document_revision` adds the positive document revision used for optimistic concurrency. No other M3 schema changes are needed. Apply it with `uv run alembic upgrade head`; downgrade one migration with `uv run alembic downgrade -1`.
