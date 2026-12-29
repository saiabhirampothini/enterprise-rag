"""Conversation use cases with short transactions around external inference."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from inspect import isawaitable
from uuid import UUID

from enterprise_rag.application.ports import UnitOfWork
from enterprise_rag.application.rag import RagResult, RagService
from enterprise_rag.application.rag_ports import ChatMessage
from enterprise_rag.domain.conversations import Conversation, Message, MessageRole
from enterprise_rag.domain.documents import Tenant
from enterprise_rag.domain.errors import TenantNotFound
from enterprise_rag.domain.retrieval import RetrievalFilters, SearchMode, TenantContext

logger = logging.getLogger(__name__)


class ConversationNotFound(Exception):
    """The conversation is absent or belongs to another tenant."""


class ConversationConflict(Exception):
    """Another turn was appended while generation was in progress."""


class ConversationPersistenceError(Exception):
    """Conversation persistence failed."""


@dataclass(frozen=True)
class ConversationAnswer:
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    result: RagResult


class ConversationService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork | Awaitable[UnitOfWork]],
        rag: RagService,
        history_messages: int,
    ) -> None:
        self._uow = uow_factory
        self._rag = rag
        self._history_messages = history_messages

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[UnitOfWork]:
        try:
            unit = self._uow()
            if isawaitable(unit):
                unit = await unit
            async with unit as uow:
                yield uow
        except ConversationNotFound, ConversationConflict, TenantNotFound:
            raise
        except Exception as exc:
            logger.warning(
                "Conversation persistence failed", extra={"failure_type": type(exc).__name__}
            )
            raise ConversationPersistenceError("Conversation persistence failed") from exc

    async def create(self, tenant: TenantContext, title: str) -> Conversation:
        conversation = Conversation.create(tenant.tenant_id, title)
        async with self._transaction() as uow:
            existing: Tenant | None = await uow.tenants.get(tenant.tenant_id)
            if existing is None:
                raise TenantNotFound("Tenant not found")
            await uow.conversations.add(conversation)
            await uow.commit()
        return conversation

    async def list(self, tenant: TenantContext, offset: int, limit: int) -> list[Conversation]:
        async with self._transaction() as uow:
            return await uow.conversations.list_for_tenant(tenant.tenant_id, offset, limit)

    async def history(
        self, tenant: TenantContext, conversation_id: UUID, limit: int, offset: int = 0
    ) -> list[Message]:
        async with self._transaction() as uow:
            if await uow.conversations.get(tenant.tenant_id, conversation_id) is None:
                raise ConversationNotFound()
            return await uow.conversations.list_messages(conversation_id, offset, limit)

    async def respond(
        self,
        tenant: TenantContext,
        conversation_id: UUID,
        query: str,
        correlation_id: str,
        *,
        mode: SearchMode,
        top_k: int,
        rerank: bool | None,
        filters: RetrievalFilters,
        rewrite: bool,
    ) -> ConversationAnswer:
        if not query.strip() or len(query) > 2000:
            raise ValueError("Invalid query")
        async with self._transaction() as uow:
            if (
                await uow.conversations.get(tenant.tenant_id, conversation_id, for_update=True)
                is None
            ):
                raise ConversationNotFound()
            previous = await uow.conversations.messages(conversation_id, self._history_messages)
            user = Message.create(conversation_id, MessageRole.USER, query)
            if not await uow.conversations.append(
                user, expected_last_id=previous[-1].id if previous else None
            ):
                raise ConversationConflict()
            await uow.commit()
        # No database session is held during retrieval or model inference.
        history = tuple(ChatMessage(message.role.value, message.content) for message in previous)
        result = await self._rag.answer(
            query,
            tenant,
            correlation_id,
            mode=mode,
            top_k=top_k,
            rerank=rerank,
            filters=filters,
            history=history,
            rewrite=rewrite,
        )
        assistant = Message.create(
            conversation_id, MessageRole.ASSISTANT, result.answer, result.citations
        )
        async with self._transaction() as uow:
            if (
                await uow.conversations.get(tenant.tenant_id, conversation_id, for_update=True)
                is None
            ):
                raise ConversationNotFound()
            if not await uow.conversations.append(assistant, expected_last_id=user.id):
                raise ConversationConflict()
            await uow.commit()
        return ConversationAnswer(conversation_id, user.id, assistant.id, result)
