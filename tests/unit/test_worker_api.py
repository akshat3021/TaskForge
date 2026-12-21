"""Access rules, limits and error handling of GET /api/v1/workers; no PostgreSQL needed."""

import asyncio
import io
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.main import create_app

from ..client import get

UNREACHABLE = "postgresql+psycopg://app:hunter2@127.0.0.1:1/taskforge"


def app_with(**settings: Any) -> FastAPI:
    defaults = {"api_auth_required": False, "environment": "local", "database_url": UNREACHABLE}
    return create_app(Settings(**(defaults | settings)))


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_the_worker_route_does_not_exist_in_production() -> None:
    assert get(app_with(environment="production"), "/api/v1/workers").status_code == 404


@pytest.mark.parametrize(
    ("client_address", "host"),
    [("192.168.1.20", "127.0.0.1"), ("127.0.0.1", "attacker.example")],
)
def test_only_local_callers_may_list_workers(client_address: str, host: str) -> None:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app_with(), client=(client_address, 5000))
        async with httpx.AsyncClient(transport=transport, base_url=f"http://{host}") as client:
            return await client.get("/api/v1/workers")

    assert code(asyncio.run(send())) == (403, "local_access_only")


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=101",
        "offset=-1",
        "offset=10001",
        "health=BROKEN",
        "shutdown_state=PAUSED",
        "SECRET_PARAMETER=1",
    ],
)
def test_list_parameters_are_bounded_and_known(query: str) -> None:
    response = get(app_with(), f"/api/v1/workers?{query}")

    assert code(response) == (422, "invalid_request")
    assert "SECRET_PARAMETER" not in response.text


def test_an_unavailable_database_gives_a_sanitized_503() -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    app = app_with()

    response = get(app, "/api/v1/workers")

    assert code(response) == (503, "database_unavailable")
    assert response.headers["retry-after"] == "2"
    for secret in ("hunter2", "connection failed", "psycopg", "Traceback"):
        assert secret not in response.text + log.getvalue()
    assert app.state.engine.pool.checkedout() == 0


def test_no_database_configured_is_reported_without_detail() -> None:
    assert code(get(app_with(database_url=None), "/api/v1/workers")) == (
        503,
        "database_not_configured",
    )


def test_openapi_documents_the_worker_endpoint_and_its_errors() -> None:
    spec = app_with().openapi()
    operation = spec["paths"]["/api/v1/workers"]["get"]
    error_ref = {"$ref": "#/components/schemas/ErrorResponse"}

    for status in ("403", "422", "503"):
        assert operation["responses"][status]["content"]["application/json"]["schema"] == error_ref
    assert {p["name"] for p in operation["parameters"]} == {
        "limit",
        "offset",
        "shutdown_state",
        "health",
    }
    fields = set(spec["components"]["schemas"]["WorkerView"]["properties"])
    assert {"id", "shutdown_state", "health", "last_heartbeat_at", "current_job_id"} <= fields
    assert not {"lease_token", "payload", "database_url", "secret_digest"} & fields
    assert "OFFLINE" in operation["description"]
