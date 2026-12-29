"""Independent SQS polling worker for document indexing requests."""

import asyncio
import logging

from enterprise_rag.application.errors import InvalidIngestionMessage, MessageConsumeFailure
from enterprise_rag.application.indexing import DocumentIndexingService, PermanentIndexingFailure
from enterprise_rag.application.ingestion_messages import DocumentIndexingEvent
from enterprise_rag.application.ports import MessageConsumer, ReceivedMessage

logger = logging.getLogger(__name__)


class IndexingWorker:
    def __init__(
        self,
        *,
        consumer: MessageConsumer,
        indexing: DocumentIndexingService,
        concurrency: int,
        wait_seconds: int,
        visibility_timeout: int,
    ) -> None:
        self._consumer = consumer
        self._indexing = indexing
        self._concurrency = concurrency
        self._wait_seconds = wait_seconds
        self._visibility_timeout = visibility_timeout

    async def run(self, stop_event: asyncio.Event) -> None:
        tasks: set[asyncio.Task[None]] = set()
        logger.info(
            "Document indexing worker started", extra={"worker_concurrency": self._concurrency}
        )
        try:
            while not stop_event.is_set():
                tasks = {task for task in tasks if not task.done()}
                available = self._concurrency - len(tasks)
                if available <= 0:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    continue
                receive = asyncio.create_task(
                    self._consumer.receive_messages(
                        max_messages=min(10, available),
                        wait_seconds=self._wait_seconds,
                        visibility_timeout=self._visibility_timeout,
                    )
                )
                stopped = asyncio.create_task(stop_event.wait())
                done, _ = await asyncio.wait(
                    {receive, stopped}, return_when=asyncio.FIRST_COMPLETED
                )
                if stopped in done:
                    receive.cancel()
                    await asyncio.gather(receive, return_exceptions=True)
                    break
                stopped.cancel()
                await asyncio.gather(stopped, return_exceptions=True)
                try:
                    messages = receive.result()
                except MessageConsumeFailure:
                    logger.warning("Indexing queue receive failed; will retry")
                    await asyncio.sleep(1)
                    continue
                tasks.update(asyncio.create_task(self._handle(message)) for message in messages)
        finally:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            logger.info("Document indexing worker stopped")

    async def _handle(self, message: ReceivedMessage) -> None:
        try:
            event = DocumentIndexingEvent.parse_body(message.body)
        except InvalidIngestionMessage:
            logger.warning(
                "Malformed indexing message left for SQS redrive",
                extra={"sqs_message_id": message.message_id},
            )
            return
        heartbeat = asyncio.create_task(self._heartbeat(message, event))
        try:
            count = await self._indexing.process(event)
            await self._consumer.delete_message(message.receipt_handle)
            logger.info(
                "Indexing message acknowledged",
                extra={
                    "sqs_message_id": message.message_id,
                    "event_id": str(event.event_id),
                    "correlation_id": event.correlation_id,
                    "indexed_chunk_count": count,
                },
            )
        except PermanentIndexingFailure as exc:
            logger.error(
                "Indexing message is invalid; leaving for SQS redrive",
                extra={"failure_code": exc.code},
            )
        except Exception as exc:
            logger.warning(
                "Indexing attempt failed; leaving for SQS redelivery",
                extra={"sqs_message_id": message.message_id, "failure_type": type(exc).__name__},
            )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _heartbeat(self, message: ReceivedMessage, event: DocumentIndexingEvent) -> None:
        interval = max(1, self._visibility_timeout // 2)
        while True:
            await asyncio.sleep(interval)
            try:
                await self._consumer.change_visibility(
                    message.receipt_handle, self._visibility_timeout
                )
                await self._indexing.renew_lease(event)
            except Exception as exc:
                logger.warning(
                    "Could not renew indexing visibility or lease",
                    extra={
                        "sqs_message_id": message.message_id,
                        "event_id": str(event.event_id),
                        "failure_type": type(exc).__name__,
                    },
                )
