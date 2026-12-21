import io
import json
import logging
from datetime import datetime
from types import MappingProxyType

import pytest

from taskforge.core.logging import REDACTED, configure_logging

logger = logging.getLogger("taskforge.test")


def capture(level: str = "INFO") -> io.StringIO:
    stream = io.StringIO()
    configure_logging(level, stream)
    return stream


def test_emits_one_json_object_with_core_fields() -> None:
    stream = capture()

    logger.info("job %s accepted", 7)

    entry = json.loads(stream.getvalue())
    assert entry["message"] == "job 7 accepted"
    assert entry["severity"] == "INFO"
    assert entry["logger"] == "taskforge.test"
    assert datetime.fromisoformat(entry["timestamp"]).utcoffset().total_seconds() == 0


def test_redacts_sensitive_fields_at_any_depth() -> None:
    stream = capture()

    logger.info(
        "request",
        extra={
            "api_key": "k-123",
            "lease_token": "t-456",
            "headers": {"Authorization": "Bearer b-789", "accept": "json"},
            "items": [{"password": "p-000"}],
        },
    )

    output = stream.getvalue()
    for secret in ("k-123", "t-456", "b-789", "p-000"):
        assert secret not in output
    context = json.loads(output)["context"]
    assert context["api_key"] == REDACTED
    assert context["headers"] == {"Authorization": REDACTED, "accept": "json"}


@pytest.mark.parametrize("name", ["apiKey", "x-apikey", "passwd", "private_key", "credentials"])
def test_redacts_alternative_spellings_of_sensitive_names(name: str) -> None:
    stream = capture()

    logger.info("request", extra={name: "v-123"})

    assert json.loads(stream.getvalue())["context"][name] == REDACTED


def test_redacts_inside_mappings_that_are_not_dicts() -> None:
    # Starlette's Headers is such a mapping; stringifying it would expose Authorization.
    stream = capture()

    logger.info("request", extra={"headers": MappingProxyType({"authorization": "b-789"})})

    assert json.loads(stream.getvalue())["context"]["headers"] == {"authorization": REDACTED}


def test_bad_format_arguments_do_not_reach_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    stream = capture()
    # pytest's own capture handler would raise on this record before we could inspect ours.
    isolated = logging.Logger("isolated")
    isolated.handlers = logging.getLogger().handlers[-1:]

    isolated.info("connect %s %s", "postgresql://app:hunter2@localhost/db")

    assert json.loads(stream.getvalue())["message"] == "connect %s %s"
    assert json.loads(stream.getvalue())["format_error"] is True
    assert "hunter2" not in stream.getvalue() + capsys.readouterr().err


def test_scrubs_url_credentials_from_messages_and_tracebacks() -> None:
    stream = capture()
    url = "postgresql+psycopg://app:hunter2@localhost/db"

    try:
        raise RuntimeError(f"cannot connect to {url}")
    except RuntimeError:
        logger.exception("startup failed for %s", url)

    assert "hunter2" not in stream.getvalue()
    assert "RuntimeError" in json.loads(stream.getvalue())["exception"]


def test_respects_the_configured_level() -> None:
    stream = capture("WARNING")

    logger.info("ignored")

    assert stream.getvalue() == ""


def test_repeated_configuration_does_not_duplicate_output() -> None:
    capture()
    stream = capture()

    logger.info("once")

    assert len(stream.getvalue().splitlines()) == 1


def test_server_errors_are_json_and_access_lines_are_suppressed() -> None:
    stream = capture()

    logging.getLogger("uvicorn.error").info("started")
    logging.getLogger("uvicorn.access").info("GET /?api_key=oops")

    assert json.loads(stream.getvalue())["logger"] == "uvicorn.error"
    assert "oops" not in stream.getvalue()


def test_non_finite_floats_become_null_at_any_depth() -> None:
    stream = capture()
    values = [float("nan"), float("inf"), float("-inf")]

    logger.info("stats", extra={"ratio": values[0], "nested": {"values": values, "ok": 1.5}})

    def reject(token: str) -> None:
        raise AssertionError(f"non-standard JSON token: {token}")

    context = json.loads(stream.getvalue(), parse_constant=reject)["context"]
    assert context == {"ratio": None, "nested": {"values": [None, None, None], "ok": 1.5}}


@pytest.mark.parametrize("token", ["tf_" + "a" * 32 + "." + "b" * 64, "tfo_" + "c" * 64])
def test_scrubs_taskforge_tokens_from_messages_context_and_tracebacks(token: str) -> None:
    stream = capture()
    try:
        raise RuntimeError(f"unexpected credential {token}")
    except RuntimeError:
        logger.exception("unexpected %s", token, extra={"value": {token: token}})
    assert token not in stream.getvalue()
    entry = json.loads(stream.getvalue())
    assert entry["message"] == f"unexpected {REDACTED}"
    assert entry["context"]["value"] == {REDACTED: REDACTED}
    assert REDACTED in entry["exception"]
