from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from enterprise_rag.bootstrap import create_app
from enterprise_rag.infrastructure.database.models import Base


@pytest.fixture
def app(tmp_path, monkeypatch):
    database_file = tmp_path / "api.sqlite3"
    monkeypatch.setenv("ENTERPRISE_RAG_DATABASE_URL", f"sqlite+aiosqlite:///{database_file}")
    schema_engine = create_engine(f"sqlite:///{database_file}")
    Base.metadata.create_all(schema_engine)
    schema_engine.dispose()
    return create_app()


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_health_and_database_readiness(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_document_management_lifecycle_and_tenant_boundaries(client: TestClient) -> None:
    created_tenant = client.post("/tenants", json={"name": "Acme", "slug": "ACME"})
    assert created_tenant.status_code == 201
    tenant = created_tenant.json()
    tenant_id = tenant["id"]
    assert tenant["slug"] == "acme"

    assert client.get(f"/tenants/{tenant_id}").status_code == 200
    document_response = client.post(
        f"/tenants/{tenant_id}/documents",
        json={
            "external_id": "policy-2025",
            "title": "Policy",
            "source_uri": "s3://future-source/policy.pdf",
        },
    )
    assert document_response.status_code == 201
    document = document_response.json()
    document_id = document["id"]

    page = client.get(f"/tenants/{tenant_id}/documents?offset=0&limit=1")
    assert page.status_code == 200
    assert [item["id"] for item in page.json()["items"]] == [document_id]
    assert (
        client.get(f"/documents/{document_id}", params={"tenant_id": tenant_id}).status_code == 200
    )

    version_response = client.post(
        f"/documents/{document_id}/versions?tenant_id={tenant_id}",
        json={"version_number": 1, "source_checksum": "sha256:abc"},
    )
    assert version_response.status_code == 201
    versions = client.get(f"/documents/{document_id}/versions?tenant_id={tenant_id}")
    assert [version["version_number"] for version in versions.json()] == [1]

    updated = client.patch(
        f"/documents/{document_id}?tenant_id={tenant_id}",
        json={"expected_revision": 1, "title": "Updated Policy"},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Updated Policy"
    assert updated.json()["revision"] == 2

    other_tenant = client.post("/tenants", json={"name": "Other", "slug": "other"}).json()
    cross_tenant = client.get(f"/documents/{document_id}", params={"tenant_id": other_tenant["id"]})
    assert cross_tenant.status_code == 404
    assert cross_tenant.json()["error"]["code"] == "document_not_found"


def test_duplicates_missing_resources_and_validation_use_consistent_errors(
    client: TestClient,
) -> None:
    tenant = client.post("/tenants", json={"name": "Acme", "slug": "acme"}).json()
    tenant_id = tenant["id"]
    duplicate_tenant = client.post("/tenants", json={"name": "Again", "slug": "acme"})
    assert duplicate_tenant.status_code == 409
    assert duplicate_tenant.json()["error"]["code"] == "duplicate_tenant_slug"

    missing_tenant = client.get("/tenants/00000000-0000-0000-0000-000000000000")
    assert missing_tenant.status_code == 404
    assert missing_tenant.json()["error"]["code"] == "tenant_not_found"

    invalid = client.post("/tenants", json={"name": " ", "slug": "invalid slug"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "invalid_request"

    document = client.post(
        f"/tenants/{tenant_id}/documents",
        json={"external_id": "doc", "title": "Document", "source_uri": "file:///doc"},
    ).json()
    duplicate_document = client.post(
        f"/tenants/{tenant_id}/documents",
        json={"external_id": "doc", "title": "Again", "source_uri": "file:///again"},
    )
    assert duplicate_document.status_code == 409
    assert duplicate_document.json()["error"]["code"] == "duplicate_document"

    create_version = client.post(
        f"/documents/{document['id']}/versions?tenant_id={tenant_id}",
        json={"version_number": 1, "source_checksum": "checksum"},
    )
    assert create_version.status_code == 201
    duplicate_version = client.post(
        f"/documents/{document['id']}/versions?tenant_id={tenant_id}",
        json={"version_number": 1, "source_checksum": "different"},
    )
    assert duplicate_version.status_code == 409
    assert duplicate_version.json()["error"]["code"] == "duplicate_document_version"

    missing_document = client.get(
        "/documents/00000000-0000-0000-0000-000000000000", params={"tenant_id": tenant_id}
    )
    assert missing_document.status_code == 404


def test_pagination_and_stale_document_revision(client: TestClient) -> None:
    tenant = client.post("/tenants", json={"name": "Pager", "slug": "pager"}).json()
    for external_id in ("one", "two", "three"):
        response = client.post(
            f"/tenants/{tenant['id']}/documents",
            json={"external_id": external_id, "title": external_id, "source_uri": "file:///doc"},
        )
        assert response.status_code == 201

    first_page = client.get(f"/tenants/{tenant['id']}/documents?offset=0&limit=2").json()
    second_page = client.get(f"/tenants/{tenant['id']}/documents?offset=2&limit=2").json()
    assert len(first_page["items"]) == 2
    assert len(second_page["items"]) == 1
    all_ids = [item["id"] for item in first_page["items"] + second_page["items"]]
    assert len(set(all_ids)) == 3
    assert client.get(f"/tenants/{tenant['id']}/documents?offset=0&limit=2").json() == first_page

    document_id = first_page["items"][0]["id"]
    stale_update = client.patch(
        f"/documents/{document_id}?tenant_id={tenant['id']}",
        json={"expected_revision": 99, "title": "stale"},
    )
    assert stale_update.status_code == 409
    assert stale_update.json()["error"]["code"] == "concurrent_modification"

    invalid_page = client.get(f"/tenants/{tenant['id']}/documents?offset=-1&limit=101")
    assert invalid_page.status_code == 422
