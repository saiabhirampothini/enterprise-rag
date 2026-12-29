"""Independent executable entrypoint for the document ingestion worker."""

import asyncio
import logging
import signal

from enterprise_rag.container import Container, configure_container

logger = logging.getLogger(__name__)


async def run_worker() -> None:
    container = Container()
    configure_container(container)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for handled_signal in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(handled_signal, stop_event.set)
    try:
        await container.init_resources()
        readiness = await container.readiness_service()
        if not await readiness.is_ready():
            raise RuntimeError("Database connectivity check failed during worker startup")
        worker = await container.ingestion_worker()
        await worker.run(stop_event)
    finally:
        await container.shutdown_resources()


def main() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Worker interrupted")


if __name__ == "__main__":
    main()
