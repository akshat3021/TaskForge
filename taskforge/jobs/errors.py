"""Validation helpers and the one expected-failure type, safe to show a caller."""

from collections.abc import Sequence


def contains_nul(value: object) -> bool:
    """Whether any string in a JSON value holds U+0000, which jsonb cannot store."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(contains_nul(part) for item in value.items() for part in item)
    return isinstance(value, list) and any(contains_nul(item) for item in value)


def field_path(location: Sequence[object], error_type: str, prefix: str = "") -> str:
    """A validation error's location without caller-chosen names (unknown fields)."""
    parts = [str(part) for part in location]
    if error_type == "extra_forbidden" and parts:
        parts[-1] = "<unknown field>"
    return (prefix + ".".join(parts))[:100]


class RequestRejected(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        fields: list[dict[str, str]] | None = None,
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.fields = fields
        self.retry_after = retry_after
