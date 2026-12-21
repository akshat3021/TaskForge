# TaskForge

A PostgreSQL-backed distributed background job engine with independent workers, transactional scheduling, crash recovery and a read-only React operations console.

**Release candidate — local and isolated container operation.** Cloud hosting is optional and not part of this release candidate. Production job and monitoring routes remain disabled.

## Architecture

```mermaid
flowchart LR
    Client[Authenticated client] --> API[FastAPI]
    API --> DB[(PostgreSQL 17)]
    W1[Worker 1] <--> DB
    W2[Worker 2] <--> DB
    UI[Local React console] --> API
```

Workers claim jobs directly from PostgreSQL using transactional row locks and `SKIP LOCKED`. Renewable leases, ownership tokens and execution deadlines fence stale attempts. Recovery closes expired attempts and schedules bounded retries or dead-letter transitions. Execution is at-least-once, not exactly-once; handlers must tolerate duplicate side effects.

## Engineering highlights

- Project-scoped API keys, idempotent submission, transactional quotas and shared project request budgets.
- Priority and scheduled execution, independent workers, heartbeat monitoring and bounded exponential retry.
- Crash recovery, hung-handler watchdog and durable attempt/event history.
- Read-only operator console with job, attempt and worker views.
- Real PostgreSQL fault-injection tests, reproducible benchmarks and Linux/Windows CI.

## Operations console

Real local demonstration screenshots (historical records, not live production metrics).

![System overview](docs/screenshots/overview.png)

![Dead-letter job filtering](docs/screenshots/jobs.png)

![Attempt history](docs/screenshots/attempts.png)

![Worker fleet](docs/screenshots/workers.png)

## Run the project

Use the native setup below for the interactive dashboard. For a headless, isolated container demonstration, follow [deployment rehearsal](docs/DEPLOYMENT.md). The container stack publishes no ports and does not serve the dashboard. See [release checklist](docs/RELEASE.md) for outstanding verification and public-release decisions.

## Setup

