"""Conversation persistence boundary."""

from typing import Protocol
from uuid import UUID

from enterprise_rag.domain.conversations import Conversation, Message


class ConversationRepository(Protocol):
    async def add(self, conversation: Conversation) -> None: ...

    async def get(
        self, tenant_id: UUID, conversation_id: UUID, *, for_update: bool = False
    ) -> Conversation | None: ...

    async def list_for_tenant(
        self, tenant_id: UUID, offset: int, limit: int
    ) -> list[Conversation]: ...

    async def messages(self, conversation_id: UUID, limit: int | None = None) -> list[Message]: ...

    async def list_messages(
        self, conversation_id: UUID, offset: int, limit: int
    ) -> list[Message]: ...

    async def append(self, message: Message, *, expected_last_id: UUID | None) -> bool: ...
