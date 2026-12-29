# RAG generation and conversations

## Architecture

The API resolves a tenant through the existing M7 tenant context boundary. The RAG application service calls the existing retrieval service, builds bounded context and a versioned prompt, calls the LLM port, and resolves source references. Infrastructure supplies the OpenSearch, Sentence Transformers, Ollama and SQLAlchemy adapters through the composition root.

The ingestion path remains upload, S3, SQS, parsing and chunking, followed by embedding and OpenSearch indexing. The indexing worker activates the completed version. RAG searches active chunks only.

Hybrid retrieval runs vector and BM25 searches with 30 candidates each by default. RRF combines them into up to 20 candidates with smoothing 60. The cross encoder scores those candidates in batches and the service returns the top 5. Scores from the cross encoder and RRF are distinct ranking values, not probabilities. Set `ENTERPRISE_RAG_RAG_RERANKING_ENABLED=false` to disable RAG reranking. A request can disable it with `rerank=false`. The M7 retrieval endpoint retains its own reranker configuration.

Reranker failures return an unavailable response by default. Set `ENTERPRISE_RAG_RAG_RERANKING_FALLBACK=true` to use RRF order after a runtime reranking failure in hybrid mode. The failure is logged. Model initialization failures still prevent startup when reranking is enabled.

## Context and citations

Context is assembled in relevance order, deduplicated by chunk ID and assigned request local numeric references. The builder estimates tokens using UTF-8 bytes plus per-message and template overhead. It reserves the configured output allowance and includes the system prompt, question and bounded recent history in its budget. A chunk can be shortened to fit. This estimate is conservative for typical tokenizers, but is not an exact model tokenizer.

The prompt separates system instructions, recent messages, source blocks and the question. Source text is encoded as data. Prompt instructions alone cannot guarantee protection from prompt injection.

The service resolves only numeric references present in the context sent to the model. An unknown reference returns HTTP 502. Missing source fields remain null. Valid references do not establish factual faithfulness. An empty retrieval returns an insufficient information response without calling the model.

## Conversations

Conversations and messages are stored in PostgreSQL using the repository and Unit of Work boundaries. Migration `0006_conversations` adds both tables and stores resolved citations as JSONB. Access is scoped to the tenant.

A user message is committed before generation. No database session is held during retrieval or inference. The assistant message is committed afterward. If generation fails, the user message remains in history. If another turn was appended before generation finished, the assistant write returns HTTP 409. Storage failures return HTTP 503. Retrying a failed turn creates another user message.

Recent messages are bounded by count and token estimate. Set `rewrite=true` on a conversation turn to generate a standalone search query from recent history. Rewriting is off by default and adds an LLM request.

## Local setup

Install Docker and use the project `.env` for local settings. For the optional Ollama container, set `ENTERPRISE_RAG_OLLAMA_BASE_URL=http://ollama:11434` in `.env`, then run

```bash
docker compose --profile ollama up -d ollama
docker compose exec ollama ollama pull qwen2.5:3b
docker compose build
docker compose up -d postgres localstack opensearch
docker compose run --rm api uv run --no-sync alembic upgrade head
docker compose up -d
```

Alternatively run Ollama on the host, pull the model there and use `http://host.docker.internal:11434` for the API container. For a host Python process use `http://localhost:11434`. Ollama is not required for health checks or document ingestion. Generation returns HTTP 503 if the model or service is unavailable.

Configure the model with `ENTERPRISE_RAG_LLM_MODEL`, temperature with `ENTERPRISE_RAG_LLM_TEMPERATURE`, output limit with `ENTERPRISE_RAG_LLM_MAX_OUTPUT_TOKENS`, context window with `ENTERPRISE_RAG_LLM_CONTEXT_WINDOW` and timeout with `ENTERPRISE_RAG_LLM_TIMEOUT_SECONDS`. Candidate counts, history limits and reranking settings are listed in `.env.example`. The HTTP client is reused and closed during application shutdown.

## API examples

In local header mode, enter the tenant UUID in `X-Tenant-ID` in Swagger. Signed token mode uses the existing bearer credential. Local header mode trusts anyone who can access the API and is unsuitable for public deployment.

```bash
curl -X POST http://localhost:8000/rag/query \
  -H 'X-Tenant-ID: YOUR_TENANT_UUID' \
  -H 'Content-Type: application/json' \
  -d '{"query":"How many days of annual leave are provided?","search_mode":"hybrid","top_k":5}'
```

Create a conversation with `POST /conversations` and a body such as `{"title":"Leave policy"}`. List conversations with `GET /conversations`. Read messages in chronological order with `GET /conversations/{id}/messages`. Use offset and limit to page through history. Send a turn to `POST /conversations/{id}/messages` with `{"query":"What about contractors?","rewrite":true}`. Responses include resolved citations and model usage when available.

The request can filter document IDs, version IDs, processing revision and embedding metadata. RAG always filters active versions. The existing M6 index records filenames when available and may lack source URIs.

## Verification and limits

Unit tests use deterministic model and search substitutes. Set `TEST_OLLAMA_URL` and optionally `TEST_OLLAMA_MODEL` for live generation checks. The opt-in smoke test uses `RAG_E2E_API_URL` and creates a tenant and uploaded document in that stack. It requires local header mode.

The smoke test checks the functional pipeline and citation references. It does not establish semantic answer quality. Model downloads, memory use and generation latency depend on the machine. M9 should replace local tenant trust with authenticated authorization. M10 can add evaluation, operational limits and deployment hardening.
