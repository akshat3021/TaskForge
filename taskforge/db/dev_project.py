"""Create the fixed local development project: `python -m taskforge.db.dev_project`.

Run explicitly, never at application startup. Creates no credentials.
"""

import logging
import uuid

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import sessionmaker

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.engine import create_database_engine
from taskforge.db.models import Project

DEV_PROJECT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")

logger = logging.getLogger("taskforge.db.dev_project")


def ensure_dev_project(engine: Engine) -> bool:
    """Insert the development project if absent. Returns whether it was created."""
    statement = (
        insert(Project)
        .values(id=DEV_PROJECT_ID, name="local-development")
        .on_conflict_do_nothing(index_elements=[Project.id])
        .returning(Project.id)
    )
    with sessionmaker(engine).begin() as session:
        return session.execute(statement).scalar_one_or_none() is not None


def main() -> None:
    settings = Settings()
    if settings.environment != "local":
        raise SystemExit("Refusing: TASKFORGE_ENVIRONMENT must be 'local'")
    configure_logging(settings.log_level)
    engine = create_database_engine(settings)
    try:
        created = ensure_dev_project(engine)
    finally:
        engine.dispose()
    logger.info(
        "development project %s",
        "created" if created else "already exists",
        extra={"project_id": str(DEV_PROJECT_ID)},
    )


if __name__ == "__main__":
    main()
