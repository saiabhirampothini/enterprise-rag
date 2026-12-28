# ADR 0005: Repository and Unit of Work boundaries

- Status: Accepted
- Date: 2026-12-28

## Context

Document use cases need persistence without depending on SQLAlchemy, and multi-record operations need one clear transaction owner.

## Decision

Define focused repository Protocols in the domain package. Implement one SQLAlchemy adapter per repository. Keep domain-to-ORM mapping in those adapters. Define a Unit of Work Protocol for application use cases and implement it with one AsyncSession shared across tenant, document, version, and chunk repositories. The UoW owns commit, rollback, and session close. Repository methods never commit.

## Consequences

Application services can use fake repository/UoW implementations in unit tests. Multi-repository changes are atomic. Explicit commit makes transaction ownership visible at each use case. A UoW exited without commit rolls back; exceptions roll back and always close the session. This keeps session lifetime scoped to one operation and avoids a global mutable AsyncSession.
