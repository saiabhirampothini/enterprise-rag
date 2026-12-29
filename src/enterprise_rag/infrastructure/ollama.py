"""Ollama chat adapter with a reusable HTTP client."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from enterprise_rag.application.rag_ports import ChatMessage, Generation, LLMUnavailable


@asynccontextmanager
async def ollama_client_resource(base_url: str, timeout: int) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout) as client:
        yield client


class OllamaLLM:
    def __init__(
        self,
        client: httpx.AsyncClient,
        model: str,
        temperature: float,
        max_output_tokens: int,
        context_window: int,
    ) -> None:
        self._client = client
        self._model = model
        self._options = {
            "temperature": temperature,
            "num_predict": max_output_tokens,
            "num_ctx": context_window,
        }

    async def generate(self, messages: tuple[ChatMessage, ...]) -> Generation:
        try:
            response = await self._client.post(
                "/api/chat",
                json={
                    "model": self._model,
                    "stream": False,
                    "options": self._options,
                    "messages": [
                        {"role": message.role, "content": message.content} for message in messages
                    ],
                },
            )
            response.raise_for_status()
            data = response.json()
            content = data["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Empty model response")
            return Generation(
                content,
                str(data.get("model") or self._model),
                _count(data.get("prompt_eval_count")),
                _count(data.get("eval_count")),
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LLMUnavailable("Language model is unavailable") from exc


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None
