from uuid import uuid4

import pytest
from pydantic import ValidationError

from taskforge.core.config import Settings
from taskforge.main import create_app

from ..client import request

TOKEN = "tfo_" + "a" * 64
PREFIX = "/api/v1/monitoring"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.mark.parametrize(
    ("environment", "token"),
    [("local", None), ("production", TOKEN)],
)
def test_monitoring_routes_absent_without_explicit_local_configuration(
    environment: str, token: str | None
) -> None:
    app = create_app(Settings(environment=environment, operator_token=token))
    assert request(app, "GET", PREFIX + "/overview", headers=HEADERS).status_code == 404


@pytest.mark.parametrize("suffix", ["/overview", "/workers", "/jobs", f"/jobs/{uuid4()}/attempts"])
@pytest.mark.parametrize("auth_required", [True, False])
def test_every_monitoring_route_requires_operator(suffix: str, auth_required: bool) -> None:
    app = create_app(
        Settings(environment="local", api_auth_required=auth_required, operator_token=TOKEN)
    )
    response = request(app, "GET", PREFIX + suffix)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_operator_token"


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer tf_" + "a" * 32 + "." + "b" * 64},
        {"Authorization": "Bearer tfo_" + "b" * 64},
        {"Authorization": "Basic " + TOKEN},
        [("Authorization", "Bearer " + TOKEN), ("Authorization", "Bearer " + TOKEN)],
    ],
)
def test_operator_rejects_wrong_credential_types(
    headers: dict[str, str] | list[tuple[str, str]],
) -> None:
    app = create_app(Settings(environment="local", operator_token=TOKEN))
    response = request(app, "GET", PREFIX + "/overview", headers=headers)
    assert response.status_code == 401
    assert TOKEN not in response.text


def test_valid_operator_still_requires_loopback_host_and_database() -> None:
    app = create_app(Settings(environment="local", operator_token=TOKEN))
    response = request(
        app, "GET", PREFIX + "/overview", headers=HEADERS | {"Host": "external.example"}
    )
    assert response.status_code == 403
    response = request(app, "GET", PREFIX + "/overview", headers=HEADERS)
    assert response.status_code == 503


def test_operator_does_not_authenticate_project_routes() -> None:
    app = create_app(Settings(environment="local", operator_token=TOKEN))
    assert request(app, "GET", "/api/v1/jobs", headers=HEADERS).status_code == 401


def test_monitoring_is_get_only_and_has_distinct_openapi_scheme() -> None:
    app = create_app(Settings(environment="local", operator_token=TOKEN))
    spec = app.openapi()
    paths = {path: ops for path, ops in spec["paths"].items() if path.startswith(PREFIX)}
    assert len(paths) == 4
    for operations in paths.values():
        assert set(operations) == {"get"}
        assert {"TaskForgeOperator": []} in operations["get"]["security"]
    assert request(app, "POST", PREFIX + "/jobs", headers=HEADERS).status_code == 405


@pytest.mark.parametrize("value", ["short", "tfo_" + "a" * 63, "tf_" + "b" * 64])
def test_malformed_operator_token_fails_configuration(value: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(operator_token=value)
    assert value not in str(error.value)
