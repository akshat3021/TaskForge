"""Positive identification of databases that may be destroyed.

A database is disposable only if someone has explicitly marked it:

    COMMENT ON DATABASE <name> IS 'taskforge:disposable-test';

Its name is never taken as evidence.
"""

from sqlalchemy import Connection, text

DISPOSABLE_MARKER = "taskforge:disposable-test"


def require_disposable_database(connection: Connection) -> None:
    comment = connection.execute(
        text(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
            "WHERE datname = current_database()"
        )
    ).scalar_one()
    if comment != DISPOSABLE_MARKER:
        raise RuntimeError(
            "Refusing a destructive operation: this database is not marked "
            f"'{DISPOSABLE_MARKER}' (see taskforge/db/safety.py)"
        )
