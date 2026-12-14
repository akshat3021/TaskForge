import httpx
from sqlalchemy import Engine, text

from taskforge.core.config import Settings
from taskforge.db.engine import SCHEMA_REVISION
from taskforge.main import create_app

from ..client import get


def readiness(settings: Settings) -> tuple[httpx.Response, int]:
    app = create_app(settings)
    try:
        response = get(app, "/health/ready")
        return response, app.state.engine.pool.checkedout()
    finally:
        app.state.engine.dispose()


def set_revision(engine: Engine, revision: str) -> None:
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": revision})


def test_ready_when_the_schema_is_current(test_settings: Settings, engine: Engine) -> None:
    response, checked_out = readiness(test_settings)

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert checked_out == 0


def test_not_ready_when_the_schema_revision_differs(
    test_settings: Settings, engine: Engine
) -> None:
    try:
        set_revision(engine, "9999")
        response, checked_out = readiness(test_settings)
    finally:
        set_revision(engine, SCHEMA_REVISION)

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert checked_out == 0
