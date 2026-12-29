"""Independent executable entrypoint for the embedding and indexing worker."""

import asyncio
import logging
import signal

from enterprise_rag.container import (
    Container,
    configure_container,
    initialize_resources,
    shutdown_resources,
)

logger = logging.getLogger(__name__)
INDEXING_RESOURCES = (
    "logging",
    "database_engine",
    "s3_client",
    "sqs_client",
    "embedding_model_resource",
    "opensearch_client",
)


async def run_worker() -> None:
    container = Container()
    configure_container(container)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for handled_signal in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(handled_signal, stop_event.set)
    try:
        await initialize_resources(container, INDEXING_RESOURCES)
        readiness = await container.readiness_service()
        if not await readiness.is_ready():
            raise RuntimeError("Database connectivity check failed during indexing worker startup")
        index = container.vector_index()
        model = container.embedding_provider()
        await index.ensure_index(model.dimension)
        worker = await container.indexing_worker()
        await worker.run(stop_event)
    finally:
        await shutdown_resources(container, INDEXING_RESOURCES)


def main() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Indexing worker interrupted")


if __name__ == "__main__":
    main()
