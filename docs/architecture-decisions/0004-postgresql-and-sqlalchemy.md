# ADR 0004: PostgreSQL and SQLAlchemy persistence

- Status: Accepted
- Date: 2026-12-28

## Context

M2 needs durable tenant and document metadata, enforceable relational invariants, asynchronous I/O, and a migration path. Future search vectors live outside PostgreSQL.

## Decision

Use PostgreSQL with SQLAlchemy 2 typed declarative mappings and the asyncpg driver. Keep domain dataclasses separate from ORM mappings. Use SQLAlchemy Core statements inside persistence adapters and Alembic revisions for production schema evolution. Use UUID primary keys, explicit foreign keys, checks, uniqueness, and targeted indexes. Store no embeddings in PostgreSQL.

## Consequences

Relational constraints protect tenant/document/version/chunk identity even when application code has a bug or multiple workers race. SQLAlchemy provides async pooling and transaction support while repository mapping keeps ORM concerns in infrastructure. PostgreSQL and asyncpg are required for production and integration tests. Tests may use SQLite for fast API lifecycle checks, but database constraint integration tests must use a dedicated PostgreSQL database.
