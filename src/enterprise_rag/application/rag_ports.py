"""Language model and prompt contracts."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class Generation:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMPort(Protocol):
    async def generate(self, messages: tuple[ChatMessage, ...]) -> Generation: ...


class LLMUnavailable(Exception):
    """The model provider could not complete the request."""
