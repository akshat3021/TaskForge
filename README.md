# TaskForge

[![CI](https://github.com/akshat3021/TaskForge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/akshat3021/TaskForge/actions/workflows/ci.yml)

A PostgreSQL-backed distributed job processing engine for reliable asynchronous execution, built with Python, FastAPI, PostgreSQL and React.

## Features

- Transactional job claiming with `FOR UPDATE SKIP LOCKED`, priority scheduling and idempotent submission.
- Independent workers with renewable leases, execution deadlines, crash recovery and bounded retries.
- Project-scoped API keys, quotas, rate limits and durable attempt history.
- Read-only monitoring dashboard, fault-injection tests and reproducible benchmarks.

## Architecture

```mermaid
flowchart LR
    Client[Authenticated client] --> API[FastAPI]
    API --> DB[(PostgreSQL 17)]
    W1[Worker 1] <--> DB
    W2[Worker 2] <--> DB
    UI[React console] --> API
```

PostgreSQL is the durable queue and source of truth. Workers claim jobs independently; ownership tokens fence stale attempts. See the [architecture](ARCHITECTURE.md) for contracts and trade-offs.

## Dashboard

Actual local demonstration screenshots, not production metrics.

![System overview](docs/screenshots/overview.png)

![Job filtering](docs/screenshots/jobs.png)

![Worker fleet](docs/screenshots/workers.png)

## Quick start

Requires Git, Python 3.12 via uv (0.11.32+), and PostgreSQL 17. For the dashboard, install Node.js 22.20+ and npm.

```sh
uv sync --locked
cp .env.example .env
```

On Windows CMD use `copy .env.example .env`. Create the local database and role using the [setup guide](docs/OPERATIONS.md#postgresql-17), set `TASKFORGE_DATABASE_URL` in `.env`, and keep `TASKFORGE_ENVIRONMENT=local`.

```sh
uv run --locked alembic upgrade head
uv run --locked python -m taskforge.db.dev_project
uv run --locked uvicorn --factory taskforge.main:create_app --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
uv run --locked python -m taskforge.worker --name worker-1
```

Open the local API docs at <http://127.0.0.1:8000/docs>. Follow the [job submission guide](docs/OPERATIONS.md#submit-a-job) to issue a project key and submit a task. For the dashboard, configure a local operator token as described in the [monitoring guide](docs/OPERATIONS.md#local-operator-monitoring), restart the API, then run `npm ci` and `npm run dev` in `dashboard/`.

For a headless Docker demonstration, see [container deployment](docs/DEPLOYMENT.md).

## Limitations

- Execution may repeat after failures; exactly-once side effects are not guaranteed.
- Recovery requires an available worker; only registered task types are supported.
- Local and isolated container use only. Production job and monitoring routes are disabled; the container demonstration publishes no ports and does not serve the dashboard.
- See [known issues](docs/KNOWN_ISSUES.md) for outstanding platform verification.

## Documentation

[Operations](docs/OPERATIONS.md) · [Architecture](ARCHITECTURE.md) · [Benchmarks](docs/BENCHMARKS.md) · [Fault simulation](docs/FAULT_SIMULATION.md) · [Security](docs/SECURITY_REVIEW.md) · [Test report](docs/TEST_REPORT.md) · [Release](docs/RELEASE.md)

Built with AI coding assistants; design decisions and testing by me.

## License

[MIT](LICENSE).
