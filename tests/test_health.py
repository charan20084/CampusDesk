from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import create_app


def test_app_health_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "CampusDesk"}


def test_database_health_endpoint_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health/database")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_database_health_endpoint_unavailable_masks_secrets() -> None:
    class _BrokenSession:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("postgresql://secret_user:secret_pass@localhost/db")

    app = create_app()

    def _broken_db():
        yield _BrokenSession()

    app.dependency_overrides[get_db] = _broken_db
    with TestClient(app) as broken_client:
        response = broken_client.get("/api/v1/health/database")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable"}
    assert "secret_pass" not in response.text
