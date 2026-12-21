# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.11.32 AS uv
FROM python:3.12-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-progress

FROM python:3.12-slim
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 taskforge && useradd --uid 10001 --gid 10001 --no-create-home taskforge
COPY --from=build /app/.venv /app/.venv
COPY taskforge ./taskforge
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/smoke.py ./deploy/smoke.py
USER 10001:10001
CMD ["python", "-m", "uvicorn", "--factory", "taskforge.main:create_app", "--host", "127.0.0.1", "--port", "8000", "--no-proxy-headers"]
