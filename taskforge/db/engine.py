"""Engine construction and the schema check used by readiness.

Sessions are SQLAlchemy's own: `with sessionmaker(engine).begin() as session:` is one
transaction that commits on success, rolls back on error and always closes.
"""

from sqlalchemy import Engine, create_engine, text

from taskforge.core.config import Settings

# Bump together with each new migration; a test compares it with the Alembic head.
SCHEMA_REVISION = "0002"
_IDLE_IN_TRANSACTION_TIMEOUT_MS = 10_000


def create_database_engine(
    settings: Settings, *, statement_timeout_ms: int | None = None
) -> Engine:
    """Build a pooled engine. No connection is opened until first use.

    `statement_timeout_ms` overrides the configured value; 0 disables it (migrations).
    """
    if settings.database_url is None:
        raise ValueError("TASKFORGE_DATABASE_URL is not configured")
    if statement_timeout_ms is None:
        statement_timeout_ms = settings.db_statement_timeout_ms
    session_options = {
        "statement_timeout": statement_timeout_ms,
        "lock_timeout": settings.db_lock_timeout_ms,
        "idle_in_transaction_session_timeout": _IDLE_IN_TRANSACTION_TIMEOUT_MS,
        "timezone": "UTC",
    }
    return create_engine(
        settings.database_url.get_secret_value(),
        isolation_level="READ COMMITTED",
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_pre_ping=True,
        # Omits bound parameters from exception text. PostgreSQL's error DETAIL can still
        # quote row values, so never log or return database error messages for writes.
        hide_parameters=True,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "options": " ".join(f"-c {name}={value}" for name, value in session_options.items()),
        },
    )


def describe_database_error(error: Exception) -> dict[str, str | None]:
    """The loggable facts of a database error. Its message can quote row values."""
    original = getattr(error, "orig", None)
    diagnostic = getattr(original, "diag", None)
    return {
        "error_class": type(error).__name__,
        "sqlstate": getattr(original, "sqlstate", None),
        "constraint": getattr(diagnostic, "constraint_name", None),
    }


def current_schema_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()
