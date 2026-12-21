"""Credential syntax and HTTP admission, without a PostgreSQL server."""

from uuid import uuid4

import pytest

from taskforge.api import access
from taskforge.core.api_keys import digest_token, token_id
from taskforge.core.config import Settings
from taskforge.main import create_app

from ..client import request

TOKEN = "tf_" + "a" * 32 + "." + "b" * 64


def test_credential_format_and_digest() -> None:
    assert token_id(TOKEN) == "a" * 32
    assert len(digest_token(TOKEN)) == 32
    assert digest_token(TOKEN) != digest_token(TOKEN[:-1] + "c")
    for value in ("", TOKEN + " ", TOKEN.upper(), TOKEN[:-1], "tf_" + "f" * 10_000):
        assert token_id(value) is None


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/jobs"),
        ("GET", "/api/v1/jobs"),
        ("GET", f"/api/v1/jobs/{uuid4()}"),
        ("GET", f"/api/v1/jobs/{uuid4()}/attempts"),
        ("GET", f"/api/v1/jobs/{uuid4()}/events"),
    ],
)
def test_every_job_route_rejects_missing_key_before_database(method: str, path: str) -> None:
    app = create_app(Settings(environment="local"))
    response = request(app, method, path)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "invalid_api_key"


@pytest.mark.parametrize(
    "headers",
    [
        [("Authorization", "Basic " + TOKEN)],
        [("Authorization", "Bearer malformed")],
        [("Authorization", "Bearer " + TOKEN), ("Authorization", "Bearer " + TOKEN)],
        [("Authorization", "Bearer " + TOKEN + "," + TOKEN)],
        [("X-API-Key", TOKEN)],
    ],
)
def test_malformed_credentials_never_reach_database(headers: list[tuple[str, str]]) -> None:
    app = create_app(Settings(environment="local"))
    response = request(app, "GET", "/api/v1/jobs", headers=headers)
    assert response.status_code == 401
    assert TOKEN not in response.text


def test_query_string_credentials_are_not_accepted() -> None:
    app = create_app(Settings(environment="local"))
    response = request(app, "GET", f"/api/v1/jobs?api_key={TOKEN}")
    assert response.status_code == 401
    assert TOKEN not in response.text


def test_well_formed_key_without_database_fails_closed() -> None:
    app = create_app(Settings(environment="local"))
    response = request(app, "GET", "/api/v1/jobs", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 503


def test_local_bypass_never_interprets_a_supplied_key_as_development_project() -> None:
    app = create_app(Settings(environment="local", api_auth_required=False))
    response = request(app, "GET", "/api/v1/jobs", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "auth_disabled"


def test_global_worker_listing_is_not_a_project_endpoint() -> None:
    app = create_app(Settings(environment="local"))
    assert request(app, "GET", "/api/v1/workers").status_code == 404
    assert "/api/v1/workers" not in app.openapi()["paths"]


def test_openapi_describes_bearer_scheme() -> None:
    spec = create_app(Settings(environment="local")).openapi()
    assert spec["components"]["securitySchemes"]["TaskForgeKey"]["scheme"] == "bearer"
    assert {"TaskForgeKey": []} in spec["paths"]["/api/v1/jobs"]["get"]["security"]


def test_duplicate_hosts_rejected_even_with_local_bypass() -> None:
    app = create_app(Settings(environment="local", api_auth_required=False))
    response = request(
        app, "GET", "/api/v1/jobs", headers=[("host", "localhost"), ("host", "localhost")]
    )
    assert response.status_code == 403


def test_wrong_key_does_not_leak_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(Settings(environment="local"))
    monkeypatch.setattr(access, "get_sessions", lambda request: object())
    monkeypatch.setattr(access, "authenticate", lambda sessions, token: None)
    response = request(app, "GET", "/api/v1/jobs", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 401
    assert TOKEN not in response.text
