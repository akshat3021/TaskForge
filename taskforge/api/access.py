"""Request boundary: local transport restrictions and project authentication."""

import re
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.api_keys import authenticate, token_id
from taskforge.core.rate_limit import admit_request
from taskforge.db.dev_project import DEV_PROJECT_ID
from taskforge.jobs.errors import RequestRejected

_LOOPBACK_CLIENTS = {"127.0.0.1", "::1"}
# Match the raw header; Starlette can fall back to the server address.
_LOCAL_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?", re.IGNORECASE)
_bearer = HTTPBearer(auto_error=False, scheme_name="TaskForgeKey")


def require_local_caller(request: Request) -> None:
    client = request.client.host if request.client else None
    hosts = request.headers.getlist("host")
    if client not in _LOOPBACK_CLIENTS or len(hosts) != 1 or not _LOCAL_HOST.fullmatch(hosts[0]):
        raise RequestRejected(403, "local_access_only", "Only local callers are allowed")
    # Browser signals supplement (not replace) loopback and Bearer checks.
    # The Vite proxy sends same-origin browser GETs to the monitoring prefix.
    sites = request.headers.getlist("sec-fetch-site")
    origins = request.headers.getlist("origin")
    allowed_origins = {f"{request.scope['scheme']}://{hosts[0].lower()}"}
    if request.method == "GET" and request.scope["path"].startswith("/api/v1/monitoring/"):
        allowed_origins.update({"http://127.0.0.1:5173", "http://127.0.0.1:4173"})
    if (
        len(sites) > 1
        or (sites and sites[0] not in {"same-origin", "none"})
        or len(origins) > 1
        or (origins and origins[0] not in allowed_origins)
    ):
        raise RequestRejected(403, "browser_origin_denied", "Cross-origin request denied")


def get_sessions(request: Request) -> sessionmaker[Session]:
    sessions = request.app.state.sessions
    if sessions is None:
        raise RequestRejected(503, "database_not_configured", "No database is configured")
    return sessions


Sessions = Annotated[sessionmaker[Session], Depends(get_sessions)]


def require_project(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
) -> UUID:
    headers = request.headers.getlist("authorization")
    if not request.app.state.api_auth_required:
        # Never silently interpret a supplied project credential as the development project.
        if headers:
            raise RequestRejected(403, "auth_disabled", "Credentials are disabled in local mode")
        return DEV_PROJECT_ID

    if (
        len(headers) == 1
        and credentials is not None
        and credentials.scheme.lower() == "bearer"
        and token_id(credentials.credentials) is not None
    ):
        sessions = get_sessions(request)
        project_id = authenticate(sessions, credentials.credentials)
        if project_id is not None:
            admit_request(sessions, project_id, request.app.state.api_requests_per_minute)
            return project_id
    raise RequestRejected(401, "invalid_api_key", "A valid API key is required")


ProjectId = Annotated[UUID, Depends(require_project)]
