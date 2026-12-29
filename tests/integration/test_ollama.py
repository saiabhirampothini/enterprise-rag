"""Optional live Ollama generation check."""

import os

import httpx
import pytest

from enterprise_rag.application.rag_ports import ChatMessage
from enterprise_rag.infrastructure.ollama import OllamaLLM

url = os.getenv("TEST_OLLAMA_URL")
model = os.getenv("TEST_OLLAMA_MODEL", "qwen2.5:3b")
pytestmark = pytest.mark.skipif(not url, reason="Set TEST_OLLAMA_URL to run live Ollama checks")


@pytest.mark.asyncio
async def test_local_model_generates_text():
    async with httpx.AsyncClient(base_url=url, timeout=180) as client:
        tags = await client.get("/api/tags")
        tags.raise_for_status()
        if model not in {item["name"] for item in tags.json()["models"]}:
            pytest.skip("Configured Ollama model is not installed")
        result = await OllamaLLM(client, model, 0, 32, 2048).generate(
            (ChatMessage("user", "Reply with the word ready."),)
        )
        assert result.text.strip()
        assert result.model
