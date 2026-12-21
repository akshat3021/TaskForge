"""Real PostgreSQL monitoring, credential separation and safe metadata."""

from collections.abc import Iterator
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.api_keys import create_project, issue_key
from taskforge.core.config import Settings
from taskforge.db.dev_project import DEV_PROJECT_ID
from taskforge.db.models import Job, Project, Worker
from taskforge.jobs.monitoring import overview
from taskforge.main import create_app

from ..client import request
from . import factories

TOKEN = "tfo_" + "a" * 64
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
PREFIX = "/api/v1/monitoring"
SECRET = "private-marker-not-for-monitoring"


@pytest.fixture
def app(test_settings: Settings, database: sessionmaker[Session]) -> Iterator[FastAPI]:
    application = create_app(
        test_settings.model_copy(
            update={"api_auth_required": True, "operator_token": SecretStr(TOKEN)}
        )
    )
    try:
        yield application
        assert application.state.engine.pool.checkedout() == 0
    finally:
        application.state.engine.dispose()


def test_empty_overview_returns_zero_counts_and_null_averages(app: FastAPI) -> None:
    response = request(app, "GET", PREFIX + "/overview", headers=HEADERS)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body["jobs"].values()) == {0}
    assert set(body["workers"].values()) == {0}
    assert body["attempts"]["finished_24h"] == 0
    assert body["attempts"]["mean_success_duration_ms_24h"] is None
    assert body["mean_submission_to_first_claim_ms_24h"] is None


def test_overview_counts_lifecycle_window_and_waiting_states(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    with database.begin() as session:
        now = session.scalar(select(func.clock_timestamp()))
        old = now - timedelta(days=2)
        start = now - timedelta(minutes=5)
        finish = start + timedelta(seconds=2)
        online = factories.worker(session)
        offline = factories.worker(session)
        stopped = factories.worker(session)
        offline.last_heartbeat_at = old
        stopped.shutdown_state = "STOPPED"
        stopped.last_heartbeat_at = old
        session.flush()
        for fields in (
            {"available_at": start},
            {"available_at": now + timedelta(days=1)},
            {"status": "RETRY_WAIT", "attempt_count": 1, "available_at": start},
            factories.running(
                online.id,
                lease_expires_at=start,
                attempt_deadline_at=start + timedelta(seconds=1),
            ),
            {"status": "DEAD_LETTER", "attempt_count": 1, "completed_at": old},
            {"status": "DEAD_LETTER", "attempt_count": 1, "completed_at": finish},
        ):
            session.add(factories.job(DEV_PROJECT_ID, **fields))
        success = factories.add(
            session,
            factories.job(
                DEV_PROJECT_ID,
                status="SUCCEEDED",
                attempt_count=1,
                created_at=start - timedelta(seconds=3),
                completed_at=finish,
            ),
        )
        session.add(
            factories.attempt(
                success.id,
                online.id,
                started_at=start,
                deadline_at=start + timedelta(seconds=60),
                finished_at=finish,
                outcome="SUCCEEDED",
                duration_ms=2000,
            )
        )
    body = request(app, "GET", PREFIX + "/overview", headers=HEADERS).json()
    assert body["jobs"] == {
        "queued": 2,
        "running": 1,
        "retry_wait": 1,
        "succeeded": 1,
        "dead_letter": 2,
        "due": 2,
        "scheduled": 1,
        "expired_running": 1,
        "succeeded_24h": 1,
        "dead_letter_24h": 1,
    }
    assert body["workers"] == {"online": 1, "offline": 1, "stopped": 1}
    assert body["attempts"] == {
        "finished_24h": 1,
        "succeeded_24h": 1,
        "retryable_24h": 0,
        "mean_success_duration_ms_24h": 2000,
    }
    assert body["mean_submission_to_first_claim_ms_24h"] == 3000


def test_project_credentials_cannot_read_global_monitoring(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    key = issue_key(database, create_project(database, "tenant"))
    response = request(app, "GET", PREFIX + "/overview", headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 401
    assert request(app, "GET", "/api/v1/jobs", headers=HEADERS).status_code == 401
    assert request(app, "GET", "/api/v1/workers", headers=HEADERS).status_code == 404


def test_operator_lists_paginated_jobs_and_attempts_without_sensitive_data(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    tenant = create_project(database, "other project")
    with database.begin() as session:
        worker = factories.worker(session)
        job = factories.add(
            session,
            factories.job(
                tenant,
                status="DEAD_LETTER",
                attempt_count=1,
                completed_at=factories.LATER,
                payload={"private": SECRET},
                last_error=SECRET,
                idempotency_key=SECRET,
            ),
        )
        session.add(
            factories.attempt(
                job.id,
                worker.id,
                **(factories.FINISHED | {"outcome": "PERMANENT_ERROR", "error": SECRET}),
            )
        )
        session.add(factories.job(DEV_PROJECT_ID))
        job_id = job.id
    first = request(app, "GET", PREFIX + "/jobs?limit=1", headers=HEADERS)
    second = request(app, "GET", PREFIX + "/jobs?limit=1&offset=1", headers=HEADERS)
    assert first.status_code == second.status_code == 200
    assert first.json()["has_more"] and not second.json()["has_more"]
    assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]
    filtered = request(
        app, "GET", PREFIX + f"/jobs?status=DEAD_LETTER&project_id={tenant}", headers=HEADERS
    )
    assert [item["id"] for item in filtered.json()["items"]] == [str(job_id)]
    attempts = request(app, "GET", PREFIX + f"/jobs/{job_id}/attempts", headers=HEADERS)
    assert attempts.json()["items"][0]["outcome"] == "PERMANENT_ERROR"
    for response in (first, second, filtered, attempts):
        assert response.headers["cache-control"] == "no-store"
        assert SECRET not in response.text
        forbidden = {"payload", "result", "last_error", "error", "idempotency_key", "lease_token"}
        assert not forbidden & response.json()["items"][0].keys()
    missing = request(app, "GET", PREFIX + f"/jobs/{uuid4()}/attempts", headers=HEADERS)
    assert missing.status_code == 404
    assert request(app, "GET", PREFIX + "/jobs?limit=101", headers=HEADERS).status_code == 422


def test_operator_worker_listing_does_not_change_state(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    with database.begin() as session:
        worker = factories.worker(session)
        worker_id = worker.id
        session.add(factories.job(DEV_PROJECT_ID, **factories.running(worker_id)))
    response = request(app, "GET", PREFIX + "/workers?health=ONLINE", headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == str(worker_id)
    with database() as session:
        assert session.get_one(Worker, worker_id).shutdown_state == "ACTIVE"
        assert session.scalar(select(Job.status)) == "RUNNING"


def test_overview_uses_read_only_repeatable_read_transaction(
    database: sessionmaker[Session],
) -> None:
    with database() as session:
        overview(session, 15)
        assert session.scalar(text("SHOW transaction_read_only")) == "on"
        assert session.scalar(text("SHOW transaction_isolation")) == "repeatable read"
    with database() as session:
        assert session.scalar(text("SHOW transaction_read_only")) == "off"
        assert session.scalar(text("SHOW transaction_isolation")) == "read committed"
        assert session.scalar(select(func.count()).select_from(Project)) == 1
