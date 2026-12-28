# Enterprise RAG Platform

M1 establishes the Python/FastAPI foundation. It has health and readiness endpoints, typed environment settings, structured JSON logs, explicit application lifecycle, and an initial test suite. It does not include database or RAG behavior.

## Requirements

- Python 3.14
- uv

## Local development

```sh
uv sync --group dev
cp .env.example .env
uv run uvicorn enterprise_rag.main:app --reload
```

The API listens on `http://localhost:8000`. `GET /health` checks HTTP process health. `GET /ready` returns 200 after startup and 503 before startup or during shutdown.

## Configuration

Settings use the `ENTERPRISE_RAG_` prefix and can be set in the environment or `.env`. `ENTERPRISE_RAG_ENVIRONMENT` accepts `local`, `test`, or `aws`. AWS region, named profile, and optional endpoint fields are available for future infrastructure adapters; M1 does not create AWS clients or require credentials.

## Dependency lifecycle

- `Configuration`: projects the validated Pydantic settings into the DI graph.
- `Singleton`: one settings object per application container.
- `Resource`: configures JSON logging at lifespan startup and participates in explicit resource shutdown.
- `Factory`: not used in M1 because there are no transient services to construct.
- `Selector`: intentionally not used in M1 because there are no alternate infrastructure implementations to choose between.

## Checks

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Docker

```sh
docker compose up --build
```

Compose exposes port 8000 and probes `/ready`. No secrets are included in the image or example environment file.
