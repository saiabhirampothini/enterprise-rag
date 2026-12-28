import pytest
from fastapi.testclient import TestClient

from enterprise_rag.bootstrap import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    database_file = tmp_path / "api.sqlite3"
    monkeypatch.setenv("ENTERPRISE_RAG_DATABASE_URL", f"sqlite+aiosqlite:///{database_file}")
    return create_app()


def test_health_is_available_before_startup(app) -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_is_unavailable_before_startup(app) -> None:
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_readiness_checks_database_during_lifespan(app) -> None:
    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert app.state.ready is False
