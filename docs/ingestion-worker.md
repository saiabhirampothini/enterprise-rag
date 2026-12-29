# Document ingestion worker

M5 runs an asynchronous worker process independently from FastAPI. The worker is started with `python -m enterprise_rag.worker_entrypoint`, uses the existing DI container and S3/SQS clients, and handles SIGINT/SIGTERM by stopping intake and draining work already received. Compose runs it as `ingestion-worker`.

## Message lifecycle

The worker long-polls SQS using the configured wait time, receives up to its available concurrency (SQS caps one receive at ten), and starts one task per message. SQS visibility is extended periodically while a task is active, and the PostgreSQL processing lease is renewed with it. The worker deletes a message only when processing completed or PostgreSQL and S3 confirm that the same processing revision is already complete. Invalid messages, transient errors, permanent document failures, and active duplicate claims are left for SQS redrive. The queue moves messages to its dead-letter queue after five receives.

Messages use the M4 `document.ingestion_requested` schema. The consumer validates the event type, schema version, UUID references, storage key, and correlation ID. M5 supports schema version 1. Unknown or malformed schemas are logged by message ID and receive count only, then left for the queue's redrive policy.

## Document retrieval and parsing

Before reading S3, the use case verifies in PostgreSQL that the tenant owns the document, the version belongs to the document, and the message storage key matches that version. It downloads to a temporary file and cleans that file when processing ends. Parser selection is a strategy registry based on the persisted content type and file extension:

- PDF uses `pypdf`, preserving page numbers.
- DOCX uses `python-docx`, preserving heading context, paragraph order, and table rows.
- TXT uses strict UTF-8 decoding.

Malformed files, empty extraction, and unsupported formats are permanent document failures. The state stores a stable failure code without source text or exception details. Text preprocessing normalizes Unicode, removes control characters, trims repeated spaces, and preserves paragraph boundaries.

## Chunking and artifacts

The initial strategy is recursive character chunking. It prefers paragraph, newline, and word boundaries, then falls back to the configured character size. Overlap and chunk size are configurable. Chunk indices follow source order; page, heading, paragraph, or table metadata is retained where available. Chunk IDs are UUIDv5 values derived from the document version, processing revision, index, and text hash.

The worker writes one JSONL artifact to S3 at a deterministic version/revision key. Each row includes chunk ID/index/text, tenant/document/version IDs, source metadata, and processing revision. Chunk text is not duplicated into PostgreSQL by M5; PostgreSQL stores artifact location, chunk count, state, attempts, lease and timestamps. Embeddings and indexing remain M6 work.

## State, retries, and idempotency

`document_processings` stores one row for each `(document_version_id, processing_revision)`, protected by a unique constraint and row-level locking. Its states are `pending`, `processing`, `completed`, and `failed`. A claim increments `attempt_count` and obtains a lease. Failed or expired work may be claimed again. Optimistic revision checks prevent a stale attempt from overwriting a newer attempt's completion or failure state.

SQS delivery is at least once. Completed work is acknowledged only when its artifact still exists. Reprocessing a completed record whose artifact is missing reclaims the same durable row. Artifact keys are deterministic, so a crash after S3 upload but before PostgreSQL completion overwrites the same object on retry instead of creating duplicate artifacts. A crash before database completion leaves the message unacknowledged; SQS redelivery and lease expiry recover it.

Permanent processing errors are recorded as `failed` and left in SQS, so the queue still applies its configured receive limit and DLQ policy. Retryable storage/database errors also remain unacknowledged. No failed message is manually deleted.

## Consistency limits

S3 and PostgreSQL do not share a transaction. A deterministic artifact key makes a retry safe after an upload/commit boundary failure, but an orphan artifact can remain if a failure occurs after upload and before any processing record is committed. M5 has no orphan sweeper or transactional outbox. SQS and PostgreSQL likewise have no distributed transaction; durable processing state and idempotent artifact writes make redelivery safe.

## M5 and M6

M5 ends after text extraction, preprocessing, chunking, and durable artifact persistence. It does not generate embeddings, index chunks, search, retrieve, rerank, or call an LLM. M6 can read the JSONL artifact and add those responsibilities.
