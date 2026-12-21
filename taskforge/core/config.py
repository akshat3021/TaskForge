"""Typed process configuration, read from TASKFORGE_* variables and an optional .env file."""

import re
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Connection options a URL may carry. An allowlist keeps credentials (password, sslpassword)
# and overrides of host or session settings (host, options) out of the query string.
_URL_QUERY_OPTIONS = frozenset(
    {"sslmode", "sslrootcert", "sslcert", "sslkey", "channel_binding", "application_name"}
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TASKFORGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        # .env is shared with Docker Compose, which needs unprefixed POSTGRES_* keys.
        extra="ignore",
        # Validation errors are printed at startup and must not echo credentials.
        hide_input_in_errors=True,
        frozen=True,
    )

    app_name: str = Field(default="TaskForge", min_length=1, max_length=100)
    # Defaults to the most restrictive mode; local development opts in explicitly.
    environment: Literal["local", "test", "production"] = "production"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr | None = None
    # Opt out only for a trusted, loopback development instance.
    api_auth_required: bool = True
    # Optional, separate local monitoring credential. Never a project key.
    operator_token: SecretStr | None = None
    api_max_active_jobs: int = Field(default=1000, ge=1, le=100_000)
    api_requests_per_minute: int = Field(default=120, ge=1, le=100_000)
    # Process-local pre-authentication guard; separate from the shared project budget.
    api_local_requests_per_minute: int = Field(default=600, ge=1, le=100_000)
    api_local_max_in_flight: int = Field(default=32, ge=1, le=128)
    api_body_timeout_seconds: float = Field(default=10, ge=0.1, le=60)
    # Comma-separated task types that may be submitted. Nothing is enabled by default.
    enabled_tasks: Annotated[frozenset[str], NoDecode] = frozenset()
    # Small by default: every connection is a PostgreSQL backend process.
    db_pool_size: int = Field(default=3, ge=1, le=20)
    db_max_overflow: int = Field(default=2, ge=0, le=20)
    db_pool_timeout_seconds: float = Field(default=3, gt=0, le=30)
    db_connect_timeout_seconds: int = Field(default=3, ge=2, le=30)  # libpq's minimum is 2.
    db_statement_timeout_ms: int = Field(default=5000, ge=100, le=60_000)
    db_lock_timeout_ms: int = Field(default=2000, ge=100, le=60_000)

    # Worker timing (Phase 2A). Short values exist so tests need no long waits.
    worker_lease_seconds: int = Field(default=30, ge=1, le=300)
    worker_renew_interval_seconds: float = Field(default=5, gt=0, le=60)
    worker_poll_min_seconds: float = Field(default=0.5, gt=0, le=10)
    worker_poll_max_seconds: float = Field(default=2, gt=0, le=60)
    worker_control_statement_timeout_ms: int = Field(default=4000, ge=100, le=60_000)
    worker_control_join_timeout_seconds: float = Field(default=15, gt=0, le=120)
    worker_watchdog_grace_seconds: float = Field(default=2, gt=0, le=10)
    worker_recovery_interval_seconds: float = Field(default=5, gt=0, le=60)
    worker_recovery_batch_size: int = Field(default=10, ge=1, le=100)
    worker_heartbeat_interval_seconds: float = Field(default=5, gt=0, le=60)
    # A worker whose heartbeat is this old is reported OFFLINE (observation only).
    worker_offline_threshold_seconds: float = Field(default=15, gt=0, le=600)

    @field_validator("operator_token")
    @classmethod
    def validate_operator_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(r"tfo_[0-9a-f]{64}", value.get_secret_value()):
            raise ValueError("operator token must be tfo_ followed by 64 lowercase hex digits")
        return value

    @model_validator(mode="after")
    def check_worker_timing(self) -> "Settings":
        if self.worker_renew_interval_seconds >= self.worker_lease_seconds:
            raise ValueError("worker_renew_interval_seconds must be below worker_lease_seconds")
        if self.worker_poll_min_seconds > self.worker_poll_max_seconds:
            raise ValueError("worker_poll_min_seconds must not exceed worker_poll_max_seconds")
        if self.worker_heartbeat_interval_seconds * 2 > self.worker_offline_threshold_seconds:
            raise ValueError(
                "worker_offline_threshold_seconds must be at least twice the heartbeat"
            )
        # Idle workers heartbeat between polls, so polling must not be slower than heartbeats.
        if self.worker_poll_max_seconds > self.worker_heartbeat_interval_seconds:
            raise ValueError("worker_poll_max_seconds must not exceed the heartbeat interval")
        # One stuck control statement must neither make a live worker look offline nor
        # be mistaken for a stalled control thread.
        control_wait = (self.db_lock_timeout_ms + self.worker_control_statement_timeout_ms) / 1000
        if control_wait >= self.worker_offline_threshold_seconds:
            raise ValueError(
                "control lock and statement timeouts must be below the offline threshold"
            )
        if control_wait >= self.worker_control_join_timeout_seconds:
            raise ValueError("control lock and statement timeouts must be below the join timeout")
        return self

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("enabled_tasks", mode="before")
    @classmethod
    def split_task_list(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(name.strip() for name in value.split(",") if name.strip())
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        message = (
            "expected postgresql+psycopg://user:password@host:port/database, percent-encoded, "
            "with only TLS and application_name query parameters"
        )
        raw = value.get_secret_value()
        # urlsplit silently drops tabs and newlines, so check the raw string first.
        if (
            any(char.isspace() or not char.isprintable() for char in raw)
            or "#" in raw
            or re.search(r"%(?![0-9A-Fa-f]{2})", raw)
        ):
            raise ValueError(message)
        try:
            url = urlsplit(raw)
            _ = url.port  # Raises for a non-numeric or out-of-range port.
            query = parse_qsl(url.query, strict_parsing=True) if url.query else []
        except ValueError:
            # The parser's message can quote part of a password, so do not chain it.
            raise ValueError(message) from None
        names = [name for name, _ in query]
        if (
            url.scheme != "postgresql+psycopg"
            or not url.hostname
            or not url.path.strip("/")
            or url.netloc.count("@") > 1
            or not set(names) <= _URL_QUERY_OPTIONS
            or len(names) != len(set(names))
        ):
            raise ValueError(message)
        return value
