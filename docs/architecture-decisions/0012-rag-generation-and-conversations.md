# ADR 0012 RAG generation and conversations

## Decision

Reuse the M7 retrieval service and cross encoder for RAG. Keep prompt construction,
context budgeting and citation resolution in the application layer. Define an LLM port
and implement Ollama with a shared async HTTP client. Store conversations and messages
through the existing Unit of Work and SQLAlchemy repository conventions.

## Consequences

The API process loads the configured models once. Generation depends on a reachable
Ollama model. Reranking can be disabled or explicitly configured to fall back to RRF
after a runtime failure. A conservative byte estimate bounds context without requiring
a model specific tokenizer.

Conversation writes use short transactions and check the last message before saving
an answer. Failed generation can leave a user message without an answer. Citation
validation checks reference membership and does not establish factual faithfulness.

Local tenant headers remain a development convenience. Production identity,
authorization and operational controls are future work.
