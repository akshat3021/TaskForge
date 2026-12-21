import pytest

from deploy.smoke import require_sandbox
from taskforge.core.config import Settings

URL = "postgresql+psycopg://taskforge:example@postgres:5432/taskforge_sandbox"


def test_smoke_accepts_only_authenticated_local_sandbox() -> None:
    require_sandbox(Settings(environment="local", database_url=URL))


@pytest.mark.parametrize(
    ("environment", "auth", "url"),
    [
        ("production", True, URL),
        ("test", True, URL),
        ("local", False, URL),
        ("local", True, None),
        ("local", True, URL.replace("taskforge_sandbox", "taskforge")),
        ("local", True, URL.replace("taskforge_sandbox", "taskforge_test")),
        ("local", True, URL.replace("@postgres:", "@127.0.0.1:")),
    ],
)
def test_smoke_refuses_other_environments_and_databases(
    environment: str, auth: bool, url: str | None
) -> None:
    settings = Settings(environment=environment, api_auth_required=auth, database_url=url)
    with pytest.raises(RuntimeError, match="isolated Compose sandbox"):
        require_sandbox(settings)
