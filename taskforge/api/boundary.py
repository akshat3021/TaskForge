"""Small, process-local admission guard; no database or per-caller state."""

import math
import threading
import time

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from taskforge.api.access import require_local_caller
from taskforge.api.errors import error_response
from taskforge.jobs.errors import RequestRejected

_WINDOW_SECONDS = 60
MAX_QUERY_BYTES = 4096


class LocalAdmission:
    """One shared fixed window and in-flight counter per API process.

    All admitted requests count, including authentication failures. A short lock
    also makes this safe if an in-process ASGI test uses multiple event loops.
    """

    def __init__(self, limit: int, max_in_flight: int) -> None:
        self.limit = limit
        self.max_in_flight = max_in_flight
        self._lock = threading.Lock()
        self._started_at = time.monotonic()
        self._count = 0
        self._in_flight = 0

    def enter(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now - self._started_at >= _WINDOW_SECONDS:
                self._started_at = now
                self._count = 0
            if self._count >= self.limit:
                raise RequestRejected(
                    429,
                    "local_request_limit",
                    "Local API request budget reached",
                    retry_after=max(1, math.ceil(_WINDOW_SECONDS - (now - self._started_at))),
                )
            if self._in_flight >= self.max_in_flight:
                raise RequestRejected(503, "local_api_busy", "Local API is busy", retry_after=1)
            self._count += 1
            self._in_flight += 1

    def leave(self) -> None:
        with self._lock:
            self._in_flight -= 1


class LocalApiBoundary:
    """Reject before routing, authentication, body reading or DB access."""

    def __init__(self, app: ASGIApp, admission: LocalAdmission) -> None:
        self.app = app
        self.admission = admission

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return

        async def protected_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        try:
            request = Request(scope)
            require_local_caller(request)
            if len(scope["query_string"]) > MAX_QUERY_BYTES:
                raise RequestRejected(414, "query_too_large", "Query string exceeds 4 KiB")
            self.admission.enter()
        except RequestRejected as error:
            headers = {}
            if error.retry_after is not None:
                headers["Retry-After"] = str(error.retry_after)
            response = error_response(error.status_code, error.code, error.message, headers=headers)
            await response(scope, receive, protected_send)
            return

        try:
            await self.app(scope, receive, protected_send)
        finally:
            self.admission.leave()
