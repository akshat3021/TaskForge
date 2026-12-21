"""Request admission and transport regression tests; no database required."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from taskforge.api import access, boundary
from taskforge.core.config import Settings
from taskforge.main import create_app

from ..client import request

JOBS = "/api/v1/jobs"
MONITOR = "/api/v1/monitoring/overview"
KEY = "tf_" + "a" * 32 + "." + "b" * 64
OPERATOR = "tfo_" + "a" * 64
JSON = {"Content-Type": "application/json"}


def app(**kwargs: object) -> FastAPI:
    return create_app(Settings(environment="local", _env_file=None, **kwargs))


def code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def test_pre_auth_budget_counts_invalid_keys_and_does_not_reach_database_after_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []
    monkeypatch.setattr(access, "authenticate", lambda *args: calls.append(1))
    server = app(
        api_local_requests_per_minute=2,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/test",
    )
    headers = {"Authorization": f"Bearer {KEY}"}
    assert request(server, "GET", JOBS, headers=headers).status_code == 401
    assert request(server, "GET", JOBS, headers=headers).status_code == 401
    denied = request(server, "GET", JOBS, headers=headers)
    assert denied.status_code == 429
    assert code(denied) == "local_request_limit"
    assert 1 <= int(denied.headers["Retry-After"]) <= 60
    assert len(calls) == 2
    assert request(server, "GET", "/health/live").status_code == 200


@pytest.mark.parametrize("auth_required", [True, False])
def test_operator_and_project_paths_share_budget(auth_required: bool) -> None:
    server = app(
        api_local_requests_per_minute=1,
        api_auth_required=auth_required,
        operator_token=OPERATOR,
    )
    assert request(server, "GET", MONITOR).status_code == 401
    response = request(server, "GET", JOBS)
    assert response.status_code == 429
    assert code(response) == "local_request_limit"


def test_window_reset_uses_monotonic_time_and_denials_do_not_extend_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Patch the module's clock reference, not the event loop's global time module.
    class Clock:
        now = 100.0

        def monotonic(self) -> float:
            return self.now

    clock = Clock()
    monkeypatch.setattr(boundary, "time", clock)
    server = app(api_local_requests_per_minute=1)
    assert request(server, "GET", JOBS).status_code == 401
    clock.now = 159.1
    denied = request(server, "GET", JOBS)
    assert denied.status_code == 429
    assert denied.headers["Retry-After"] == "1"
    clock.now = 160
    assert request(server, "GET", JOBS).status_code == 401
    # A fresh application has an independent budget.
    assert request(app(api_local_requests_per_minute=1), "GET", JOBS).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://example.invalid"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:9876"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        [("Origin", "http://127.0.0.1"), ("Origin", "http://127.0.0.1")],
        [("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Site", "same-origin")],
    ],
)
def test_browser_boundary_rejects_untrusted_origins_before_budget(headers: object) -> None:
    server = app(api_local_requests_per_minute=1, api_auth_required=False)
    rejected = request(server, "GET", JOBS, headers=headers)
    assert rejected.status_code == 403
    assert code(rejected) == "browser_origin_denied"
    assert request(server, "GET", JOBS).status_code == 503


def test_same_origin_and_local_dashboard_proxy_are_allowed() -> None:
    server = app(operator_token=OPERATOR)
    assert request(server, "GET", JOBS, headers={"Origin": "http://127.0.0.1"}).status_code == 401
    headers = {
        "Origin": "http://127.0.0.1:5173",
        "Sec-Fetch-Site": "same-origin",
        "Authorization": f"Bearer {OPERATOR}",
    }
    assert code(request(server, "GET", MONITOR, headers=headers)) == "database_not_configured"
    assert code(request(server, "GET", JOBS, headers=headers)) == "browser_origin_denied"


def test_query_bound_and_response_headers_apply_before_auth() -> None:
    server = app()
    rejected = request(server, "GET", JOBS + "?x=" + "a" * 4095)
    assert rejected.status_code == 414
    assert code(rejected) == "query_too_large"
    denied = request(server, "GET", JOBS)
    for response in (rejected, denied):
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert denied.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (
            [("Content-Type", "application/json"), ("Content-Type", "text/plain")],
            "unsupported_media_type",
        ),
        (JSON | {"Content-Encoding": "gzip"}, "unsupported_media_type"),
        (JSON | {"Content-Length": "x"}, "invalid_content_length"),
        (JSON | {"Content-Length": "1"}, "invalid_content_length"),
        (JSON | {"Content-Length": "131073"}, "body_too_large"),
    ],
)
def test_body_metadata_is_bounded(headers: object, expected: str) -> None:
    server = app(api_auth_required=False, database_url="postgresql+psycopg://u:p@127.0.0.1:1/test")
    response = request(server, "POST", JOBS, headers=headers, content=b"{}")
    assert code(response) == expected


def test_body_deadline_and_concurrent_limit_release_without_database() -> None:
    async def run() -> None:
        server = app(
            api_auth_required=False,
            database_url="postgresql+psycopg://u:p@127.0.0.1:1/test",
            api_body_timeout_seconds=0.1,
            api_local_max_in_flight=1,
        )
        started = asyncio.Event()

        async def body():
            started.set()
            await asyncio.Event().wait()
            yield b"{}"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1"
        ) as client:
            slow = asyncio.create_task(client.post(JOBS, content=body(), headers=JSON))
            await asyncio.wait_for(started.wait(), 2)
            busy = await client.get(JOBS)
            assert busy.status_code == 503
            assert code(busy) == "local_api_busy"
            assert busy.headers["Retry-After"] == "1"
            expired = await asyncio.wait_for(slow, 2)
            assert expired.status_code == 408
            assert code(expired) == "body_timeout"
            # A new request reaches validation, showing the timed-out slot was released.
            after = await client.post(JOBS, content=b"not JSON", headers=JSON)
            assert after.status_code == 400
            assert code(after) == "invalid_json"

    asyncio.run(run())


def test_cancelled_request_releases_admission_slot() -> None:
    async def run() -> None:
        server = app(
            api_auth_required=False,
            database_url="postgresql+psycopg://u:p@127.0.0.1:1/test",
            api_local_max_in_flight=1,
        )
        started = asyncio.Event()

        async def body():
            started.set()
            await asyncio.Event().wait()
            yield b"{}"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1"
        ) as client:
            pending = asyncio.create_task(client.post(JOBS, content=body(), headers=JSON))
            await asyncio.wait_for(started.wait(), 2)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            response = await client.post(JOBS, content=b"bad", headers=JSON)
            assert code(response) == "invalid_json"

    asyncio.run(run())


@pytest.mark.parametrize(
    "settings",
    [
        {"api_local_requests_per_minute": 0},
        {"api_local_max_in_flight": 129},
        {"api_body_timeout_seconds": 0},
    ],
)
def test_guard_settings_have_enforced_bounds(settings: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(**settings)
