"""Exercise shared admissions against real PostgreSQL, including competing transactions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.api_keys import create_project, issue_key
from taskforge.core.config import Settings
from taskforge.core.rate_limit import admit_request
from taskforge.db.models import Job, JobEvent, Project
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.submission import parse_submission, submit_job
from taskforge.main import create_app

from ..client import request
from . import factories

BODY = {"task_type": "math.sum", "payload": {"values": [1, 2]}}


def test_http_quota_preserves_replay_conflict_and_other_projects(
    test_settings: Settings, database: sessionmaker[Session]
) -> None:
    app = create_app(
        test_settings.model_copy(
            update={
                "api_auth_required": True,
                "api_max_active_jobs": 1,
                "enabled_tasks": frozenset({"math.sum"}),
            }
        )
    )
    project = create_project(database, "first")
    token = issue_key(database, project)
    other = issue_key(database, create_project(database, "second"))

    def post(key: str, token: str, body: dict | None = None) -> Response:
        return request(
            app,
            "POST",
            "/api/v1/jobs",
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key},
            json=BODY if body is None else body,
        )

    try:
        first = post("first", token)
        assert first.status_code == 202
        replay = post("first", token)
        assert replay.status_code == 200
        assert replay.json()["id"] == first.json()["id"]
        assert post("first", token, BODY | {"priority": 9}).status_code == 409
        denied = post("second", token)
        assert denied.status_code == 429
        assert denied.json()["error"]["code"] == "active_job_limit"
        assert post("first", other).status_code == 202
        with database.begin() as session:
            session.execute(
                update(Job)
                .where(Job.project_id == project)
                .values(status="SUCCEEDED", attempt_count=1, completed_at=func.now())
            )
        assert post("second", token).status_code == 202
        with database() as session:
            assert session.scalar(select(func.count()).select_from(Job)) == 3
            assert session.scalar(select(func.count()).select_from(JobEvent)) == 3
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize(
    ("status", "blocks"),
    [
        ("QUEUED", True),
        ("RUNNING", True),
        ("RETRY_WAIT", True),
        ("SUCCEEDED", False),
        ("DEAD_LETTER", False),
    ],
)
def test_only_active_states_use_capacity(
    database: sessionmaker[Session], status: str, blocks: bool
) -> None:
    project = create_project(database, "tenant")
    with database.begin() as session:
        fields = {"status": status, "attempt_count": int(status != "QUEUED")}
        if status == "QUEUED":
            fields["available_at"] = factories.NOW + timedelta(days=1)
        elif status == "RUNNING":
            fields.update(factories.running(factories.worker(session).id))
        elif not blocks:
            fields["completed_at"] = factories.NOW
        session.add(factories.job(project, **fields))
    submission = parse_submission(
        b'{"task_type":"math.sum","payload":{"values":[1]}}', {"math.sum"}
    )
    if blocks:
        with pytest.raises(RequestRejected) as error:
            submit_job(database, project, submission, None, 1)
        assert error.value.code == "active_job_limit"
    else:
        assert submit_job(database, project, submission, None, 1)[1]


@pytest.mark.parametrize("budget", ["jobs", "requests"])
def test_concurrent_admissions_do_not_exceed_limit(
    database: sessionmaker[Session], budget: str
) -> None:
    project = create_project(database, "tenant")
    submission = parse_submission(
        b'{"task_type":"math.sum","payload":{"values":[1]}}', {"math.sum"}
    )
    barrier = Barrier(8)

    def compete(number: int) -> str:
        barrier.wait(timeout=30)
        try:
            if budget == "jobs":
                submit_job(database, project, submission, str(number), 3)
            else:
                admit_request(database, project, 3)
        except RequestRejected as error:
            return error.code
        return "admitted"

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(compete, range(8)))
    denied = "active_job_limit" if budget == "jobs" else "request_rate_limit"
    assert sorted(results) == sorted(["admitted"] * 3 + [denied] * 5)
    with database() as session:
        if budget == "jobs":
            assert session.scalar(select(func.count()).select_from(Job)) == 3
            assert session.scalar(select(func.count()).select_from(JobEvent)) == 3
        else:
            assert session.get_one(Project, project).request_window_count == 3


def test_request_budget_shared_by_keys_and_independent_api_instances(
    test_settings: Settings, database: sessionmaker[Session]
) -> None:
    settings = test_settings.model_copy(
        update={"api_auth_required": True, "api_requests_per_minute": 2}
    )
    first, second = create_app(settings), create_app(settings)
    project = create_project(database, "tenant")
    key_a, key_b = issue_key(database, project), issue_key(database, project)
    other = issue_key(database, create_project(database, "other"))

    def get(app: FastAPI, token: str, path: str = "/api/v1/jobs") -> Response:
        return request(app, "GET", path, headers={"Authorization": f"Bearer {token}"})

    try:
        assert get(first, key_a).status_code == 200
        assert get(second, key_b, f"/api/v1/jobs/{uuid4()}").status_code == 404
        for app in (first, second):
            denied = get(app, key_a)
            assert denied.status_code == 429
            assert denied.json()["error"]["code"] == "request_rate_limit"
            assert 1 <= int(denied.headers["retry-after"]) <= 60
        assert get(second, other).status_code == 200
        with database.begin() as session:
            row = session.get_one(Project, project)
            assert row.request_window_count == 2
            row.request_window_started_at = session.scalar(
                select(func.clock_timestamp())
            ) - timedelta(minutes=1)
        assert get(second, key_b).status_code == 200
        with database() as session:
            assert session.get_one(Project, project).request_window_count == 1
    finally:
        first.state.engine.dispose()
        second.state.engine.dispose()
