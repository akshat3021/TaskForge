"""Access rules, request limits and failures of the job routes; no PostgreSQL needed."""

import asyncio
import io
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.main import create_app

from ..client import get, request

JSON = {"content-type": "application/json"}
BODY = b'{"task_type": "math.sum", "payload": {"values": [1]}}'
# Port 1 has no server.
UNREACHABLE = "postgresql+psycopg://app:hunter2@127.0.0.1:1/taskforge"


def local_app(**settings: Any) -> FastAPI:
    defaults = {
        "api_auth_required": False,
        "environment": "local",
        "database_url": UNREACHABLE,
        "enabled_tasks": "math.sum",
    }
    return create_app(Settings(**(defaults | settings)))


def post(app: FastAPI, content: Any = BODY, headers: Any = JSON) -> httpx.Response:
    return request(app, "POST", "/api/v1/jobs", content=content, headers=headers)


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_job_routes_do_not_exist_in_production() -> None:
    app = local_app(environment="production")

    assert post(app).status_code == 404
    assert get(app, "/api/v1/jobs").status_code == 404


@pytest.mark.parametrize(
    ("client_address", "host"),
    [("192.168.1.20", "127.0.0.1"), ("127.0.0.1", "attacker.example")],
)
def test_only_local_callers_using_a_local_host_are_served(client_address: str, host: str) -> None:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=local_app(), client=(client_address, 5000))
        async with httpx.AsyncClient(transport=transport, base_url=f"http://{host}") as client:
            return await client.get("/api/v1/jobs")

    assert code(asyncio.run(send())) == (403, "local_access_only")


@pytest.mark.parametrize(
    "host", ["[", "a b", "evil.example:80@127.0.0.1", "127.0.0.1.evil.example", ""]
)
def test_unparseable_or_lookalike_host_headers_are_refused(host: str) -> None:
    response = request(local_app(), "GET", "/api/v1/jobs", headers={"host": host})

    assert code(response) == (403, "local_access_only")


@pytest.mark.parametrize("host", ["localhost:8000", "LocalHost", "[::1]:8000"])
def test_local_host_spellings_are_accepted(host: str) -> None:
    app = local_app(database_url=None)

    response = request(app, "GET", "/api/v1/jobs", headers={"host": host})

    assert code(response) == (503, "database_not_configured")  # Past the access check.


@pytest.mark.parametrize("content_type", [None, "text/plain", "application/x-www-form-urlencoded"])
def test_submission_requires_a_json_content_type(content_type: str | None) -> None:
    headers = {"content-type": content_type} if content_type else {}

    assert code(post(local_app(), headers=headers)) == (415, "unsupported_media_type")


def test_oversized_body_is_refused_with_or_without_a_declared_length() -> None:
    async def chunks() -> Any:  # No Content-Length header.
        for _ in range(200):
            yield b" " * 1024

    assert code(post(local_app(), content=b" " * 200_000)) == (413, "body_too_large")
    assert code(post(local_app(), content=chunks())) == (413, "body_too_large")


@pytest.mark.parametrize("keys", [[""], ["a" * 201], ["has space"], ["first", "second"]])
def test_invalid_idempotency_keys_are_refused(keys: list[str]) -> None:
    headers = [("content-type", "application/json"), *(("idempotency-key", k) for k in keys)]

    assert code(post(local_app(), headers=headers)) == (422, "invalid_idempotency_key")


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=101", "offset=10001", "status=NOPE", "priority=10", "statuss=x"]
)
def test_list_parameters_are_bounded_and_known(query: str) -> None:
    assert code(get(local_app(), f"/api/v1/jobs?{query}")) == (422, "invalid_request")


def test_missing_database_is_reported_without_detail() -> None:
    app = local_app(database_url=None)

    assert code(post(app)) == (503, "database_not_configured")


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_unreachable_database_gives_a_sanitized_503(method: str) -> None:
    app = local_app()
    log = io.StringIO()
    configure_logging("INFO", log)

    response = post(app) if method == "POST" else get(app, "/api/v1/jobs")

    assert code(response) == (503, "database_unavailable")
    assert response.headers["retry-after"] == "2"
    assert '"error_class": "OperationalError"' in log.getvalue()
    for secret in ("hunter2", "connection failed", "psycopg", "Traceback"):
        assert secret not in response.text + log.getvalue()
    assert app.state.engine.pool.checkedout() == 0


def test_enabled_tasks_are_read_from_a_comma_separated_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().enabled_tasks == frozenset()
    monkeypatch.setenv("TASKFORGE_ENABLED_TASKS", " math.sum, text.sha256 ,")

    assert Settings().enabled_tasks == {"math.sum", "text.sha256"}


def test_unknown_enabled_task_stops_startup() -> None:
    with pytest.raises(ValueError, match="unknown tasks"):
        create_app(Settings(enabled_tasks="math.sum,shell.exec"))


def test_pool_is_disposed_even_if_the_application_fails() -> None:
    app = local_app()
    original = app.state.engine.pool

    async def fail_during_lifespan() -> None:
        async with app.router.lifespan_context(app):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        asyncio.run(fail_during_lifespan())

    assert app.state.engine.pool is not original


def test_openapi_documents_the_error_responses_of_each_route() -> None:
    paths = local_app().openapi()["paths"]
    error_ref = {"$ref": "#/components/schemas/ErrorResponse"}

    def schema(path: str, method: str, status: str) -> Any:
        return paths[path][method]["responses"][status]["content"]["application/json"]["schema"]

    for status in ("400", "403", "409", "413", "415", "422", "503"):
        assert schema("/api/v1/jobs", "post", status) == error_ref
    assert "200" in paths["/api/v1/jobs"]["post"]["responses"]  # The idempotent replay.
    for suffix in ("", "/attempts", "/events"):
        assert schema(f"/api/v1/jobs/{{job_id}}{suffix}", "get", "404") == error_ref
    assert schema("/api/v1/jobs", "get", "422") == error_ref  # Not FastAPI's default shape.


@pytest.mark.parametrize(
    ("body", "expected_field"),
    [
        (
            {"task_type": "math.sum", "payload": {"values": [1]}, "SECRET_FIELD": 1},
            "<unknown field>",
        ),
        (
            {"task_type": "math.sum", "payload": {"values": [1], "SECRET_FIELD": 1}},
            "payload.<unknown field>",
        ),
    ],
)
def test_unknown_field_names_are_not_echoed_in_validation_errors(
    body: dict[str, Any], expected_field: str
) -> None:
    import json

    response = post(local_app(), content=json.dumps(body))

    assert code(response) == (422, "invalid_request")
    assert response.json()["error"]["fields"][0]["field"] == expected_field
    assert "SECRET_FIELD" not in response.text


def test_unknown_query_parameter_names_are_not_echoed() -> None:
    response = get(local_app(), "/api/v1/jobs?SECRET_PARAMETER=1")

    assert code(response) == (422, "invalid_request")
    assert "SECRET_PARAMETER" not in response.text