Requires Git and [uv](https://docs.astral.sh/uv/) 0.11.32 or newer. uv uses a Python 3.12 interpreter and can download one if needed. Running the API and unit tests needs no database; migrations, readiness and integration tests need PostgreSQL 17. Docker is optional.

```sh
uv sync --locked
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
uv run --locked uvicorn --factory taskforge.main:create_app --host 127.0.0.1 --port 8000
```

`http://127.0.0.1:8000/health/live` returns `{"status":"ok"}`. This means only that the API process is serving requests; it says nothing about PostgreSQL or workers. API docs are at `/docs` when `TASKFORGE_ENVIRONMENT` is `local` or `test`. The default is `production`, which hides them.

Job routes require a project bearer key by default. They remain restricted to loopback clients in `local` and `test`; production routes are still disabled pending further security and release gates. Keep the server bound to `127.0.0.1`, with no reverse proxy. Global monitoring is available only in explicit trusted-local mode.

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

With the database migrated and the API running, use the existing development project (create it with `taskforge.db.dev_project` if absent). Or create a separate project with the trusted operator CLI:

```powershell
uv run --locked python -m taskforge.admin create-project --name "integration-demo"
```

The command prints a project UUID. Issue a key for the chosen project, using its UUID (below is the fixed development project). Capture the secret directly rather than displaying it:

```powershell
$key = uv run --locked python -m taskforge.admin issue-key --project-id 00000000-0000-4000-8000-000000000001
$headers = @{ Authorization = "Bearer $key" }
```

Keys expire after 90 days by default (`--days` accepts 1–365); the raw key is returned only on issuance. Do not paste it into chat, logs, screenshots, Git, or command-line arguments. The database stores only its SHA-256 digest. The prefix contains a non-secret key ID. Rotate by issuing a replacement and then revoking the old ID.

Revocation affects subsequent authentication checks, not requests already admitted or already submitted jobs. The CLI is for trusted database operators only; there is no remote key management endpoint.

### Project limits (Phase 3A.2)

Upgrade the development database with `alembic upgrade head` before starting API
or workers after this update. Existing records remain; revision 0002 adds the
request window and an active-job index. Stop all API/worker instances while upgrading.

- `TASKFORGE_API_MAX_ACTIVE_JOBS=1000` counts queued (including scheduled), running
  and retry-wait jobs per project. New submissions above capacity return
  429 `active_job_limit`. Terminal jobs free capacity. Identical replays are still
  allowed at the quota, while different requests with the same key return 409.
- `TASKFORGE_API_REQUESTS_PER_MINUTE=120` limits authenticated job requests per
  project across all keys and API instances. A 60-second window starts with its
  first admission; an exhausted budget returns 429 `request_rate_limit` with
  integer `Retry-After` seconds. Admitted requests count even if a downstream
  operation fails. A rejected request does not extend the window.
- Keep limits identical on every API instance. Trusted local bypass only uses
  the active-job quota; no rate protection is promised for unauthenticated calls.
  Fixed windows permit boundary bursts. Neither limit bounds total historical
  storage, global load or unauthenticated traffic. Keep the API on loopback.

```powershell
# Windows PowerShell
$body = '{"task_type":"text.sha256","payload":{"text":"Hello TaskForge"},"priority":5}'
$job = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/jobs -ContentType "application/json" -Headers @{ "Idempotency-Key" = "demo-1"; Authorization = "Bearer $key" } -Body $body
Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id) -Headers $headers
Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id)/events -Headers $headers
```

```sh
# Linux (avoid passing the token in curl's process arguments)
KEY=$(uv run --locked python -m taskforge.admin issue-key --project-id 00000000-0000-4000-8000-000000000001)
printf 'Authorization: Bearer %s\n' "$KEY" | curl -i -H @- -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-1' \
  -d '{"task_type":"text.sha256","payload":{"text":"Hello TaskForge"}}' \
  http://127.0.0.1:8000/api/v1/jobs
```

After completing the examples, revoke the key if it is no longer needed:

```powershell
uv run --locked python -m taskforge.admin revoke-key --key-id ($key.Substring(3,32))
Remove-Variable key,headers
```

A trusted database operator can list key IDs, project IDs, expiration and revocation timestamps from `api_keys` without selecting the digest or raw secrets.

Windows PowerShell 5.1 does not send non-ASCII text as UTF-8 by default; use `/docs` for such payloads (Authorize with the bearer key). Full contract: [ARCHITECTURE.md](ARCHITECTURE.md#job-api-contract).

## Run workers

Workers need PostgreSQL and the same `.env` as the API (`TASKFORGE_DATABASE_URL`, `TASKFORGE_ENABLED_TASKS`, environment `local`), not the API itself. They run only in `local` and `test`. Open one terminal per worker:

```
uv run --locked python -m taskforge.worker --name worker-1
uv run --locked python -m taskforge.worker --name worker-2
```

| Option | Meaning |
|---|---|
| (none) | Run until stopped |
| `--once` | One claim-and-execute cycle, then exit |
| `--exit-when-idle` | Exit when no job is eligible right now |

Stop with Ctrl+C (Windows) or Ctrl+C / `kill -TERM` (Linux). The first signal lets the current job finish, and a second asks it to stop. A worker that exits with status 1 failed abnormally (for example a stalled lease-control thread) and leaves its row `ACTIVE`. Linux behaviour was tested. On Windows, a 15 s attempt completed and the worker returned to the prompt; a previous 30 s attempt lost confirmed ownership. Exact signal/exit-code and forced cancellation verification remain open. See [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

### Verify Ctrl+C on Windows (partial evidence)

With the API running (`TASKFORGE_ENABLED_TASKS` including `demo.sleep`) and PowerShell windows A (worker) and B (commands), prepare `$headers` containing the development bearer key in B as above:

1. A: `.venv\Scripts\python.exe -m taskforge.worker --name ctrlc-test`
2. B: `$job = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/jobs -ContentType "application/json" -Headers $headers -Body '{"task_type":"demo.sleep","payload":{"seconds":20}}'`
3. When A logs `attempt started`, press **Ctrl+C once** in A. Expect: the process keeps running, logs `attempt finished` after about 20 s, then exits and returns to the prompt. In A, `echo $LASTEXITCODE` should print 0. In B, `Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id) -Headers $headers` shows `SUCCEEDED`.
4. Check the worker row: `psql -U taskforge -d taskforge -c "select name, shutdown_state from workers order by registered_at desc limit 1"` shows `STOPPED`.
5. Repeat with `"seconds":30` and press Ctrl+C **twice** a few seconds apart. Expect the job to become `RETRY_WAIT` with `last_error` "Cancelled by worker shutdown", and the worker to exit.

Report any deviation (for example `uv run` exiting before the worker has finished, or a nonzero exit code).

### Monitor workers

`GET /api/v1/workers` is available only when `TASKFORGE_API_AUTH_REQUIRED=false` is explicitly configured and the API is restarted in trusted local mode. This mode bypasses authentication for the fixed development project and rejects supplied credentials; it must never be proxied or used for untrusted clients. The endpoint is absent in authenticated project mode because worker assignments are global. In trusted local mode it lists workers with their lifecycle (`shutdown_state`) and a derived `health`: `ONLINE`, `OFFLINE` (heartbeat at least 15 s old) or `STOPPED` (cleanly stopped). Filter with `?health=OFFLINE` or `?shutdown_state=DRAINING`.

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/workers?health=OFFLINE"
```

OFFLINE only means the heartbeat is old. The worker may still hold an unexpired lease, and recovery only occurs after the lease expires. A killed worker stays `ACTIVE` (never `STOPPED`).

A job whose task type is not in a worker's `TASKFORGE_ENABLED_TASKS` stays queued. An abandoned attempt stays `RUNNING` until its lease expires and a regular worker executes a recovery pass. It is then retried with backoff or dead-lettered if the attempt budget is exhausted. Recovery runs at startup and between attempts every 5 s by default (up to 10 candidates per pass). It never revives a worker or guarantees exactly-once side effects. All-busy or stopped workers delay recovery; `--once` does not perform maintenance. At the server-defined execution deadline a separate watchdog requests cancellation. If the handler ignores it for `TASKFORGE_WORKER_WATCHDOG_GRACE_SECONDS` (default 2 s, range greater than 0 through 10 s), the worker exits immediately with code 124; its row is not marked STOPPED. Recovery is handled by a regular worker, not the watchdog. A cooperative late return is discarded. Local operators restart crashed workers manually; an automatic restart policy belongs to deployment. The watchdog cannot run while the whole process is frozen and does not supervise claim/finalization network calls. It neither guarantees exactly-once execution nor makes arbitrary handlers safe.

## Documentation

- [HANDOFF.md](HANDOFF.md): continuity and checkpoint instructions
- [PROJECT_STATE.md](PROJECT_STATE.md): verification state

- [ARCHITECTURE.md](ARCHITECTURE.md): design, contracts, guarantees
- [docs/adr/](docs/adr/): decision records
- [ROADMAP.md](ROADMAP.md), [CHANGELOG.md](CHANGELOG.md)
- [docs/TEST_REPORT.md](docs/TEST_REPORT.md), [docs/BENCHMARKS.md](docs/BENCHMARKS.md)
- [AGENTS.md](AGENTS.md): engineering rules for coding agents


## Local operator monitoring (Phase 3B backend)

Generate a new local operator token (do not reuse a project key):

```cmd
uv run --locked python -c "import secrets; print('tfo_' + secrets.token_hex(32))"
```

Add the generated value as `TASKFORGE_OPERATOR_TOKEN` in your ignored .env file,
then restart the API bound to 127.0.0.1. No monitoring routes are registered without
a configured token, or in production. Supply it in the Authorization Bearer header.
Do not put it into frontend source, URLs, logs or screenshots. Rotate by replacing
the environment value and restarting every API process. One trusted local operator
credential only; no remote key management, expiry or per-operator audit trail.

| GET endpoint | Purpose |
|---|---|
| /api/v1/monitoring/overview | Job counts, due/future waiting work, expired RUNNING leases, worker health, trailing 24-hour outcomes and mean durations |
| /api/v1/monitoring/workers | Existing bounded worker health listing, available to operator in authenticated mode |
| /api/v1/monitoring/jobs | Metadata-only job page, optional status and project_id filters |
| /api/v1/monitoring/jobs/{job_id}/attempts | Metadata-only attempt page |

The mean submission-to-first-claim duration includes intentional scheduling delay;
it is not runnable-queue latency. Empty averages are null, and no rate or duration
is a throughput benchmark. Counts use a short read-only snapshot per request.
Pages are bounded, but aggregate queries may scan historical rows; use moderate
polling (10 seconds or slower) and benchmark before exposing at scale. The local dashboard uses these endpoints.

## Local operations dashboard (Phase 3B)

Requires Node.js 22.20 or newer and npm. From the repository root, after configuring
`TASKFORGE_OPERATOR_TOKEN` as above and starting PostgreSQL and the API locally:

```cmd
cd dashboard
npm ci
npm test
npm run typecheck
npm run build
npm run dev
```

Open http://127.0.0.1:5173 and enter the operator token in the password field.
Never paste the token into a chat, source file, URL, console or screenshot.
The token is held only in React memory and cleared on sign-out or reload.
Project API keys cannot authenticate the dashboard. The frontend uses GET-only
monitoring calls via a local Vite proxy; no CORS configuration or new backend routes
are needed. Do not expose either listener to a network or use a public reverse proxy.
For a built local preview, stop the dev server and use `npm run preview` on port 4173.

The overview shows current job/worker distribution, expired assignments,
24-hour terminal-job success rate, and attempt/claim means. Jobs filters
by status and project UUID and shows paginated metadata and attempt history.
Workers filters by derived health and distinguishes recorded assignment
from lease validity. Polling waits ten seconds after each response;
manual refresh is available. Navigation aborts the previous request.
An outage marks the last successful polling snapshot stale rather than treating
it as zero counts. A rejected token signs the operator out. Snapshot pages can
change between requests; this is not a historical time-series or benchmark.
No submissions, cancellations, retries, credentials, payloads or results
are accessible through this UI.

### Dashboard acceptance check

- Run `npm ci`, `npm audit`, `npm test`, `npm run typecheck` and `npm run build`.
- Test a wrong token, then the correct operator token. Verify overview against
  the live API. Empty observation windows must display a dash, not a fabricated rate.
- Open Jobs, try status and project filters (including an invalid UUID),
  inspect an existing job's attempts, and exercise paging if enough rows exist.
- Open Workers; verify health filters and assignment/lease fields. Run one local
  worker if needed to see a changing heartbeat. Check that data updates.
- Stop the API temporarily and allow a polling request to complete; stale data
  should be labelled. Restart the API and verify that a subsequent refresh works.
- Sign out and reload; the token field must be empty. Inspect the layout at
  a narrow viewport. Compose/remote CI and public deployment are separate gates.


## Local API hardening (Phase 4A)

The local/test API applies a shared process-local budget before authentication:
600 admitted requests per 60-second window, at most 32 concurrent requests,
4 KiB maximum query string and a 10-second total job-body read deadline.
The existing 128 KiB body limit and transactional project quotas still apply.
These defaults can be changed using `TASKFORGE_API_LOCAL_REQUESTS_PER_MINUTE`,
`TASKFORGE_API_LOCAL_MAX_IN_FLIGHT` and `TASKFORGE_API_BODY_TIMEOUT_SECONDS`.
429 and 503 admission responses include Retry-After; oversized query strings
return 414 and slow body reads return 408. Cross-origin browser requests are
denied; the existing local dashboard proxy remains supported. Project and
operator responses are marked no-store. See [security review](docs/SECURITY_REVIEW.md)
for limits and the verification gate. Do not expose this configuration publicly.


## Failure simulation (Phase 4B)

See [docs/FAULT_SIMULATION.md](docs/FAULT_SIMULATION.md) for the fault matrix,
disposable database constraints, expected invariants and execution commands.
The five new tests terminate only test-created PostgreSQL client connections,
not the shared database server. No real-server outage or benchmark is claimed.


## Performance benchmarking (Phase 4C)

See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) for the distinct disposable
benchmark database, authenticated ASGI submission workload, real worker
process scaling, integrity checks and JSON reporting. On Windows 10 with
two logical CPUs and PostgreSQL 17.12, all 15 trials verified 60 jobs each.
Median submission throughput was 32.52 jobs/s (1 client) and 37.06 jobs/s
(4 clients); median drain throughput was 33.37, 32.96 and 21.84 jobs/s
(1, 2 and 4 workers). These are separate lightweight local workloads, not
production capacity or network-latency estimates. See the measured report
for raw data, observed variability and deferred workload studies.

## License

[MIT](LICENSE).
