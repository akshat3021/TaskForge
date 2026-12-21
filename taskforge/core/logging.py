"""JSON logging on the standard library.

Redaction covers structured fields with sensitive names, URL credentials and
complete TaskForge-format tokens. Arbitrary secrets are not recognisable, so
callers must not put secrets in log messages.
"""

import json
import logging
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TextIO

REDACTED = "[REDACTED]"

_HANDLER_NAME = "taskforge-json"
# Compared against names lower-cased with "-" and "_" removed.
_SENSITIVE_NAMES = (
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "privatekey",
    "credential",
    "authorization",
    "cookie",
    "databaseurl",
    "dsn",
)
_URL_CREDENTIALS = re.compile(r"(?<=://)[^/\s'\"]+(?=@)")
_TASKFORGE_TOKEN = re.compile(r"tf_[0-9a-f]{32}\.[0-9a-f]{64}|tfo_[0-9a-f]{64}", re.IGNORECASE)
# Attributes every LogRecord has; anything else was passed through `extra=`.
_STANDARD_ATTRIBUTES = frozenset(logging.makeLogRecord({}).__dict__) | {
    "message",
    "asctime",
    "taskName",
    "color_message",  # Uvicorn's ANSI-coloured duplicate of the message.
}


def _scrub(text: str) -> str:
    return _TASKFORGE_TOKEN.sub(REDACTED, _URL_CREDENTIALS.sub(REDACTED, text))


def _sanitize(key: str, value: object) -> object:
    normalized = key.lower().replace("-", "").replace("_", "")
    if any(name in normalized for name in _SENSITIVE_NAMES):
        return REDACTED
    if isinstance(value, Mapping):
        return {_scrub(str(k)): _sanitize(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_sanitize(key, item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None  # JSON has no NaN or Infinity.
    if value is None or isinstance(value, bool | int):
        return value
    return _scrub(str(value))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # A formatting error here would make logging print the raw arguments to stderr.
        try:
            message, format_error = record.getMessage(), False
        except (TypeError, ValueError, KeyError):
            message, format_error = str(record.msg), True
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": _scrub(message),
        }
        if format_error:
            entry["format_error"] = True
        context = {
            key: _sanitize(key, value)
            for key, value in record.__dict__.items()
            if key not in _STANDARD_ATTRIBUTES
        }
        if context:
            entry["context"] = context
        if record.exc_info:
            entry["exception"] = _scrub(self.formatException(record.exc_info))
        return json.dumps(entry, allow_nan=False)


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """Install one JSON handler on the root logger. Safe to call repeatedly."""
    root = logging.getLogger()
    for handler in root.handlers[:]:
        if handler.get_name() == _HANDLER_NAME:
            root.removeHandler(handler)

    handler = logging.StreamHandler(stream)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)

    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
        server_logger.setLevel(logging.NOTSET)

    # Access lines include raw query strings, which may carry secrets sent by mistake.
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
