# TaskForge

A background job processing engine on PostgreSQL, built to study concurrency control, crash recovery and reliable delivery.

**Status: Phase 1B (job submission), awaiting review. Jobs can be submitted and inspected, but TaskForge cannot execute them yet.** See [PROJECT_STATE.md](PROJECT_STATE.md).

| Implemented | Planned (not built) |
|---|---|
| Health endpoints, PostgreSQL schema and migration | Workers and task execution |
| Job submission with idempotency, job/attempt/event queries | Leases, retries, dead-lettering |
| Validated configuration, JSON logging | API keys, quotas, rate limits |
| Unit and PostgreSQL integration tests, CI definition | Monitoring dashboard and benchmarks |

## Setup

Requires Git and [uv](https://docs.astral.sh/uv/) 0.11.32 or newer. uv uses a Python 3.12 interpreter and can download one if needed. Running the API and unit tests needs no database; migrations, readiness and integration tests need PostgreSQL 17. Docker is optional.

```sh
uv sync --locked
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
uv run --locked uvicorn --factory taskforge.main:create_app --host 127.0.0.1 --port 8000
```

`http://127.0.0.1:8000/health/live` returns `{"status":"ok"}`. This means only that the API process is serving requests; it says nothing about PostgreSQL or workers. API docs are at `/docs` when `TASKFORGE_ENVIRONMENT` is `local` or `test`. The default is `production`, which hides them.

There is no authentication yet, so job routes exist only in `local` and `test` environments. Keep the server bound to `127.0.0.1`.

## Checks

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q     # unit tests; no database needed
```

To apply formatting: `uv run --locked ruff format .`

### Release-age policy

Dependency resolution ignores releases younger than 14 days. This is a precaution, not a security guarantee. Exception for an urgent security fix:

1. Confirm the advisory and that the fixed release comes from the official project.
2. Under `[tool.uv]` add `exclude-newer-package = { NAME = "YYYY-MM-DDT00:00:00Z" }`, a date just after that release.
3. Run `uv lock --upgrade-package NAME`, then all checks.
4. Record the advisory, version and reviewer in `CHANGELOG.md`.
5. Remove the override once the release is older than 14 days.

## PostgreSQL 17

Choose native (lightest on 4 GB), a development-only managed instance (TLS: add `?sslmode=require` or stricter), or Docker (set `POSTGRES_PASSWORD` in `.env`, then `docker compose up -d`). Keep a local server listening on localhost.

As an administrator, in `psql` (Windows: "SQL Shell"; Linux: `sudo -u postgres psql`; Compose: `docker compose exec postgres psql -U taskforge`, skipping the first line):

```sql
CREATE ROLE taskforge LOGIN PASSWORD 'choose-one';
CREATE DATABASE taskforge OWNER taskforge;
CREATE DATABASE taskforge_test OWNER taskforge;
-- Permits the integration tests to destroy this database. Never run it on real data.
COMMENT ON DATABASE taskforge_test IS 'taskforge:disposable-test';
```

Set `TASKFORGE_DATABASE_URL` in `.env` (see `.env.example`), then:

```sh
uv run --locked alembic upgrade head
uv run --locked python -m taskforge.db.dev_project   # optional; needs TASKFORGE_ENVIRONMENT=local
uv run --locked uvicorn --factory taskforge.main:create_app --host 127.0.0.1 --port 8000
```

`/health/ready` then returns `{"status":"ready"}`.

Integration tests destroy the test database's TaskForge tables. They fail if the URL is missing, equals the application database, is unmarked or is not PostgreSQL 17.

```powershell
# Windows PowerShell
$env:TASKFORGE_TEST_DATABASE_URL = "postgresql+psycopg://taskforge:PASSWORD@127.0.0.1:5432/taskforge_test"
uv run --locked pytest -q tests/integration
```

```sh
# Linux
TASKFORGE_TEST_DATABASE_URL='postgresql+psycopg://taskforge:PASSWORD@127.0.0.1:5432/taskforge_test' \
  uv run --locked pytest -q tests/integration
```

## Submit a job

Add the task types you want to `.env` (an existing `.env` from an earlier phase lacks this line, and every submission is then refused):

```
TASKFORGE_ENVIRONMENT=local
TASKFORGE_ENABLED_TASKS=text.sha256,text.word_count,math.sum,demo.sleep,demo.fail_until_attempt,demo.permanent_failure
```

With the database migrated, the development project created and the API running:

```powershell
# Windows PowerShell
$body = '{"task_type":"text.sha256","payload":{"text":"Hello TaskForge"},"priority":5}'
$job = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/jobs -ContentType "application/json" -Headers @{ "Idempotency-Key" = "demo-1" } -Body $body
Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id)
Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id)/events
```

```sh
# Linux
curl -i -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-1' \
  -d '{"task_type":"text.sha256","payload":{"text":"Hello TaskForge"}}' \
  http://127.0.0.1:8000/api/v1/jobs
```

Windows PowerShell 5.1 does not send non-ASCII text as UTF-8 by default; use `/docs` for such payloads. Full contract: [ARCHITECTURE.md](ARCHITECTURE.md#job-api-contract).

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): design, contracts, guarantees
- [docs/adr/](docs/adr/): decision records
- [ROADMAP.md](ROADMAP.md), [CHANGELOG.md](CHANGELOG.md)
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md), [docs/BENCHMARKS.md](docs/BENCHMARKS.md)
- [AGENTS.md](AGENTS.md): engineering rules for coding agents
