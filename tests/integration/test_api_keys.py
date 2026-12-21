"""Real PostgreSQL credentials, tenant boundaries, revocation and failure behaviour."""

import sys
from collections.abc import Iterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from taskforge import admin
from taskforge.api import access
from taskforge.core.api_keys import (
    authenticate,
    create_project,
    digest_token,
    issue_key,
    revoke_key,
    token_id,
)
from taskforge.core.config import Settings
from taskforge.db.models import ApiKey, Job
from taskforge.main import create_app

from ..client import request


@pytest.fixture
def auth_app(test_settings: Settings, database: sessionmaker[Session]) -> Iterator[FastAPI]:
    app = create_app(
        test_settings.model_copy(
            update={"api_auth_required": True, "enabled_tasks": frozenset({"math.sum"})}
        )
    )
    try:
        yield app
        assert app.state.engine.pool.checkedout() == 0
    finally:
        app.state.engine.dispose()


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def submit(app: FastAPI, token: str, key: str = "same") -> tuple[int, dict]:
    response = request(
        app,
        "POST",
        "/api/v1/jobs",
        headers=headers(token) | {"Idempotency-Key": key},
        json={"task_type": "math.sum", "payload": {"values": [1, 2]}},
    )
    return response.status_code, response.json()


def test_issue_stores_only_digest_and_supports_multiple_keys(
    database: sessionmaker[Session],
) -> None:
    project_id = create_project(database, "tenant")
    first, second = issue_key(database, project_id), issue_key(database, project_id)
    assert first != second
    with database() as session:
        rows = session.scalars(select(ApiKey).where(ApiKey.project_id == project_id)).all()
        assert {row.secret_digest for row in rows} == {digest_token(first), digest_token(second)}
        assert all(row.expires_at - row.created_at == timedelta(days=90) for row in rows)
        assert all(row.revoked_at is None for row in rows)
    assert authenticate(database, first) == authenticate(database, second) == project_id


def test_unknown_project_and_invalid_lifetime_create_no_key(
    database: sessionmaker[Session],
) -> None:
    project_id = create_project(database, "tenant")
    with pytest.raises(ValueError, match="Project not found"):
        issue_key(database, uuid4())
    for days in (0, 366):
        with pytest.raises(ValueError, match="lifetime"):
            issue_key(database, project_id, days)
    with database() as session:
        assert session.scalar(select(func.count()).select_from(ApiKey)) == 0


def test_cross_project_queries_and_idempotency(
    auth_app: FastAPI, database: sessionmaker[Session]
) -> None:
    a, b = create_project(database, "tenant-a"), create_project(database, "tenant-b")
    key_a, key_b = issue_key(database, a), issue_key(database, b)
    status_a, job_a = submit(auth_app, key_a)
    status_b, job_b = submit(auth_app, key_b)
    assert status_a == status_b == 202
    assert job_a["id"] != job_b["id"]
    status, replay = submit(auth_app, issue_key(database, a))
    assert status == 200
    assert replay["id"] == job_a["id"]
    for token, own, other in [(key_a, job_a, job_b), (key_b, job_b, job_a)]:
        response = request(auth_app, "GET", "/api/v1/jobs", headers=headers(token))
        assert response.status_code == 200
        assert [item["id"] for item in response.json()["items"]] == [own["id"]]
        for suffix in ("", "/attempts", "/events"):
            own_path = f"/api/v1/jobs/{own['id']}{suffix}"
            assert request(auth_app, "GET", own_path, headers=headers(token)).status_code == 200
            response = request(
                auth_app, "GET", f"/api/v1/jobs/{other['id']}{suffix}", headers=headers(token)
            )
            missing = request(
                auth_app, "GET", f"/api/v1/jobs/{uuid4()}{suffix}", headers=headers(token)
            )
            assert response.status_code == missing.status_code == 404
            assert response.json() == missing.json()
    with database() as session:
        assert session.get_one(Job, UUID(job_a["id"])).project_id == a
        assert session.get_one(Job, UUID(job_b["id"])).project_id == b


def test_revoked_expired_unknown_and_wrong_secret_are_indistinguishable(
    auth_app: FastAPI, database: sessionmaker[Session]
) -> None:
    project_id = create_project(database, "tenant")
    revoked = issue_key(database, project_id)
    expired = issue_key(database, project_id)
    valid = issue_key(database, project_id)
    assert request(auth_app, "GET", "/api/v1/jobs", headers=headers(revoked)).status_code == 200
    assert revoke_key(database, revoked[3:35])
    assert not revoke_key(database, revoked[3:35])
    # Make expiry historical using database time, without violating the schema constraint.
    with database.begin() as session:
        now = session.scalar(select(func.clock_timestamp()))
        session.execute(
            update(ApiKey)
            .where(ApiKey.key_id == expired[3:35])
            .values(created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1))
        )
    wrong = valid[:-1] + ("a" if valid[-1] != "a" else "b")
    unknown = "tf_" + uuid4().hex + "." + "a" * 64
    bodies = []
    for key in (revoked, expired, unknown, wrong):
        response = request(auth_app, "GET", "/api/v1/jobs", headers=headers(key))
        assert response.status_code == 401
        assert key not in response.text
        bodies.append(response.json())
    assert bodies.count(bodies[0]) == len(bodies)
    assert request(auth_app, "GET", "/api/v1/jobs", headers=headers(valid)).status_code == 200
    assert submit(auth_app, revoked)[0] == 401
    with database() as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_database_failure_does_not_fall_back_to_dev_project(
    auth_app: FastAPI, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    key = issue_key(database, create_project(database, "tenant"))

    def unavailable(*args: object) -> None:
        raise OperationalError("SELECT", {}, Exception("simulated outage"))

    monkeypatch.setattr(access, "authenticate", unavailable)
    assert submit(auth_app, key)[0] == 503
    with database() as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_operator_cli_creates_issues_and_revokes(
    test_settings: Settings,
    database: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(admin, "Settings", lambda: test_settings)

    def run(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["taskforge.admin", *args])
        assert admin.main() == 0
        captured = capsys.readouterr()
        assert captured.err == ""
        return captured.out.strip()

    project_id = UUID(run("create-project", "--name", "cli-project"))
    token = run("issue-key", "--project-id", str(project_id))
    assert authenticate(database, token) == project_id
    key_id = token_id(token)
    assert key_id is not None
    assert run("revoke-key", "--key-id", key_id) == "Revoked"
    assert run("revoke-key", "--key-id", key_id) == "No change"
    assert authenticate(database, token) is None


def test_client_cannot_override_key_project(
    auth_app: FastAPI, database: sessionmaker[Session]
) -> None:
    key = issue_key(database, create_project(database, "tenant"))
    other = create_project(database, "other")
    response = request(
        auth_app,
        "POST",
        "/api/v1/jobs",
        headers=headers(key),
        json={"task_type": "math.sum", "payload": {"values": [1]}, "project_id": str(other)},
    )
    assert response.status_code == 422
    response = request(auth_app, "GET", f"/api/v1/jobs?project_id={other}", headers=headers(key))
    assert response.status_code == 422
    with database() as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 0
