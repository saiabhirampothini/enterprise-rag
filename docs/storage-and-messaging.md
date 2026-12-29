# Object storage and messaging

M4 stores uploaded document bytes in S3-compatible object storage and publishes an ingestion request to SQS. The application depends on `ObjectStorage` and `MessagePublisher` protocols. S3 and SQS adapters use boto3 and run blocking SDK operations through `asyncio.to_thread`. Clients are created at startup and closed at shutdown.

## Upload flow

`POST /documents/{document_id}/versions/upload?tenant_id={tenant_id}` accepts multipart fields `version_number` and `file`. The use case checks tenant ownership and duplicate version numbers, validates MIME type and configured size, calculates a SHA-256 checksum, writes the object under a tenant/document/version-scoped key, persists the document version, then publishes a `document.ingestion_requested` event. The event contains IDs, storage key, schema version, timestamp, and correlation ID. It never contains uploaded bytes or credentials. The HTTP response does not expose the storage key.

## Failure behavior

The object write happens before the database commit. If version persistence fails, object deletion is attempted; cleanup failure is logged with document and tenant IDs only. If message publication fails after the commit, the API returns 503 while the object and version remain. A transactional outbox or reconciliation worker is a future reliability improvement. The SQS queue has a dead-letter queue after five receives; M4 does not include a consumer.

## LocalStack

`docker compose up --build` starts LocalStack with S3 and SQS. The executable ready hook creates the document bucket, `document-ingestion`, and `document-ingestion-dlq`. M5 adds a separate consumer process; see [ingestion worker](ingestion-worker.md). Configure the API endpoint as `http://localstack:4566` inside Compose and `http://localhost:4566` for a local host process. Queue URLs use LocalStack's path strategy.

## DI lifecycle

`Selector` chooses the LocalStack or AWS endpoint URL. Each boto3 client is a `Resource` because it is shared across requests and must close during shutdown. S3 and SQS adapters are `Factory` providers; they are lightweight wrappers around the lifetime client resources. Upload and document services are also `Factory` providers. Settings remain a `Singleton` per container.
