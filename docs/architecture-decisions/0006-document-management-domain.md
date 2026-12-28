# ADR 0006: Document management domain and API

- Status: Accepted
- Date: 2026-12-28

## Context

M3 needs usable tenant and document metadata operations while preserving the M2 repository and Unit of Work boundaries. Document updates may race across requests, and endpoints with globally addressed document IDs need an explicit tenant scope.

## Decision

Keep Tenant, Document, DocumentVersion, and DocumentChunk as plain domain dataclasses; use an immutable `TenantSlug` value object for slug normalization and validation. Use focused domain repository Protocols, request-independent application command dataclasses, and one constructor-injected `DocumentManagementService`. The service verifies tenant ownership and duplicate identifiers before staging changes in one Unit of Work. API routes validate/translate HTTP payloads and delegate without business logic. Document-ID endpoints require a tenant ID query parameter and conceal ownership mismatches as 404. Metadata updates require an expected revision, backed by SQLAlchemy optimistic versioning and an Alembic revision column. Central exception handlers map domain/application failures to consistent HTTP error objects.

## Consequences

Business rules can be tested without HTTP or a database. Database constraints still protect concurrent duplicate inserts, and version checks prevent silent overwrites. The API makes tenant scope explicit but does not authenticate callers; an authentication layer must later establish which tenant IDs each caller may use. M3 stores metadata and version checksums only and does not start ingestion or indexing.
