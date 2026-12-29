# ADR 0011: OpenSearch vector index

- Status: Accepted for M6
- Date: 2026-12-28

## Context

M6 needs durable, tenant-filterable vectors while leaving chunk artifacts in S3 and avoiding embedding vectors in PostgreSQL. The ingestion worker should not require the search service.

## Decision

Use an application-owned `VectorIndexPort` and an infrastructure OpenSearch adapter. Provision one shared versioned index, with tenant ids as keyword fields and tenant plus `is_active` filters in vector search. Use a 384-dimensional `knn_vector` field, cosine similarity, Lucene HNSW (`m=16`, `ef_construction=128`). Create the index only if missing and reject existing dimension mismatches instead of destructive recreation. Configure index name, endpoint, auth, TLS verification, retries, and timeout through settings. Local Compose disables OpenSearch security for development; managed AWS domains use SigV4 credentials and HTTPS.

Index docs use deterministic ids and bulk writes are inspected item-by-item. Indexing status is stored in a separate model-specific PostgreSQL record because one processed artifact may be indexed under more than one model revision.

## Consequences

OpenSearch can be replaced behind the port, and application/domain layers do not import its SDK. Model dimension changes require a new index and explicit cutover. PostgreSQL and OpenSearch are not transactionally coordinated; indexing is at-least-once and idempotent. Local OpenSearch is not configured for exposure outside the developer machine.
