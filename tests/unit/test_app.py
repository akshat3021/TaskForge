import httpx
import pytest
from fastapi import FastAPI

from taskforge.core.config import Settings
from taskforge.main import create_app

from ..client import get as request


def get(path: str, **settings: object) -> httpx.Response:
    return request(create_app(Settings(**settings)), path)


def test_factory_returns_a_new_application_each_time() -> None:
    first, second = create_app(), create_app()

    assert isinstance(first, FastAPI)
    assert first is not second


def test_liveness_returns_exact_body() -> None:
    response = get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_liveness_does_not_depend_on_postgresql() -> None:
    # Port 1 has no database: liveness must not try to connect.
    response = get("/health/live", database_url="postgresql+psycopg://u:p@127.0.0.1:1/none")

    assert response.status_code == 200


def test_openapi_documents_the_liveness_schema_locally() -> None:
    schema = get("/openapi.json", environment="local").json()

    assert "/health/live" in schema["paths"]
    assert schema["components"]["schemas"]["Liveness"]["properties"]["status"]["const"] == "ok"
    assert get("/docs", environment="local").status_code == 200


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_is_disabled_by_default(path: str) -> None:
    assert get(path).status_code == 404


def test_unknown_route_returns_404() -> None:
    assert get("/api/v1/jobs").status_code == 404
