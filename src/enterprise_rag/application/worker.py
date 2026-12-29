"""Long-polling worker orchestration and graceful in-flight draining."""

import asyncio
import logging

from enterprise_rag.application.errors import (
    InvalidIngestionMessage,
    MessageConsumeFailure,
    PermanentIngestionFailure,
    ProcessingAlreadyInProgress,
    RetryableIngestionFailure,
)
from enterprise_rag.application.ingestion import DocumentIngestionService
from enterprise_rag.application.ingestion_messages import DocumentIngestionEvent
from enterprise_rag.application.ports import MessageConsumer, ReceivedMessage

logger = logging.getLogger(__name__)


class IngestionWorker:
    def __init__(
        self,
        *,
        consumer: MessageConsumer,
        ingestion: DocumentIngestionService,
        concurrency: int,
        wait_seconds: int,
        visibility_timeout: int,
    ) -> None:
        self._consumer = consumer
        self._ingestion = ingestion
        self._concurrency = concurrency
        self._wait_seconds = wait_seconds
        self._visibility_timeout = visibility_timeout

    async def run(self, stop_event: asyncio.Event) -> None:
        tasks: set[asyncio.Task[None]] = set()
        logger.info(
            "Document ingestion worker started",
            extra={"worker_concurrency": self._concurrency},
        )
        try:
            while not stop_event.is_set():
                tasks = {task for task in tasks if not task.done()}
                available = self._concurrency - len(tasks)
                if available <= 0:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    continue
                receive_task = asyncio.create_task(
                    self._consumer.receive_messages(
                        max_messages=min(10, available),
                        wait_seconds=self._wait_seconds,
                        visibility_timeout=self._visibility_timeout,
                    )
                )
                stop_task = asyncio.create_task(stop_event.wait())
                done, _ = await asyncio.wait(
                    {receive_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if stop_task in done and stop_event.is_set():
                    if receive_task.done() and not receive_task.cancelled():
                        try:
                            messages = receive_task.result()
                        except MessageConsumeFailure:
                            messages = []
                        tasks.update(
                            asyncio.create_task(self._handle(message))
                            for message in messages[:available]
                        )
                    else:
                        receive_task.cancel()
                        await asyncio.gather(receive_task, return_exceptions=True)
                    break
                stop_task.cancel()
                await asyncio.gather(stop_task, return_exceptions=True)
                try:
                    messages = receive_task.result()
                except MessageConsumeFailure:
                    logger.warning("SQS receive failed; worker will retry")
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=1)
                    except TimeoutError:
                        pass
                    continue
                for message in messages:
                    tasks.add(asyncio.create_task(self._handle(message)))
        finally:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            logger.info("Document ingestion worker stopped")

    async def _handle(self, message: ReceivedMessage) -> None:
        try:
            event = DocumentIngestionEvent.parse_body(message.body)
        except InvalidIngestionMessage:
            logger.warning(
                "Malformed or unsupported ingestion message left for SQS redrive",
                extra={
                    "sqs_message_id": message.message_id,
                    "approximate_receive_count": message.approximate_receive_count,
                },
            )
            return

        heartbeat = asyncio.create_task(self._heartbeat(message, event))
        fields = {
            "sqs_message_id": message.message_id,
            "event_id": str(event.event_id),
            "correlation_id": event.correlation_id,
            "tenant_id": str(event.tenant_id),
            "document_id": str(event.document_id),
            "document_version_id": str(event.document_version_id),
            "approximate_receive_count": message.approximate_receive_count,
        }
        try:
            await self._ingestion.process(event)
            await self._consumer.delete_message(message.receipt_handle)
            logger.info("Ingestion message acknowledged", extra=fields)
        except PermanentIngestionFailure as exc:
            logger.error(
                "Document cannot be processed; leaving message for SQS redrive",
                extra={**fields, "failure_code": exc.failure_code},
            )
        except RetryableIngestionFailure, ProcessingAlreadyInProgress:
            logger.warning("Document processing will retry on SQS redelivery", extra=fields)
        except Exception as exc:
            logger.warning(
                "Ingestion attempt failed; leaving message for SQS redrive",
                extra={**fields, "failure_type": type(exc).__name__},
            )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _heartbeat(self, message: ReceivedMessage, event: DocumentIngestionEvent) -> None:
        interval = max(1, self._visibility_timeout // 2)
        while True:
            await asyncio.sleep(interval)
            try:
                await self._consumer.change_visibility(
                    message.receipt_handle, self._visibility_timeout
                )
                await self._ingestion.renew_lease(event)
            except Exception as exc:
                logger.warning(
                    "Could not renew ingestion visibility or processing lease",
                    extra={
                        "sqs_message_id": message.message_id,
                        "event_id": str(event.event_id),
                        "correlation_id": event.correlation_id,
                        "failure_type": type(exc).__name__,
                    },
                )
