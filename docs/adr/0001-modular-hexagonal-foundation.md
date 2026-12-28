# ADR 0001: Modular hexagonal foundation

- Status: Accepted for M1
- Date: 2026-12-28

## Context

The platform needs a small, testable starting point that can grow into enterprise RAG without coupling business behavior to HTTP or infrastructure. M1 has no database, model, or cloud integration to select.

## Decision

Use a src-based Python package with an API adapter, an application service for readiness, typed settings, and a composition root. Keep the initial application boundary constructor-injected. FastAPI routes adapt HTTP requests to application services. Runtime dependencies are assembled by a dependency-injector declarative container.

## Consequences

The HTTP layer can be tested through ASGI without external services. New domain and infrastructure modules should be added when an actual M2 capability creates a boundary; no placeholder adapters are created in M1. Cloud settings exist for later AWS adapters, but credentials and clients are not created here.
