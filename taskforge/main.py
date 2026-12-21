"""API application factory. Run with `uvicorn --factory taskforge.main:create_app`."""

import hashlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from taskforge.api import jobs, monitoring, workers
from taskforge.api.boundary import LocalAdmission, LocalApiBoundary
from taskforge.api.errors import register_error_handlers
from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.engine import SCHEMA_REVISION, create_database_engine, current_schema_revision
from taskforge.jobs.registry import TASKS

logger = logging.getLogger(__name__)


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]


async def live() -> Liveness:
    """Report that the API process is serving requests. No dependencies are checked."""
    return Liveness()


# A plain function: FastAPI runs it in a thread pool, so database waits do not block the loop.
def ready(request: Request, response: Response) -> Readiness:
    """Ready means PostgreSQL answers and its schema is at the revision this code expects."""
    engine: Engine | None = request.app.state.engine
    if engine is None:
        reason = "database not configured"
    else:
        try:
            revision = current_schema_revision(engine)
        except SQLAlchemyError as error:
            reason = type(error).__name__  # The message may name hosts or users.
        else:
            if revision == SCHEMA_REVISION:
                return Readiness(status="ready")
            reason = "schema revision mismatch"
    logger.warning("readiness check failed", extra={"reason": reason})
    response.status_code = 503
    return Readiness(status="unavailable")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        if app.state.engine is not None:
            app.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)
    if unknown := settings.enabled_tasks - TASKS.keys():
        raise ValueError(f"TASKFORGE_ENABLED_TASKS names unknown tasks: {sorted(unknown)}")

    expose_docs = settings.environment != "production"
    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    # Creating an engine opens no connection, so startup does not depend on PostgreSQL.
    engine = create_database_engine(settings) if settings.database_url else None
    app.state.engine = engine
    # Objects stay readable after commit so responses are built from committed rows.
    app.state.sessions = sessionmaker(engine, expire_on_commit=False) if engine else None
    app.state.enabled_tasks = settings.enabled_tasks
    app.state.api_auth_required = settings.api_auth_required
    app.state.operator_digest = (
        hashlib.sha256(settings.operator_token.get_secret_value().encode("ascii")).digest()
        if settings.operator_token is not None
        else None
    )
    app.state.api_body_timeout_seconds = settings.api_body_timeout_seconds
    app.state.api_max_active_jobs = settings.api_max_active_jobs
    app.state.api_requests_per_minute = settings.api_requests_per_minute
    app.state.worker_offline_after = settings.worker_offline_threshold_seconds
    register_error_handlers(app)
    app.add_api_route("/health/live", live, methods=["GET"], tags=["health"])
    app.add_api_route(
        "/health/ready",
        ready,
        methods=["GET"],
        tags=["health"],
        responses={503: {"model": Readiness}},
    )
    # Production remains closed until security and release gates are complete.
    if settings.environment in ("local", "test"):
        app.add_middleware(
            LocalApiBoundary,
            admission=LocalAdmission(
                settings.api_local_requests_per_minute, settings.api_local_max_in_flight
            ),
        )
        app.include_router(jobs.router)
        if app.state.operator_digest is not None:
            app.include_router(monitoring.router)
        if not settings.api_auth_required:
            logger.warning("trusted local mode: API authentication disabled")
            app.include_router(workers.router)
    logger.info("application created", extra={"environment": settings.environment})
    return app
