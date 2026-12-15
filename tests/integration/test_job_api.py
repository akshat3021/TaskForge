"""Submission, idempotency and queries against real PostgreSQL."""

import asyncio
import io
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, event, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.dev_project import DEV_PROJECT_ID, ensure_dev_project
from taskforge.db.engine import create_database_engine
from taskforge.db.models import Job, JobEvent, Project
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.registry import TASKS
from taskforge.jobs.submission import parse_submission, submit_job
from taskforge.main import create_app

from ..client import BASE_URL, get, request
from . import factories

SECRET = "PAYLOAD-MARKER"
BODY = {"task_type": "text.sha256", "payload": {"text": SECRET}}


def empty_tables(engine: Engine) -> None:
    # Destructive: `engine` has already verified that this database is disposable.
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE projects, workers, jobs, job_attempts, job_events CASCADE")
        )


@pytest.fixture
def database(engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Committed data with the development project; emptied afterwards."""
    empty_tables(engine)
    ensure_dev_project(engine)
    try:
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        empty_tables(engine)


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    # Generous waits so that 20 concurrent requests also pass on a slow machine.
    return test_settings.model_copy(
        update={
            "enabled_tasks": frozenset(TASKS),
            "db_connect_timeout_seconds": 30,  # Windows starts backends slowly.
            "db_pool_timeout_seconds": 30,
            "db_lock_timeout_ms": 20_000,
            "db_statement_timeout_ms": 30_000,
        }
    )


@pytest.fixture
def app(settings: Settings, database: sessionmaker[Session]) -> Iterator[FastAPI]:
    app = create_app(settings)
    try:
        yield app
        assert app.state.engine.pool.checkedout() == 0
    finally:
        app.state.engine.dispose()


def submit(app: FastAPI, body: Any = BODY, key: str | None = None) -> httpx.Response:
    headers = {"Idempotency-Key": key} if key else {}
    return request(app, "POST", "/api/v1/jobs", json=body, headers=headers)


def count(database: sessionmaker[Session], model: type) -> int:
    with database() as session:
        return session.scalar(select(func.count()).select_from(model))


def error_code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_new_job_is_durably_queued_with_one_event(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    response = submit(app)

    assert response.status_code == 202
    created = response.json()
    assert response.headers["location"] == f"/api/v1/jobs/{created['id']}"
    assert (created["status"], created["priority"], created["max_attempts"]) == ("QUEUED", 5, 3)
    assert created["idempotent_replay"] is False
    with database() as session:
        job = session.get_one(Job, uuid.UUID(created["id"]))
        assert job.project_id == DEV_PROJECT_ID
        assert (job.attempt_count, job.idempotency_key, job.payload) == (0, None, BODY["payload"])
        assert job.available_at == job.created_at
        assert [job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at] == [
            None
        ] * 4
        events = session.scalars(select(JobEvent).where(JobEvent.job_id == job.id)).all()
        assert [e.event_type for e in events] == ["SUBMITTED"]
        assert SECRET not in str(events[0].details)


def test_future_schedule_is_kept_and_past_schedule_means_now(app: FastAPI) -> None:
    future = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)

    later = submit(app, BODY | {"scheduled_at": future.isoformat()}).json()
    earlier = submit(app, BODY | {"scheduled_at": "2000-01-01T00:00:00Z"}).json()

    assert datetime.fromisoformat(later["available_at"]) == future
    assert earlier["available_at"] == earlier["created_at"]


def test_missing_development_project_is_a_configuration_error(
    app: FastAPI, engine: Engine, database: sessionmaker[Session]
) -> None:
    empty_tables(engine)

    response = submit(app)

    assert error_code(response) == (503, "project_not_configured")
    assert count(database, Project) == 0  # Never created implicitly.
    assert count(database, Job) == 0


def test_event_failure_rolls_back_the_job_without_leaking_database_text(
    app: FastAPI, engine: Engine, database: sessionmaker[Session]
) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE FUNCTION fail_event() RETURNS trigger LANGUAGE plpgsql AS "
            f"$$ BEGIN RAISE EXCEPTION '{SECRET} leaked by the database'; END $$"
        )
        connection.exec_driver_sql(
            "CREATE TRIGGER fail_event BEFORE INSERT ON job_events "
            "FOR EACH ROW EXECUTE FUNCTION fail_event()"
        )
    log = io.StringIO()
    configure_logging("INFO", log)
    try:
        response = submit(app, key="rollback")
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP FUNCTION fail_event() CASCADE")

    assert error_code(response) == (500, "internal_error")
    assert count(database, Job) == 0
    assert SECRET not in response.text + log.getvalue()
    assert '"sqlstate": "P0001"' in log.getvalue()


def test_identical_replay_returns_the_unchanged_job(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    first = submit(app, key="k1")
    with database.begin() as session:  # Stand in for later progress by a worker.
        session.execute(
            update(Job).values(status="SUCCEEDED", attempt_count=1, completed_at=func.now())
        )
    with database() as session:
        before = session.scalars(select(Job)).one().updated_at

    replay = submit(app, BODY | {"priority": 5, "max_attempts": 3}, key="k1")

    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["status"] == "SUCCEEDED"
    assert replay.json()["idempotent_replay"] is True
    assert (count(database, Job), count(database, JobEvent)) == (1, 1)
    with database() as session:
        assert session.scalars(select(Job)).one().updated_at == before


def test_reusing_a_key_for_a_different_request_conflicts(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    submit(app, key="k1")

    response = submit(app, BODY | {"priority": 9}, key="k1")

    assert error_code(response) == (409, "idempotency_conflict")
    assert SECRET not in response.text
    assert (count(database, Job), count(database, JobEvent)) == (1, 1)


def test_requests_without_a_key_are_independent(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    assert submit(app).json()["id"] != submit(app).json()["id"]
    assert count(database, Job) == 2


def test_keys_are_scoped_to_a_project(database: sessionmaker[Session]) -> None:
    other = uuid.uuid4()
    with database.begin() as session:
        session.add(Project(id=other, name="other"))
    submission = parse_submission(b'{"task_type":"math.sum","payload":{"values":[1]}}', TASKS)

    first, first_created = submit_job(database, DEV_PROJECT_ID, submission, "same")
    second, second_created = submit_job(database, other, submission, "same")

    assert first_created and second_created
    assert first.id != second.id


def test_lost_commit_acknowledgement_is_reported_and_resolved_by_replay(
    app: FastAPI, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_commit = Session.commit

    def commit_then_lose_the_connection(session: Session) -> None:
        real_commit(session)
        raise OperationalError("COMMIT", None, Exception("connection lost"))

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", commit_then_lose_the_connection)
        uncertain = submit(app, key="k1")

    assert error_code(uncertain) == (503, "submission_outcome_unknown")
    assert submit(app, key="k1").status_code == 200
    assert (count(database, Job), count(database, JobEvent)) == (1, 1)


def test_backend_killed_before_commit_saves_nothing(
    app: FastAPI, engine: Engine, database: sessionmaker[Session]
) -> None:
    def kill_backend(session: Session) -> None:
        pid = session.connection().execute(text("SELECT pg_backend_pid()")).scalar_one()
        with engine.connect() as killer:
            killer.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})

    event.listen(app.state.sessions, "before_commit", kill_backend)

    response = submit(app, key="k1")

    # The server cannot know that nothing was saved, so it says the outcome is unknown.
    assert error_code(response) == (503, "submission_outcome_unknown")
    assert (count(database, Job), count(database, JobEvent)) == (0, 0)


def wait_until_blocked(engine: Engine) -> None:
    query = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    for _ in range(500):
        with engine.connect() as connection:
            if connection.execute(query).scalar_one():
                return
        threading.Event().wait(0.02)
    pytest.fail("the competing insert never blocked")


@pytest.mark.parametrize("first_commits", [True, False])
def test_submission_waits_for_an_uncommitted_holder_of_the_same_key(
    settings: Settings, database: sessionmaker[Session], first_commits: bool
) -> None:
    submission = parse_submission(b'{"task_type":"math.sum","payload":{"values":[1]}}', TASKS)
    engine = create_database_engine(settings)
    sessions = sessionmaker(engine, expire_on_commit=False)
    try:
        with database() as holder, ThreadPoolExecutor(1) as pool:
            row = factories.job(
                DEV_PROJECT_ID, idempotency_key="k", request_fingerprint=submission.fingerprint
            )
            holder.add(row)
            holder.flush()  # Inserted but not committed: invisible to a check-then-insert.
            competing = pool.submit(submit_job, sessions, DEV_PROJECT_ID, submission, "k")
            wait_until_blocked(engine)
            assert not competing.done()
            holder.commit() if first_commits else holder.rollback()

            job, created = competing.result(timeout=30)

        assert created is not first_commits
        assert (job.id == row.id) is first_commits
        assert count(database, Job) == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("variants", [1, 2])
def test_twenty_simultaneous_submissions_of_one_key(
    settings: Settings, database: sessionmaker[Session], variants: int
) -> None:
    """One variant: identical requests. Two: ten each of two conflicting requests."""
    engine = create_database_engine(settings.model_copy(update={"db_pool_size": 20}))
    sessions = sessionmaker(engine, expire_on_commit=False)  # One Session per call/thread.
    bodies = [
        f'{{"task_type":"math.sum","payload":{{"values":[{number % variants}]}}}}'.encode()
        for number in range(20)
    ]
    start = threading.Barrier(20)

    def attempt(body: bytes) -> tuple[str, str]:
        submission = parse_submission(body, TASKS)
        start.wait(timeout=30)
        try:
            job, created = submit_job(sessions, DEV_PROJECT_ID, submission, "race")
        except RequestRejected as error:
            return error.code, submission.fingerprint
        return ("created" if created else "replayed"), str(job.id)

    try:
        with ThreadPoolExecutor(20) as pool:
            outcomes = list(pool.map(attempt, bodies))
    finally:
        engine.dispose()

    kinds = [kind for kind, _ in outcomes]
    matching = 20 // variants
    assert kinds.count("created") == 1
    assert kinds.count("replayed") == matching - 1
    assert kinds.count("idempotency_conflict") == 20 - matching
    assert len({value for kind, value in outcomes if kind != "idempotency_conflict"}) == 1
    assert (count(database, Job), count(database, JobEvent)) == (1, 1)


def test_twenty_concurrent_http_requests_create_one_job(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    async def send_all() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            headers = {"Idempotency-Key": "http-race"}
            return await asyncio.gather(
                *(client.post("/api/v1/jobs", json=BODY, headers=headers) for _ in range(20))
            )

    responses = asyncio.run(send_all())

    assert sorted(r.status_code for r in responses) == [200] * 19 + [202]
    assert len({r.json()["id"] for r in responses}) == 1
    assert (count(database, Job), count(database, JobEvent)) == (1, 1)


def test_detail_events_and_empty_attempts(app: FastAPI) -> None:
    job_id = submit(app).json()["id"]

    detail = get(app, f"/api/v1/jobs/{job_id}").json()
    events = get(app, f"/api/v1/jobs/{job_id}/events").json()
    attempts = get(app, f"/api/v1/jobs/{job_id}/attempts").json()

    assert detail["payload"] == BODY["payload"]
    assert not {"lease_token", "request_fingerprint", "idempotency_key"} & detail.keys()
    assert [(e["event_type"], e["metadata"]["priority"]) for e in events["items"]] == [
        ("SUBMITTED", 5)
    ]
    assert attempts == {"items": [], "limit": 20, "offset": 0, "has_more": False}


def test_attempts_are_listed_without_the_lease_token(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    with database.begin() as session:
        machine = factories.worker(session)
        job = factories.add(session, factories.job(DEV_PROJECT_ID, **factories.running(machine.id)))
        factories.add(session, factories.attempt(job.id, machine.id))
        token = str(job.lease_token)

    attempts = get(app, f"/api/v1/jobs/{job.id}/attempts")
    detail = get(app, f"/api/v1/jobs/{job.id}")

    assert [a["attempt_number"] for a in attempts.json()["items"]] == [1]
    assert token not in attempts.text + detail.text


@pytest.mark.parametrize("suffix", ["", "/events", "/attempts"])
def test_missing_and_foreign_jobs_are_indistinguishable(
    app: FastAPI, database: sessionmaker[Session], suffix: str
) -> None:
    with database.begin() as session:
        owner = factories.project(session)
        foreign = factories.add(session, factories.job(owner.id))

    missing = get(app, f"/api/v1/jobs/{uuid.uuid4()}{suffix}")
    hidden = get(app, f"/api/v1/jobs/{foreign.id}{suffix}")

    assert missing.status_code == hidden.status_code == 404
    assert missing.json() == hidden.json()
    assert get(app, "/api/v1/jobs").json()["items"] == []
    assert error_code(get(app, "/api/v1/jobs/not-a-uuid")) == (422, "invalid_request")


def test_listing_filters_and_paginates_in_a_stable_order(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    created = datetime(2026, 1, 1, tzinfo=UTC)
    ids = sorted((uuid.uuid4() for _ in range(5)), reverse=True)
    with database.begin() as session:
        for index, job_id in enumerate(ids):
            # Identical timestamps: only the ID tiebreaker can order these.
            session.add(
                factories.job(DEV_PROJECT_ID, id=job_id, created_at=created, priority=index % 2)
            )

    def listed(query: str) -> tuple[list[str], bool]:
        page = get(app, f"/api/v1/jobs?{query}").json()
        return [item["id"] for item in page["items"]], page["has_more"]

    expected = [str(job_id) for job_id in ids]
    assert listed("limit=2") == (expected[:2], True)
    assert listed("limit=2&offset=4") == (expected[4:], False)
    assert listed("limit=5") == (expected, False)
    assert listed("offset=5") == ([], False)
    assert listed("priority=1") == ([expected[1], expected[3]], False)
    assert listed("status=QUEUED&task_type=math.sum") == (expected, False)
    assert listed("status=RUNNING") == ([], False)
    assert listed("task_type=text.sha256") == ([], False)
    assert "payload" not in get(app, "/api/v1/jobs").json()["items"][0]
