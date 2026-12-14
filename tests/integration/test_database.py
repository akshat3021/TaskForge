import uuid

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from taskforge.core.config import Settings
from taskforge.db.dev_project import DEV_PROJECT_ID, ensure_dev_project
from taskforge.db.engine import create_database_engine
from taskforge.db.models import Project

from .factories import job


def test_failed_transaction_persists_nothing_and_returns_its_connection(engine: Engine) -> None:
    sessions = sessionmaker(engine)
    project_id = uuid.uuid4()

    with pytest.raises(IntegrityError), sessions.begin() as session:
        session.add(Project(id=project_id, name="rolled back"))
        session.flush()
        session.add(job(project_id, priority=99))

    with sessions() as session:
        assert session.get(Project, project_id) is None
    assert engine.pool.checkedout() == 0


def test_successful_transaction_commits(engine: Engine) -> None:
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        row = Project(name="committed")
        session.add(row)
        session.flush()
        project_id = row.id

    with sessions.begin() as session:
        found = session.get(Project, project_id)
        assert found is not None
        session.delete(found)


def test_development_project_is_created_once(engine: Engine) -> None:
    sessions = sessionmaker(engine)
    try:
        assert ensure_dev_project(engine) is True
        assert ensure_dev_project(engine) is False
        with sessions() as session:
            assert session.scalar(select(func.count()).select_from(Project)) == 1
    finally:
        with sessions.begin() as session:
            if row := session.get(Project, DEV_PROJECT_ID):
                session.delete(row)


def test_connections_use_the_configured_isolation_and_timeouts(engine: Engine) -> None:
    with engine.connect() as connection:
        show = lambda name: connection.execute(text(f"SHOW {name}")).scalar_one()  # noqa: E731

        assert show("transaction_isolation") == "read committed"
        assert show("statement_timeout") == "5s"
        assert show("lock_timeout") == "2s"
        assert show("idle_in_transaction_session_timeout") == "10s"
        assert show("TimeZone") == "UTC"


def test_statement_and_lock_waits_are_bounded(test_settings: Settings, engine: Engine) -> None:
    impatient = create_database_engine(
        test_settings.model_copy(update={"db_lock_timeout_ms": 100}), statement_timeout_ms=500
    )
    project_id = uuid.uuid4()
    try:
        with sessionmaker(engine).begin() as session:
            session.add(Project(id=project_id, name="locked"))
        with impatient.connect() as connection, pytest.raises(OperationalError) as slow:
            connection.execute(text("SELECT pg_sleep(5)"))
        assert slow.value.orig.sqlstate == "57014"  # query_canceled

        lock = text("SELECT id FROM projects WHERE id = :id FOR UPDATE").bindparams(id=project_id)
        with engine.connect() as holder, impatient.connect() as waiter:
            holder.execute(lock)
            with pytest.raises(OperationalError) as blocked:
                waiter.execute(lock)
        assert blocked.value.orig.sqlstate == "55P03"  # lock_not_available
    finally:
        impatient.dispose()
        with sessionmaker(engine).begin() as session:
            session.delete(session.get_one(Project, project_id))
