"""Fixtures for tests against a real, explicitly disposable PostgreSQL 17 database.

The suite destroys the schema. It runs only when TASKFORGE_TEST_DATABASE_URL names a
database carrying the disposable marker and differing from the application database.
It fails, rather than skips, when that is not the case.
"""

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.dev_project import ensure_dev_project
from taskforge.db.engine import create_database_engine
from taskforge.db.safety import require_disposable_database

ROOT = Path(__file__).parents[2]
# Read at import, before fixtures hide the developer's environment.
TEST_URL = os.environ.get("TASKFORGE_TEST_DATABASE_URL")


def _target(url: str) -> tuple[str | None, int, str | None]:
    parsed = make_url(url)
    host = "127.0.0.1" if parsed.host in {"localhost", "::1"} else parsed.host
    return host, parsed.port or 5432, parsed.database


def run_migration(engine: Engine, action: str, revision: str) -> None:
    config = Config(ROOT / "alembic.ini")
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        getattr(command, action)(config, revision)


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    if not TEST_URL:
        pytest.fail("TASKFORGE_TEST_DATABASE_URL is not set; integration tests NOT RUN")
    application = Settings(_env_file=ROOT / ".env").database_url
    if application and _target(application.get_secret_value()) == _target(TEST_URL):
        pytest.fail("The test database must not be the application database")
    return Settings(
        _env_file=None, database_url=TEST_URL, environment="test", api_auth_required=False
    )


@pytest.fixture(scope="session")
def engine(test_settings: Settings) -> Iterator[Engine]:
    engine = create_database_engine(test_settings)
    try:
        with engine.connect() as connection:
            require_disposable_database(connection)
            version = int(connection.execute(text("SHOW server_version_num")).scalar_one())
        if version // 10_000 != 17:
            pytest.fail(f"PostgreSQL 17 required, found server_version_num={version}")
        run_migration(engine, "downgrade", "base")
        run_migration(engine, "upgrade", "head")
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def connection(engine: Engine) -> Iterator[Connection]:
    """A connection whose outer transaction is always rolled back."""
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


@pytest.fixture
def session(connection: Connection) -> Iterator[Session]:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        yield session


def empty_tables(engine: Engine) -> None:
    # Destructive: `engine` has already verified that this database is disposable.
    with engine.begin() as connection:
        tables = "projects, workers, jobs, job_attempts, job_events"
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def database(engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Committed data with the development project; emptied afterwards."""
    empty_tables(engine)
    ensure_dev_project(engine)
    try:
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        empty_tables(engine)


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
    pytest.fail("the competing statement never blocked")
