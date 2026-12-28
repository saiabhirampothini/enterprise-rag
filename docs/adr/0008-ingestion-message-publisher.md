# ADR 0008: Publish ingestion requests through a message port

- Status: Accepted
- Date: 2026-12-28

## Context

Upload completion should notify a future ingestion worker without placing SQS dependencies in API routes or the document domain.

## Decision

The application defines a `MessagePublisher` protocol and publishes a versioned metadata-only `document.ingestion_requested` event after the document version is committed. The SQS adapter uses a configured queue. A failed publish returns a service-unavailable response; the committed version and object remain available for retry or reconciliation.

## Consequences

The database and SQS write are not atomic. A transactional outbox is a future reliability improvement if ingestion dispatch needs guaranteed delivery. M4 provisions an SQS dead-letter queue but intentionally adds no consumer or processing workflow.
