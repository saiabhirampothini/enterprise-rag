# ADR 0007: Put document bytes behind an object storage port

- Status: Accepted
- Date: 2026-12-28

## Context

Document versions need durable file bytes, but application and domain layers must not depend on a cloud SDK or provider-specific storage types.

## Decision

The application defines an `ObjectStorage` protocol. An S3 adapter implements it with boto3 and works with LocalStack in development or AWS through composition-root configuration. Database records keep a storage key and file metadata; HTTP responses omit the key.

## Consequences

The upload use case is testable with a fake port. S3 writes and database commits are not atomic, so database failure triggers best-effort deletion. Uploads use file-object transfer rather than an application bytes copy. M4 applies configured MIME and byte limits; content inspection remains future work.
