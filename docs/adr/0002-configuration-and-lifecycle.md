# ADR 0002: Configuration and lifecycle ownership

- Status: Accepted for M1
- Date: 2026-12-28

## Context

Configuration, logging, and readiness need explicit ownership and testable startup and shutdown behavior.

## Decision

Use Pydantic Settings to load environment values, including local, test, and AWS environment labels and optional AWS region/profile/endpoint fields. A singleton settings provider owns the settings instance; a dependency-injector Configuration provider exposes its values to the graph. A Resource provider initializes structured logging during FastAPI lifespan startup and is shut down with the application. FastAPI app state records whether its own lifespan has completed startup and remains active.

## Consequences

Settings are read once per container. Logging is configured once per application lifespan and does not serialize settings or secrets. Readiness is local to the ASGI app lifecycle and has no separate application service until it needs to coordinate actual dependencies. AWS selection is deferred until an AWS adapter exists, so M1 contains no artificial backend selector or credentials dependency.
