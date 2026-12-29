"""OpenSearch vector index adapter and non-destructive provisioning."""

import asyncio
from collections.abc import Iterator
from typing import Any

from enterprise_rag.application.ports import (
    BulkIndexResult,
    BulkItemFailure,
    IndexedChunk,
    VectorIndexConfigurationError,
    VectorSearchResult,
)


class IndexMappingMismatch(VectorIndexConfigurationError):
    """The configured index already exists with an incompatible vector mapping."""


def opensearch_client_resource(
    endpoint_url: str,
    username: str | None,
    password: str | None,
    cloud_backend: str,
    region: str,
    profile: str | None,
    verify_certs: bool,
    timeout_seconds: int,
    max_retries: int,
) -> Iterator[Any]:
    from opensearchpy import OpenSearch

    if password is not None and hasattr(password, "get_secret_value"):
        password = password.get_secret_value()
    from urllib.parse import urlparse

    parsed = urlparse(endpoint_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("OpenSearch endpoint must be an absolute HTTP(S) URL")
    auth: Any = (username, password) if username and password else None
    if cloud_backend == "aws":
        import boto3
        from opensearchpy import AWSV4SignerAuth

        session = boto3.Session(profile_name=profile, region_name=region)
        credentials = session.get_credentials()
        if credentials is None:
            raise RuntimeError("AWS credentials were not available for OpenSearch")
        auth = AWSV4SignerAuth(credentials, region, "es")
    client = OpenSearch(
        hosts=[
            {
                "host": parsed.hostname,
                "port": parsed.port or (443 if parsed.scheme == "https" else 80),
            }
        ],
        http_auth=auth,
        use_ssl=parsed.scheme == "https",
        verify_certs=verify_certs,
        ssl_assert_hostname=verify_certs,
        ssl_show_warn=verify_certs,
        timeout=timeout_seconds,
        max_retries=max_retries,
        retry_on_timeout=True,
        retry_on_status=(429, 502, 503, 504),
    )
    try:
        yield client
    finally:
        client.close()


class OpenSearchVectorIndex:
    def __init__(self, client: Any, index_name: str) -> None:
        self._client = client
        self._index_name = index_name

    @property
    def index_name(self) -> str:
        return self._index_name

    async def ensure_index(self, dimension: int) -> None:
        if dimension < 1:
            raise ValueError("Vector dimension must be positive")
        await asyncio.to_thread(self._ensure_index_sync, dimension)

    def _ensure_index_sync(self, dimension: int) -> None:
        if not self._client.indices.exists(index=self._index_name):
            try:
                self._client.indices.create(
                    index=self._index_name,
                    body={
                        "settings": {"index": {"knn": True}},
                        "mappings": {
                            "dynamic": "strict",
                            "properties": {
                                "chunk_id": {"type": "keyword"},
                                "chunk_index": {"type": "integer"},
                                "tenant_id": {"type": "keyword"},
                                "document_id": {"type": "keyword"},
                                "document_version_id": {"type": "keyword"},
                                "is_active": {"type": "boolean"},
                                "text": {"type": "text"},
                                "embedding": {
                                    "type": "knn_vector",
                                    "dimension": dimension,
                                    "method": {
                                        "name": "hnsw",
                                        "engine": "lucene",
                                        "space_type": "cosinesimil",
                                        "parameters": {"m": 16, "ef_construction": 128},
                                    },
                                },
                                "source_metadata": {"type": "object", "dynamic": False},
                                "page_number": {"type": "integer"},
                                "embedding_model": {"type": "keyword"},
                                "embedding_model_revision": {"type": "keyword"},
                                "processing_revision": {"type": "keyword"},
                            },
                        },
                    },
                )
                return
            except Exception as exc:
                # API and worker can provision the index concurrently at startup.
                details = getattr(exc, "info", None)
                error = details.get("error") if isinstance(details, dict) else None
                if (
                    not isinstance(error, dict)
                    or error.get("type") != "resource_already_exists_exception"
                ):
                    raise
        mapping = self._client.indices.get_mapping(index=self._index_name)
        try:
            properties = mapping[self._index_name]["mappings"]["properties"]
            vector_mapping = properties["embedding"]
        except (KeyError, TypeError) as exc:
            raise IndexMappingMismatch("Existing index has no embedding vector mapping") from exc
        active_mapping = properties.get("is_active")
        if not isinstance(active_mapping, dict) or active_mapping.get("type") != "boolean":
            raise IndexMappingMismatch("Existing index is missing the is_active boolean mapping")
        metadata_mapping = properties.get("source_metadata")
        if (
            not isinstance(metadata_mapping, dict)
            or metadata_mapping.get("type") != "object"
            or metadata_mapping.get("dynamic") not in {False, "false"}
        ):
            raise IndexMappingMismatch("Existing index has an incompatible source_metadata mapping")
        if (
            vector_mapping.get("type") != "knn_vector"
            or vector_mapping.get("dimension") != dimension
        ):
            raise IndexMappingMismatch(
                f"Index {self._index_name} mapping does not match model dimension {dimension}"
            )

    async def index_chunk(self, chunk: IndexedChunk) -> None:
        result = await self.bulk_index([chunk])
        if result.failures:
            raise RuntimeError(f"OpenSearch rejected chunk: {result.failures[0].reason}")

    async def bulk_index(self, chunks: list[IndexedChunk]) -> BulkIndexResult:
        if not chunks:
            return BulkIndexResult((), ())
        operations: list[dict[str, object]] = []
        ids: list[str] = []
        for chunk in chunks:
            document_id = f"{chunk.chunk_id}:{chunk.processing_revision}"
            ids.append(document_id)
            source: dict[str, object] = {
                "chunk_id": chunk.chunk_id,
                "chunk_index": chunk.chunk_index,
                "tenant_id": chunk.tenant_id,
                "document_id": chunk.document_id,
                "document_version_id": chunk.document_version_id,
                "is_active": chunk.is_active,
                "text": chunk.text,
                "embedding": list(chunk.embedding),
                "source_metadata": chunk.source_metadata,
                "embedding_model": chunk.embedding_model,
                "embedding_model_revision": chunk.embedding_model_revision,
                "processing_revision": chunk.processing_revision,
            }
            if isinstance(chunk.source_metadata.get("page_number"), int):
                source["page_number"] = chunk.source_metadata["page_number"]
            operations.extend(({"index": {"_index": self._index_name, "_id": document_id}}, source))
        response = await asyncio.to_thread(self._client.bulk, body=operations, refresh=False)
        indexed: list[str] = []
        failures: list[BulkItemFailure] = []
        for document_id, item in zip(ids, response.get("items", []), strict=False):
            action = next(iter(item.values()))
            if int(action.get("status", 500)) < 300 and "error" not in action:
                indexed.append(document_id)
                continue
            status = int(action.get("status", 500))
            failures.append(
                BulkItemFailure(
                    document_id,
                    status == 429 or status >= 500,
                    str(action.get("error", "unknown bulk item error"))[:500],
                )
            )
        if len(indexed) + len(failures) != len(chunks):
            failures.extend(
                BulkItemFailure(item_id, True, "missing bulk response item")
                for item_id in ids[len(indexed) + len(failures) :]
            )
        return BulkIndexResult(tuple(indexed), tuple(failures))

    async def activate_document_version(
        self, *, tenant_id: str, document_id: str, document_version_id: str
    ) -> None:
        await asyncio.to_thread(
            self._activate_document_version_sync,
            tenant_id,
            document_id,
            document_version_id,
        )

    def _activate_document_version_sync(
        self, tenant_id: str, document_id: str, document_version_id: str
    ) -> None:
        # update_by_query searches a refreshable index, not the translog. Make
        # this adapter operation safe immediately after a successful bulk write.
        self._client.indices.refresh(index=self._index_name)
        common_filters = [
            {"term": {"tenant_id": tenant_id}},
            {"term": {"document_id": document_id}},
        ]
        self._client.update_by_query(
            index=self._index_name,
            body={
                "query": {"bool": {"filter": common_filters}},
                "script": {
                    "lang": "painless",
                    "source": (
                        "ctx._source.is_active = "
                        "ctx._source.document_version_id == params.version_id"
                    ),
                    "params": {"version_id": document_version_id},
                },
            },
            conflicts="proceed",
            refresh=True,
        )

    async def search(
        self, vector: tuple[float, ...], *, tenant_id: str, limit: int
    ) -> list[VectorSearchResult]:
        if not vector or not tenant_id.strip() or not 1 <= limit <= 1000:
            raise ValueError("Search requires a vector, tenant and a valid result limit")
        response = await asyncio.to_thread(
            self._client.search,
            index=self._index_name,
            body={
                "size": limit,
                "query": {
                    "knn": {
                        "embedding": {
                            "vector": list(vector),
                            "k": limit,
                            "filter": {
                                "bool": {
                                    "filter": [
                                        {"term": {"tenant_id": tenant_id}},
                                        {"term": {"is_active": True}},
                                    ]
                                }
                            },
                        }
                    }
                },
            },
        )
        return [
            VectorSearchResult(str(hit["_id"]), float(hit["_score"]), dict(hit.get("_source", {})))
            for hit in response.get("hits", {}).get("hits", [])
        ]

    async def delete_documents(self, document_ids: list[str]) -> int:
        if not document_ids:
            return 0
        response = await asyncio.to_thread(
            self._client.bulk,
            body=[{"delete": {"_index": self._index_name, "_id": item}} for item in document_ids],
            refresh=False,
        )
        if response.get("errors"):
            failed = [item for item in response.get("items", []) if "error" in item["delete"]]
            if failed:
                raise RuntimeError("OpenSearch failed to delete one or more vector documents")
        return len(response.get("items", []))

    async def document_exists(self, document_id: str) -> bool:
        return bool(
            await asyncio.to_thread(self._client.exists, index=self._index_name, id=document_id)
        )

    async def refresh(self) -> None:
        await asyncio.to_thread(self._client.indices.refresh, index=self._index_name)
