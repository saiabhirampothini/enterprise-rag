"""JSON structured logging configuration."""

import json
import logging
import logging.config
from datetime import UTC, datetime
from typing import Any


class JsonFormatter(logging.Formatter):
    """Render standard log records as one JSON object per line."""

    _safe_fields = (
        "event_id",
        "correlation_id",
        "tenant_id",
        "document_id",
        "document_version_id",
        "processing_revision",
        "attempt_count",
        "chunk_count",
        "failure_code",
        "failure_type",
        "sqs_message_id",
        "approximate_receive_count",
        "worker_concurrency",
        "embedding_model",
        "embedding_model_revision",
        "index_name",
        "indexed_chunk_count",
        "failed_chunk_count",
        "failure_reasons",
        "stage",
        "latency_ms",
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for field_name in self._safe_fields:
            if field_name in record.__dict__:
                payload[field_name] = record.__dict__[field_name]
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    """Configure a single JSON stream handler without logging configuration values."""
    logging.basicConfig(
        level=level.upper(),
        format="%(message)s",
        force=True,
    )
    for handler in logging.getLogger().handlers:
        handler.setFormatter(JsonFormatter())
    # HTTP client logs can contain signed model download URLs.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)
