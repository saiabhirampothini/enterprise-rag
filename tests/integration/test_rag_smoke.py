"""Opt-in local smoke test. Creates a tenant and document in the target stack."""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest

url = os.getenv("RAG_E2E_API_URL")
pytestmark = pytest.mark.skipif(not url, reason="Set RAG_E2E_API_URL for the local RAG smoke test")


@pytest.mark.asyncio
async def test_upload_to_cited_answer():
    async with httpx.AsyncClient(base_url=url, timeout=180) as client:
        slug = f"rag-smoke-{uuid4().hex[:12]}"
        response = await client.post("/tenants", json={"name": "RAG smoke", "slug": slug})
        response.raise_for_status()
        tenant_id = response.json()["id"]
        response = await client.post(
            f"/tenants/{tenant_id}/documents",
            json={"external_id": slug, "title": "Leave policy", "source_uri": "upload://smoke"},
        )
        response.raise_for_status()
        document_id = response.json()["id"]
        response = await client.post(
            f"/documents/{document_id}/versions/upload",
            params={"tenant_id": tenant_id},
            data={"version_number": "1"},
            files={
                "file": ("leave-policy.txt", b"Annual leave is 20 days per year.", "text/plain")
            },
        )
        response.raise_for_status()
        headers = {"X-Tenant-ID": tenant_id}
        for _ in range(90):
            response = await client.post(
                "/retrieval/search",
                headers=headers,
                json={
                    "query": "annual leave",
                    "search_mode": "hybrid",
                    "document_ids": [document_id],
                },
            )
            response.raise_for_status()
            if response.json()["results"]:
                break
            await asyncio.sleep(2)
        else:
            pytest.fail("Uploaded document did not become searchable")
        response = await client.post(
            "/rag/query",
            headers=headers,
            json={
                "query": "How many days of annual leave are provided?",
                "document_ids": [document_id],
            },
        )
        response.raise_for_status()
        result = response.json()
        assert result["reranked"] and result["citations"]
        assert all(c["document_id"] == document_id for c in result["citations"])
