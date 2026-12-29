# Retrieval

The retrieval API reads the M6 OpenSearch index. The application owns the search, embedding, reranking and tenant context boundaries. The composition root selects the OpenSearch adapter, the existing Sentence Transformers embedding provider and the optional cross encoder. The API loads each configured model once at startup and closes the OpenSearch client at shutdown.

## Search modes

- **Vector** embeds the query with the M6 model and uses OpenSearch k-NN with an inner filter. The model name and revision are added to the filter. The adapter checks the index dimension at startup and the service checks the query vector.
- **Keyword** uses a match query on the indexed text. OpenSearch uses its default BM25 similarity. It does not compute a query embedding.
- **Hybrid** runs both searches concurrently and combines their ranked lists with reciprocal rank fusion. Each distinct chunk contributes 1 / (smoothing + rank) per list, starting at rank 1. Scores are summed and chunks are deduplicated by chunk ID. The raw RRF score is a ranking value and is not a probability.

Each branch returns at most candidate_k results. The service deduplicates, optionally reranks the candidates, and returns at most top_k. When enabled, the local cross encoder scores query and chunk pairs. The response keeps the original retrieval score and provides a separate rerank_score. The cross encoder uses a maximum input length of 512 tokens.

## Tenant context and filters

The endpoint requires a bearer JWT signed with the configured shared secret using HS256. The verifier checks the signature, issuer, audience, expiration, optional not-before time and tenant UUID. It fails closed when the secret is missing. The tenant comes only from the verified token. A tenant ID in the request body is rejected.

For local development, set `ENTERPRISE_RAG_RETRIEVAL_TENANT_AUTH_MODE=local_header` and recreate the API container. Enter the tenant UUID in the `X-Tenant-ID` header in Swagger. No token is required in this mode. This header can be supplied by anyone who can reach the API. The application rejects this mode outside the local environment. Set the mode back to `signed_token` and recreate the API when finished.

The OpenSearch filter always includes tenant_id. It can also include document IDs, document version IDs, processing revision, embedding model and embedding model revision. Vector and hybrid requests require the configured embedding model and revision. The default current_version_only filter requires is_active=true, as maintained by M6.

M6 uses is_active=false for both older and not yet activated chunks. Setting current_version_only=false can therefore include incomplete indexing output. Keep the default for normal use. A future index lifecycle field or authoritative status lookup is needed to distinguish published historical versions from staging data.

M1 through M6 endpoints still use their existing tenant handling. M9 should integrate a trusted identity provider, authorization policies and key rotation across the API. The shared secret must only be held by trusted token issuers and the API. Use TLS and restrict direct OpenSearch access in deployed environments.

## Configuration

Set ENTERPRISE_RAG_RETRIEVAL_ENABLED=true to enable the API outside Compose. Compose enables it by default and installs the indexing extra in the API image. Set ENTERPRISE_RAG_RETRIEVAL_TOKEN_SECRET to a random secret of at least 32 bytes in your local .env or secret manager. No secret is provided by default. The token issuer and audience default to enterprise-rag and enterprise-rag-retrieval.

Retrieval uses the same ENTERPRISE_RAG_EMBEDDING_MODEL, ENTERPRISE_RAG_EMBEDDING_MODEL_REVISION and OpenSearch settings as M6. Configure the limits with ENTERPRISE_RAG_RETRIEVAL_MAX_TOP_K, ENTERPRISE_RAG_RETRIEVAL_MAX_CANDIDATES and ENTERPRISE_RAG_RETRIEVAL_DEFAULT_CANDIDATES. Set ENTERPRISE_RAG_RETRIEVAL_RRF_SMOOTHING to adjust fusion. Set ENTERPRISE_RAG_RERANKING_STRATEGY=cross_encoder to enable reranking. Configure ENTERPRISE_RAG_RERANKING_MODEL, ENTERPRISE_RAG_RERANKING_MODEL_REVISION, ENTERPRISE_RAG_RERANKING_DEVICE and ENTERPRISE_RAG_RERANKING_BATCH_SIZE as needed. Pin the cross encoder revision in deployed environments.

## API

Issue a short-lived token from a trusted issuer with iss, aud, exp and tenant_id claims. For local development, this command signs one using the secret in .env and the supplied tenant UUID. Keep the token private.

```bash
export TENANT_ID='your-tenant-uuid'
TOKEN=$(uv run python - <<'PY'
import base64, hashlib, hmac, json, os, time
from enterprise_rag.config.settings import Settings

settings = Settings()
secret = settings.retrieval_token_secret
if secret is None:
    raise SystemExit("Set the retrieval token secret first")
def encode(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
header = encode({"alg": "HS256", "typ": "JWT"})
payload = encode({"iss": settings.retrieval_token_issuer, "aud": settings.retrieval_token_audience,
                  "exp": int(time.time()) + 3600, "tenant_id": os.environ["TENANT_ID"]})
signature = hmac.new(secret.get_secret_value().encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
print(f"{header}.{payload}." + base64.urlsafe_b64encode(signature).decode().rstrip("="))
PY
)
curl -X POST http://localhost:8000/retrieval/search \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"query":"holiday policy","search_mode":"hybrid","top_k":5,"candidate_k":30}'
```

Optional filters are document_ids, document_version_ids, processing_revision, embedding_model, embedding_model_revision and current_version_only. Results contain chunk and document identifiers, text, source metadata, model metadata, score, score_type and optional rerank_score. X-Correlation-ID is accepted when it contains up to 100 letters, digits, dots, underscores or hyphens. A correlation ID is returned in the response.

Missing credentials return 401, invalid input returns 422 and unavailable dependencies or missing authentication configuration return 503. An empty match returns an empty results list.

## Limitations

Model loading increases API startup time and memory use. Cross encoder inference is optional and requires a model download when first enabled. The shared secret verifier does not provide identity management or key rotation. Local OpenSearch security is disabled for development. Managed AWS OpenSearch and GPU inference require deployment verification. Retrieval does not generate answers or citations.
