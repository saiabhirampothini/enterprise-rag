FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
ARG WITH_INDEXING=0
COPY pyproject.toml uv.lock README.md alembic.ini ./
RUN pip install --no-cache-dir uv
RUN if [ "$WITH_INDEXING" = "1" ]; then \
      uv sync --frozen --no-dev --extra indexing --no-install-project; \
    else uv sync --frozen --no-dev --no-install-project; fi
COPY src ./src
COPY migrations ./migrations
RUN if [ "$WITH_INDEXING" = "1" ]; then \
      uv sync --frozen --no-dev --extra indexing; \
    else uv sync --frozen --no-dev; fi

EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "enterprise_rag.main:app", "--host", "0.0.0.0", "--port", "8000"]
