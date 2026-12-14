from alembic import context
from sqlalchemy import Connection

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.engine import create_database_engine
from taskforge.db.models import Base


def migrate(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Offline SQL generation is not supported")

# Tests pass an open connection; the command line uses the configured database.
if (provided := context.config.attributes.get("connection")) is not None:
    migrate(provided)
else:
    settings = Settings()
    configure_logging(settings.log_level)
    engine = create_database_engine(settings, statement_timeout_ms=0)
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()
