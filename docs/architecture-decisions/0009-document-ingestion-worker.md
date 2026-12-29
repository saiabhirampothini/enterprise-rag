# ADR 0009: Process document versions in a separate idempotent worker

- Status: Accepted
- Date: 2026-12-28

## Context

Document upload must remain responsive and must not perform parsing or chunking inside FastAPI. SQS delivery is at least once, and M6 needs durable extracted chunks without coupling the domain to parser or cloud SDK details.

## Decision

Run a separate asynchronous process that long-polls SQS through an application-owned consumer port. It reuses the existing S3 object storage port, validates event references against PostgreSQL, and selects PDF, DOCX, or TXT parser strategies in infrastructure. It preprocesses and recursively chunks text, then writes deterministic JSONL artifacts to S3. PostgreSQL records one processing row per document version and processing revision, with state, attempt count, leases, timestamps, and artifact metadata. The worker acknowledges SQS only after completion or an idempotent completed check. Failures remain for redelivery and DLQ handling.

## Consequences

API requests do not wait for document parsing. Duplicate deliveries are protected by database uniqueness, row locking, leases, attempt tokens, and deterministic artifact keys. S3/PostgreSQL writes remain non-atomic; retries safely overwrite deterministic artifacts, while orphan cleanup is not provided in M5. The chunk artifact is the durable handoff to M6; M5 does not add embeddings or search indexing.
