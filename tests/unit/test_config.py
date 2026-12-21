from pathlib import Path

import pytest
from pydantic import ValidationError

from taskforge.core.config import Settings


def test_defaults_are_restrictive_and_need_no_database() -> None:
    settings = Settings()

    assert settings.environment == "production"
    assert settings.log_level == "INFO"
    assert settings.database_url is None


def test_reads_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql+psycopg://app:s3cret@localhost:5432/taskforge"
    monkeypatch.setenv("TASKFORGE_ENVIRONMENT", "local")
    monkeypatch.setenv("TASKFORGE_LOG_LEVEL", "debug")
    monkeypatch.setenv("TASKFORGE_DATABASE_URL", url)

    settings = Settings()

    assert settings.environment == "local"
    assert settings.log_level == "DEBUG"
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert "s3cret" not in repr(settings)


def test_dotenv_file_may_also_hold_compose_variables(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("TASKFORGE_ENVIRONMENT=local\nPOSTGRES_PASSWORD=x\n")

    assert Settings().environment == "local"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TASKFORGE_ENVIRONMENT", "staging"),
        ("TASKFORGE_LOG_LEVEL", "verbose"),
        ("TASKFORGE_APP_NAME", "x" * 101),
        ("TASKFORGE_DATABASE_URL", "sqlite:///jobs.db"),
        ("TASKFORGE_DATABASE_URL", "postgresql://u:p@localhost/db"),
        ("TASKFORGE_DATABASE_URL", "postgresql+psycopg://u:p@localhost"),
        ("TASKFORGE_DATABASE_URL", "postgresql+psycopg://u:p@localhost:99999/db"),
    ],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    "url",
    [
        "mysql://app:hunter2@localhost/db",
        # An unencoded '#' makes the parser read part of the password as the port.
        "postgresql+psycopg://app:hunter2#x@localhost/db",
    ],
)
def test_validation_error_does_not_echo_the_password(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("TASKFORGE_DATABASE_URL", url)

    with pytest.raises(ValidationError) as error:
        Settings()

    assert "hunter2" not in str(error.value)


_BASE = "postgresql+psycopg://app:hunter2@localhost:5432/taskforge"


@pytest.mark.parametrize(
    "url",
    [
        f"{_BASE}#fragment",
        f"{_BASE} ",
        f"{_BASE}\n",
        "postgresql+psycopg://app:hunter 2@localhost/taskforge",
        "postgresql+psycopg://app:hunter2@@localhost/taskforge",
        "postgresql+psycopg://app:hunter2%zz@localhost/taskforge",
        f"{_BASE}?password=hunter2",
        f"{_BASE}?pass%77ord=hunter2",
        f"{_BASE}?sslpassword=hunter2",
        f"{_BASE}?sslmode=require&sslmode=disable",
        f"{_BASE}?options=-c%20statement_timeout%3D0",
        f"{_BASE}?host=elsewhere",
        f"{_BASE}?sslmode",
    ],
)
def test_rejects_malformed_urls_and_unlisted_query_parameters(url: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(database_url=url)

    assert "hunter" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        f"{_BASE}?sslmode=require",
        f"{_BASE}?sslmode=verify-full&sslrootcert=%2Fetc%2Fca.pem",
        "postgresql+psycopg://app:p%40ss%23word@[::1]:5432/taskforge",
    ],
)
def test_accepts_connection_options_and_encoded_passwords(url: str) -> None:
    assert Settings(database_url=url).database_url is not None


@pytest.mark.parametrize(
    "name", ["TASKFORGE_API_MAX_ACTIVE_JOBS", "TASKFORGE_API_REQUESTS_PER_MINUTE"]
)
@pytest.mark.parametrize("value", ["0", "-1", "100001", "not-a-number"])
def test_project_limits_require_bounded_positive_integers(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()
