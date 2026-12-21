import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, inspect, text

from taskforge.db.engine import SCHEMA_REVISION, current_schema_revision
from taskforge.db.models import Base
from taskforge.db.safety import DISPOSABLE_MARKER

from .conftest import ROOT, run_migration

TABLES = {"projects", "jobs", "workers", "job_attempts", "job_events", "api_keys"}


def table_names(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names(schema="public"))


def test_downgrade_empties_the_schema_and_upgrade_restores_it(engine: Engine) -> None:
    try:
        run_migration(engine, "downgrade", "base")
        assert table_names(engine) == {"alembic_version"}
        assert current_schema_revision(engine) is None
    finally:
        run_migration(engine, "upgrade", "head")

    assert table_names(engine) == TABLES | {"alembic_version"}
    assert current_schema_revision(engine) == SCHEMA_REVISION


def test_alembic_autogenerate_finds_no_difference(engine: Engine) -> None:
    config = Config(ROOT / "alembic.ini")
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.check(config)  # Raises if models and migrated schema differ.


def definitions(connection: Connection, schema: str) -> set[tuple[str, ...]]:
    """Columns, constraints and indexes as PostgreSQL itself describes them."""
    queries = [
        "SELECT 'column', table_name, column_name, data_type, is_nullable, "
        "coalesce(column_default, ''), coalesce(identity_generation, '') "
        "FROM information_schema.columns "
        "WHERE table_schema = :schema AND table_name <> 'alembic_version'",
        "SELECT 'constraint', c.relname, k.conname, pg_get_constraintdef(k.oid) "
        "FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = :schema AND c.relname <> 'alembic_version'",
        "SELECT 'index', tablename, indexname, indexdef FROM pg_indexes "
        "WHERE schemaname = :schema AND tablename <> 'alembic_version'",
    ]
    return {
        tuple(str(value).replace(f"{schema}.", "") for value in row)
        for query in queries
        for row in connection.execute(text(query), {"schema": schema})
    }


def test_migration_and_models_define_identical_checks_and_indexes(connection: Connection) -> None:
    # Autogenerate does not compare CHECK constraints or index predicates, so ask PostgreSQL.
    connection.execute(text("CREATE SCHEMA orm_only"))
    Base.metadata.create_all(connection.execution_options(schema_translate_map={None: "orm_only"}))

    migrated, modelled = definitions(connection, "public"), definitions(connection, "orm_only")

    assert migrated == modelled
    assert sum(row[0] == "constraint" for row in migrated) > 30


def test_downgrade_is_refused_without_the_disposable_marker(engine: Engine) -> None:
    def mark(comment: str) -> None:
        with engine.begin() as connection:
            name = connection.execute(text("SELECT quote_ident(current_database())")).scalar_one()
            connection.exec_driver_sql(f"COMMENT ON DATABASE {name} IS {comment}")

    try:
        mark("NULL")
        with pytest.raises(RuntimeError, match="Refusing"):
            run_migration(engine, "downgrade", "base")
        assert table_names(engine) >= TABLES
    finally:
        mark(f"'{DISPOSABLE_MARKER}'")


@pytest.mark.parametrize(
    ("index", "query"),
    [
        (
            "ix_jobs_claim",
            "SELECT id FROM jobs WHERE status IN ('QUEUED', 'RETRY_WAIT') "
            "AND available_at <= now() AND attempt_count < max_attempts "
            "ORDER BY priority DESC, available_at, created_at, id "
            "FOR UPDATE SKIP LOCKED LIMIT 1",
        ),
        (
            "ix_jobs_lease_expiry",
            "SELECT id FROM jobs WHERE status = 'RUNNING' AND lease_expires_at <= now() "
            "ORDER BY lease_expires_at FOR UPDATE SKIP LOCKED LIMIT 1",
        ),
    ],
)
def test_planned_queue_queries_can_use_their_partial_index(
    connection: Connection, index: str, query: str
) -> None:
    # Shows only that the index matches the query's predicate and order, not that it is fast.
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    connection.execute(text("SET LOCAL enable_bitmapscan = off"))

    plan = "\n".join(connection.execute(text(f"EXPLAIN {query}")).scalars())

    assert index in plan
    assert "Sort" not in plan


def test_project_limits_upgrade_preserves_existing_project(engine: Engine) -> None:
    run_migration(engine, "downgrade", "0001")
    with engine.begin() as connection:
        project_id = connection.execute(
            text("INSERT INTO projects (name) VALUES ('upgrade-test') RETURNING id")
        ).scalar_one()
    try:
        run_migration(engine, "upgrade", "head")
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT name, request_window_started_at, request_window_count "
                    "FROM projects WHERE id = :id"
                ),
                {"id": project_id},
            ).one()
            assert tuple(row) == ("upgrade-test", None, 0)
    finally:
        run_migration(engine, "upgrade", "head")
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
