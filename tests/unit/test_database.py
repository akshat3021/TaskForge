"""Database behaviour that needs no PostgreSQL server."""

import asyncio
import io
import socket
import time
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db import dev_project
from taskforge.db.engine import SCHEMA_REVISION, create_database_engine
from taskforge.main import create_app

from ..client import get

URL = "postgresql+psycopg://app:hunter2@127.0.0.1:{port}/taskforge"


def assert_unavailable(app: FastAPI) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)

    response = get(app, "/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "readiness check failed" in log.getvalue()
    assert "hunter2" not in log.getvalue() + response.text


def test_not_ready_without_a_configured_database() -> None:
    assert_unavailable(create_app(Settings()))


def test_not_ready_but_live_when_the_server_refuses_connections() -> None:
    app = create_app(Settings(database_url=URL.format(port=1)))

    assert_unavailable(app)
    assert get(app, "/health/live").status_code == 200
    assert app.state.engine.pool.checkedout() == 0


def test_not_ready_when_libpq_rejects_an_option_value() -> None:
    assert_unavailable(create_app(Settings(database_url=URL.format(port=1) + "?sslmode=bogus")))


def test_readiness_gives_up_on_a_server_that_never_answers() -> None:
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        url = URL.format(port=silent.getsockname()[1])
        app = create_app(Settings(database_url=url, db_connect_timeout_seconds=2))
        started = time.monotonic()

        assert_unavailable(app)

        assert time.monotonic() - started < 10


def test_shutdown_disposes_the_connection_pool() -> None:
    app = create_app(Settings(database_url=URL.format(port=1)))
    original_pool = app.state.engine.pool

    async def run_lifespan() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(run_lifespan())

    assert app.state.engine.pool is not original_pool  # dispose() replaces the pool.


def test_engine_requires_a_url() -> None:
    with pytest.raises(ValueError, match="TASKFORGE_DATABASE_URL"):
        create_database_engine(Settings())


def test_expected_revision_is_the_migration_head() -> None:
    config = Config(Path(__file__).parents[2] / "alembic.ini")

    assert ScriptDirectory.from_config(config).get_current_head() == SCHEMA_REVISION


@pytest.mark.parametrize("environment", ["test", "production"])
def test_development_project_command_runs_only_locally(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    monkeypatch.setenv("TASKFORGE_ENVIRONMENT", environment)

    with pytest.raises(SystemExit, match="local"):
        dev_project.main()
