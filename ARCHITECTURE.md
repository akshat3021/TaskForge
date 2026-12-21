# TaskForge architecture

This describes the **design**. Implemented so far: health endpoints, configuration, logging, the schema and migration, job submission and queries, worker execution, heartbeat supervision, and expired-lease recovery (2C.1, verified on owner Windows) and handler watchdog (2C.2, verified on owner Windows). Project authentication, project quotas and rate limiting (3A.1/3A.2), local authenticated operator monitoring and the React dashboard (3B) are implemented and verified on owner Windows. Public exposure, unauthenticated abuse controls, production operator lifecycle and retention remain pending.

Acceptance and implementation are separate. The decisions in [docs/adr/](docs/adr/) are **Accepted**. Values and items marked *proposed* still await approval.

## System

```mermaid
flowchart LR
  C[Client] -->|submit, query| A[FastAPI API]
  D[React dashboard] -->|read| A
  A --> P[(PostgreSQL<br/>authoritative job state)]
  W1[Worker process] -->|claim, heartbeat, finalize| P
  W2[Worker process] --> P
```

The API never executes jobs. Workers talk to PostgreSQL directly and keep working while the API is down. Database access is synchronous.

Current layout: `taskforge/main.py`, `taskforge/core/`, `tests/unit/`, `taskforge/api/`, `taskforge/db/`, `taskforge/jobs/` (domain rules), `taskforge/worker/`, `migrations/`, `dashboard/`, `tests/integration/`.

## API routes

| Route | Status |
|---|---|
| `GET /health/live` | Implemented: process is serving |
| `GET /health/ready` | Implemented: database answers and schema revision matches |
| `POST /api/v1/jobs` | Implemented |
| `GET /api/v1/jobs`, `GET /api/v1/jobs/{id}` | Implemented |
| `GET /api/v1/jobs/{id}/attempts`, `GET /api/v1/jobs/{id}/events` | Implemented (attempts stay empty until 2A) |
| `GET /api/v1/workers` | Implemented (2B): heartbeat-derived health, read-only; trusted local mode only |
| `GET /api/v1/metrics` | Planned (3B) |

## Job API contract

**Access.** Job routes exist only when the environment is `local` or `test`, require a loopback client address and a single local `Host`, and require `Authorization: Bearer <key>` by default. The authentication dependency derives the project from the key; no caller-provided project ID is trusted. Do not put a proxy in front. Explicit `TASKFORGE_API_AUTH_REQUIRED=false` is for trusted loopback development only and uses the fixed development project, rejecting any supplied authorization header. Global worker monitoring is absent in authenticated mode. Production routes remain disabled.

**Submit.** `POST /api/v1/jobs`, `Content-Type: application/json` (this also blocks cross-site browser posts).

| Field | Rule |
|---|---|
| `task_type` | Registered and enabled |
| `payload` | Object matching the task, at most 64 KiB as compact UTF-8 |
| `priority` | 0 to 9, default 5 |
| `max_attempts` | 1 to 10, default 3 |
| `scheduled_at` | Optional, with timezone, at most 365 days ahead |
| `Idempotency-Key` header | Optional, 1 to 200 visible ASCII characters |

The raw body is limited to 128 KiB. Unknown fields, coerced types, duplicate keys, NaN, infinity, NUL and unpaired surrogates are rejected. A past `scheduled_at` is accepted and means now, so backdating cannot jump the queue.

A new job returns **202** (`QUEUED`, zero attempts) with `Location`; a replay returns **200** with `idempotent_replay: true` and the job's current status. The job and its `SUBMITTED` event commit together before any response.

**Tasks.** Each must be listed in `TASKFORGE_ENABLED_TASKS` (none by default), by the API and by every worker. Runtime limits are 60 s each, capped at 120 s by the server.

| Task | Payload | Result (JSON object) |
|---|---|---|
| `text.sha256` | `text` up to 50,000 characters | `{"sha256": hex digest of the UTF-8 text}` |
| `text.word_count` | same | `{"words": n}`, splitting on any Unicode whitespace |
| `math.sum` | `values`: 1 to 1,000 numbers within ±1e12 | `{"sum": x}`: exact for integers, `fsum` for floats |
| `demo.sleep` | `seconds`: 0 to 30 | `{"slept_seconds": s}`; stops early when cancelled |
| `demo.fail_until_attempt` | `succeed_on_attempt`: 1 to 10 | Retryable error before that attempt, then `{"attempt": n}` |
| `demo.permanent_failure` | empty object | Permanent error |

**Queries.** All take `limit` (1 to 100, default 20) and `offset` (0 to 10,000) and return `{items, limit, offset, has_more}`. The job list filters by `status`, `task_type` and `priority`, newest first with ID as tiebreaker; attempts are ordered by number, events by ID. Unknown parameters are rejected. Offset pages can repeat or skip rows while jobs are being inserted. Only the single-job view returns the payload; lease tokens and fingerprints are never returned.

**Errors** are `{"error": {"code", "message", "fields"?}}`.

| Status | Codes |
|---|---|
| 400 | `invalid_json` |
| 401 | `invalid_api_key` (same response for missing, wrong, revoked and expired keys) |
| 403 | `local_access_only`, `auth_disabled` |
| 404 | `job_not_found` (also for another project's job), `not_found` |
| 409 | `idempotency_conflict` |
| 413 | `body_too_large`, `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `invalid_request`, `unknown_task_type`, `task_not_enabled`, `invalid_idempotency_key` |
| 500 | `internal_error` |
| 503 | `database_not_configured`, `database_unavailable`, `project_not_configured`, `submission_outcome_unknown` |

`submission_outcome_unknown` means the commit was not acknowledged. The server never retries it. Retry with the same key; without a key, check the list first.

## Worker (Phase 2A)

`python -m taskforge.worker --name worker-1 [--once | --exit-when-idle]` runs one process: one execution thread (claim, handler, finish), plus one short-lived control thread per attempt that renews the lease. Each has its own single-connection pool; threads share only events. The worker needs PostgreSQL, not the API. It runs only when the environment is `local` or `test`, needs `TASKFORGE_ENABLED_TASKS`, and refuses to start if the schema revision is not the one it expects.

- `--once`: one claim-and-execute cycle, then exit. `--exit-when-idle`: run until nothing is eligible *right now* (retry-waiting jobs not yet due are left). Neither: run until stopped.
- Every start generates a new worker ID and registers it (`ACTIVE`). A clean stop records `DRAINING`, then `STOPPED`; a crash leaves the row `ACTIVE`.
- Idle polling doubles from 0.5 s to 2 s and resets after work. Database errors back off from 1 s to 30 s and are interruptible.

**Claim** (one READ COMMITTED transaction): `SELECT` the best job with `status IN (QUEUED, RETRY_WAIT)`, `available_at <= now()`, `attempt_count < max_attempts` and a task type this worker runs, ordered by priority, `available_at`, `created_at`, `id`, with `FOR UPDATE SKIP LOCKED LIMIT 1`. In the same transaction it reads the database clock once and sets RUNNING, the incremented attempt count, worker, a fresh lease token, `attempt_deadline_at = t + runtime`, `lease_expires_at = t + min(30 s, runtime)`, inserts the open attempt and a `CLAIMED` event, and commits. Only then does the handler run. A failed COMMIT raises `ClaimOutcomeUnknown`: the handler does not run and the claim is not repeated; if it did commit, the job is abandoned until an expired-lease recovery pass. Jobs whose task type a worker does not run stay untouched, even if that worker's configuration changed after submission; many such jobs at the head of the queue slow claims.

**Renew** (control thread, every 5 s): lock the job row, then in a later statement require RUNNING, the worker, the lease token, an unexpired lease and deadline; set the lease to `LEAST(now + 30 s, attempt_deadline_at)`. Renewal does not write the heartbeat (a separate transaction does), so neither can fail the other. If ownership is rejected, the handler's cancel event is set and its result is discarded. Transient errors are logged and retried next tick.

**Control thread lifecycle.** The thread keeps renewing while the outcome is recorded, so retries of that transaction do not lose ownership. Once recording starts, a renewal rejected because the job was just finished is not reported as a loss. After recording, the worker stops the thread and waits up to `TASKFORGE_WORKER_CONTROL_JOIN_TIMEOUT_SECONDS` (15 s). If it is still alive, the worker logs the stall, raises `ControlThreadStalled`, starts no further job, and exits with status 1 without recording a clean stop (the worker row stays `ACTIVE`). An outcome already recorded stands, because recording is guarded by the database; an outcome whose recording was blocked is discarded and the job is abandoned like any other lost attempt. A Python thread cannot be killed, so ending the process is the only remedy; recovery is implemented in 2C.1; the handler watchdog is separate from this control-thread cleanup.

**Finish** (one transaction): lock the job row, then lock the open attempt (it must match the claim's job, worker and attempt number), and only then read the clock and require the ownership conditions. Either lock may wait, and ownership can end during either wait, so time is judged after both are held. Then update the job, close the attempt (database timestamps, non-negative duration), clear all four ownership fields, and insert the event. If ownership is lost nothing changes. Errors before COMMIT roll back and are retried up to three times; a failed COMMIT raises `FinalizationOutcomeUnknown` and is not retried. The handler is never re-run because recording failed.

| Handler result | Job | Attempt outcome | Event |
|---|---|---|---|
| Success (object, finite, at most 64 KiB) | SUCCEEDED | SUCCEEDED | `SUCCEEDED` |
| `RetryableTaskError`, attempts remain | RETRY_WAIT, `available_at = now + delay` | RETRYABLE_ERROR | `RETRY_SCHEDULED` |
| `RetryableTaskError`, none remain | DEAD_LETTER | RETRYABLE_ERROR | `DEAD_LETTERED` (`retries_exhausted`) |
| `PermanentTaskError` | DEAD_LETTER | PERMANENT_ERROR | `DEAD_LETTERED` (`permanent_error`) |
| Stored payload invalid; result invalid or too large | DEAD_LETTER | PERMANENT_ERROR | `DEAD_LETTERED` |
| Any other exception | as retryable, error text is the class name only | RETRYABLE_ERROR | as above |
| Stopped by a forced shutdown | as retryable, "Cancelled by worker shutdown" | RETRYABLE_ERROR | as above |
| Ownership lost | unchanged (abandoned) | unchanged | none |

Delay after failed attempt n: uniform in [50%, 100%] of `min(60 s, 2 s * 2^(n-1))` (`taskforge/jobs/retry.py`). A job that has been attempted never returns to QUEUED.

**Worker monitoring API** (`GET /api/v1/workers`, local and test environments only, loopback callers only). Query: `limit` (1 to 100, default 20), `offset`, `shutdown_state` (ACTIVE, DRAINING, STOPPED), `health` (ONLINE, OFFLINE, STOPPED). Newest registration first, then ID. Response: `items` (`id`, `name`, `shutdown_state`, `health`, `registered_at`, `last_heartbeat_at`, `heartbeat_age_seconds`, `current_job_id`, `current_job_lease_valid`), `limit`, `offset`, `has_more`, `evaluated_at`, `offline_after_seconds`. Errors: 403 `local_access_only`, 422 `invalid_request`, 503 `database_unavailable` or `database_not_configured`. Lease tokens, payloads and credentials are never returned. The listing is one coherent observation: it runs in its own read-only REPEATABLE READ transaction (this connection only; execution transactions are unaffected), and the evaluation time, the page of workers and their RUNNING jobs all come from that one snapshot, so no heartbeat can be newer than the evaluation time. It issues one query for the page and one for its RUNNING jobs. A worker can have several RUNNING rows (abandoned or unacknowledged claims stay until an expired-lease recovery pass); the one reported is an unexpired assignment if any, otherwise the one whose lease expired most recently, ties going to the greater job ID. The workers table has no retention yet, so it grows with every process start.

**Shutdown.** First SIGINT or SIGTERM (Ctrl+C or Ctrl+Break on Windows): stop claiming, let the current handler finish (bounded by its deadline), record it, mark `DRAINING` then `STOPPED`. The stop flag is checked immediately before a claim is started, on both the loop and `--once` paths, so a claim is never *begun* after shutdown has been observed. A signal cannot be made atomic with a database transaction: a claim already in flight when it arrives completes, and its attempt is run and recorded like any other. While an attempt runs, the control thread persists `DRAINING`; if that update fails it is retried at the heartbeat interval until it succeeds (idempotent, and it never touches a STOPPED worker), without disabling heartbeats or renewals; a blocking database call on the shared control thread can still delay both. Second signal: ask the handler to stop; the attempt is recorded as a retryable "Cancelled by worker shutdown", which uses up one attempt. A handler that ignores cancellation is terminated by the watchdog at its deadline plus grace; a second signal does not independently shorten that deadline.

**Heartbeats and health (Phase 2B).** A worker stamps `workers.last_heartbeat_at` with database time for as long as it is registered. An idle worker does it in its polling loop; while an attempt runs, the attempt's control thread does it (immediately at the start, then every 5 s), independently of renewal, so it continues after ownership is rejected and while the outcome is recorded and while draining. At most one control thread exists at a time and a worker holds two connections, so heartbeating adds no threads or connections. After a database outage, retry backoff (including the first wait) is capped at the heartbeat interval, so heartbeats resume promptly. A STOPPED worker is never touched by a heartbeat (`WHERE shutdown_state <> 'STOPPED'`), so a late one cannot revive it.

Health is *derived*, never stored: STOPPED if `shutdown_state` is STOPPED (whatever the heartbeat age); otherwise OFFLINE when the heartbeat age is **at least** `worker_offline_threshold_seconds` (15 s), else ONLINE. ACTIVE and DRAINING workers can be ONLINE or OFFLINE; the lifecycle stays visible beside the health. All workers in one response are judged at a single database timestamp (`evaluated_at`). A heartbeat shows recent responsiveness of the worker's loop or control thread, not that a handler is healthy now. Crashed workers stay `ACTIVE` and are never recorded as STOPPED.

**Health is not ownership.** An OFFLINE worker may still hold an unexpired lease, and an ONLINE one may have lost its lease. Observation changes nothing: no job is requeued, no attempt closed, no ownership cleared, no job reassigned. Expired-lease recovery (2C.1) is a separate operation. `GET /api/v1/workers` reports `current_job_id` (the recorded RUNNING assignment) separately from `current_job_lease_valid` (whether that lease and deadline are unexpired at `evaluated_at`).

**Ownership bounds.** The worker keeps a local, conservative bound on how long ownership is certain, from monotonic times taken *before* each database call, so it is never optimistic: after the claim it is the claim's start plus the lease (capped by the task runtime); after a successful renewal it is that renewal's start plus the lease (capped by the deadline). A claim acknowledged after its bound has passed is not run (`claim acknowledged after its ownership window`): the job is abandoned until an expired-lease recovery pass. A renewal acknowledged late does not extend trust past the bound. When the window runs short the next renewal comes sooner (at half the remaining window). If the bound passes while renewals fail or arrive late, the attempt is cancelled and its result is not trusted (`lease unconfirmed`). This is conservative: a result that PostgreSQL would still have accepted can be discarded. The independent handler watchdog does not require the control connection, but cannot interrupt a process frozen with the GIL held or supervise database calls outside handler execution.

**Control-loop outcomes.** Distinguished in logs and behaviour: a database error during renewal (logged with class and SQLSTATE; retried; not a verdict); a rejected renewal, with its reason (`job_finished`, `owner_changed`, `lease_expired`, `deadline_expired`, `unknown`; a rejection after recording began is quiet); the bound passing (above); an unacknowledged commit (never retried or re-run); a stalled control thread (the worker exits with status 1). Heartbeat failures are logged and never imply a lost lease. PostgreSQL stays the final authority for ownership.

**Timing rules** (validated at startup): offline threshold at least twice the heartbeat interval; polling no slower than heartbeats; control lock plus statement timeouts below the offline threshold and the join timeout. Defaults: heartbeat 5 s, offline 15 s, lease 30 s, renewal 5 s, control timeouts 2 s and 4 s. These bound normal failures, not every network stall.

**Current limits (2C.2).** Recovery runs between attempts on regular workers, not during handler execution. With all workers busy or stopped it is delayed. A database *deadline* revokes ownership; the independent local watchdog separately requests cancellation and may terminate an uncooperative handler's process. Delivery is at-least-once and duplicate execution is possible; one healthy run without duplicates proves nothing about exactly-once.

## Job lifecycle

```mermaid
stateDiagram-v2
  [*] --> QUEUED: submit
  QUEUED --> RUNNING: claim
  RETRY_WAIT --> RUNNING: claim
  RUNNING --> SUCCEEDED
  RUNNING --> RETRY_WAIT: retryable failure or lost lease
  RUNNING --> DEAD_LETTER: permanent failure or budget exhausted
  SUCCEEDED --> [*]
  DEAD_LETTER --> [*]
```

No other transition is valid. SUCCEEDED and DEAD_LETTER are terminal. Delayed execution is `available_at` in the future; there is no scheduler service or SCHEDULED state.

## Data model

```mermaid
erDiagram
  projects ||--o{ jobs : owns
  projects ||--o{ api_keys : has
  jobs ||--o{ job_attempts : records
  jobs ||--o{ job_events : records
  job_attempts |o--o{ job_events : "may reference"
  workers ||--o{ job_attempts : performs
  workers |o--o{ jobs : "currently leases"
```

All IDs are UUIDs unless stated; all times are `timestamptz` (UTC). Foreign keys follow the diagram and do not cascade deletes.

| Table | Columns |
|---|---|
| `projects` | `id` PK, `name`, `created_at` |
| `jobs` | `id` PK, `project_id` FK, `task_type`, `payload` jsonb, `status`, `priority`, `available_at`, `attempt_count`, `max_attempts`, `worker_id` FK null, `lease_token` null, `lease_expires_at` null, `attempt_deadline_at` null, `idempotency_key` null, `request_fingerprint`, `result` jsonb null, `last_error` null, `created_at`, `updated_at`, `completed_at` null |
| `job_attempts` | `id` PK, `job_id` FK, `worker_id` FK, `attempt_number`, `started_at`, `deadline_at`, `finished_at` null, `outcome` null, `error` null, `duration_ms` null |
| `workers` | `id` PK (new per process start), `name`, `registered_at`, `last_heartbeat_at`, `shutdown_state` (ACTIVE, DRAINING, STOPPED) |
| `job_events` | `id` bigint PK, `job_id` FK, `attempt_id` FK null, `event_type`, `created_at`, `metadata` jsonb (bounded, sanitized) |
| `api_keys` | `key_id` PK, `project_id` FK, `secret_digest`, `created_at`, `expires_at` null, `revoked_at` null |

The models in `taskforge/db/models.py` are the authoritative schema; `migrations/` is its history.

Constraints:

- `UNIQUE (project_id, idempotency_key)`; rows with a null key do not conflict.
- `UNIQUE (job_id, attempt_number)`, and `UNIQUE (job_id) WHERE finished_at IS NULL` (one open attempt).
- `status` limited to the five states; `priority BETWEEN 0 AND 9`.
- `max_attempts` 1 to 10 (the cap bounds retry arithmetic and abuse), `attempt_count BETWEEN 0 AND max_attempts`; claimable states require `attempt_count < max_attempts`; `attempt_count = 0` exactly when QUEUED.
- `worker_id`, `lease_token`, `lease_expires_at`, `attempt_deadline_at` are each non-null exactly when `status = 'RUNNING'`, and `lease_expires_at <= attempt_deadline_at`. Leaving RUNNING clears all four; `job_attempts` keeps the history.
- `completed_at` is non-null exactly in terminal states.
- An attempt's `finished_at`, `outcome` and `duration_ms` are set together. Outcomes: SUCCEEDED, RETRYABLE_ERROR, PERMANENT_ERROR, LEASE_EXPIRED, DEADLINE_EXCEEDED.
- An event's attempt must belong to the event's job (composite foreign key).
- `payload` is a JSON object; event metadata is an object of at most 4 KiB; bounded text lengths; 32-byte key digests.

Rows cannot express these, so **services must enforce them** in one transaction: valid state transitions; a RUNNING job has an open attempt with the same worker and deadline; a finished job has none; `attempt_number` follows `attempt_count`.

Indexes beyond those backing primary and unique keys:

| Index | Purpose |
|---|---|
| jobs `(priority DESC, available_at, created_at, id)` where claimable | Claim order |
| jobs `(lease_expires_at)` where RUNNING | Recovery |
| jobs `(project_id, created_at DESC, id DESC)` | Project listing |
| job_attempts `(job_id)` unique where open | One open attempt |
| job_events `(job_id, id)` | Event history |

Attempt history uses the `(job_id, attempt_number)` unique index. Tests show the claim and recovery queries *can* use their indexes; no performance claim is made.

## Database access and readiness

Synchronous SQLAlchemy with Psycopg 3, READ COMMITTED. One `with sessions.begin()` block is one transaction. No schema is created at startup; only Alembic changes it.

| Limit | Default |
|---|---|
| Pool size / overflow | 3 / 2 per process |
| Pool checkout / connect timeout | 3 s / 3 s |
| Statement / lock / idle-in-transaction timeout | 5 s / 2 s / 10 s |

Migrations disable the statement timeout. Timeouts are sent as startup `options`, which some poolers (such as PgBouncer in transaction mode) reject.

`/health/ready` returns 200 only if a query succeeds and `alembic_version` equals the revision the code expects, else 503 with no error detail. So an older API instance turns unready once a newer migration is applied. The timeouts bound normal failures, not every case: connect timeout applies per resolved address, and a network that stalls an established connection can exceed them.

Destructive migrations require the database to be explicitly marked disposable (`taskforge/db/safety.py`).

PostgreSQL error messages can quote row values even with parameters hidden. Write paths must log constraint names or SQLSTATE, never raw database errors.

Dead-letter jobs stay in `jobs`.

## Queue claim

The queue uses READ COMMITTED with explicit row locks. A claim is one short transaction:

```sql
SELECT id, task_type FROM jobs
WHERE status IN ('QUEUED', 'RETRY_WAIT')
  AND available_at <= now()
  AND attempt_count < max_attempts
ORDER BY priority DESC, available_at, created_at, id
FOR UPDATE SKIP LOCKED
LIMIT 1;

-- :max_runtime comes from the worker's handler registry for this task_type
WITH clock AS (SELECT clock_timestamp() AS t)
UPDATE jobs SET
  status = 'RUNNING', attempt_count = attempt_count + 1,
  worker_id = :worker, lease_token = :new_token,
  attempt_deadline_at = clock.t + :max_runtime,
  lease_expires_at = clock.t + LEAST(interval '30 seconds', :max_runtime),
  updated_at = clock.t
FROM clock
WHERE jobs.id = :id
RETURNING attempt_count, attempt_deadline_at;

-- same transaction: insert the attempt (deadline_at = returned value) and the event
COMMIT;  -- only then run the handler; no transaction stays open during a task
```

The clock is read once because each `clock_timestamp()` call returns a new value; separate calls could put a short task's lease past its deadline.

`now()` is the transaction start time. For eligibility it can only be slightly early, which delays a job and never runs it ahead of schedule, and unlike volatile `clock_timestamp()` it can bound an index scan.

Priority is best-effort: SKIP LOCKED passes over locked rows, and a steady stream of high-priority jobs can starve low-priority ones. There is no ageing.

If the connection drops during COMMIT and the worker cannot tell whether it claimed, it does not run the job; the lease expires and recovery handles it, costing one attempt.

## Worker execution and recovery

Settings and the renewal and finalization rules below are implemented (2A). Heartbeat supervision and worker health are Phase 2B (implemented); recovery is 2C.1 (implemented and verified on owner Windows); the watchdog is 2C.2 (implemented and verified on owner Windows).

| Setting (initial) | Value |
|---|---|
| Heartbeat interval | 5 s |
| Lease duration / renewal interval | 30 s / 5 s |
| Maximum runtime per attempt | 60 s default; no task type may register more than 120 s |
| Recovery interval | 5 s |
| Worker considered offline after | 15 s without heartbeat |
| Idle polling | adaptive, 0.5 to 2 s |
| Execution slots per process | 1 |
| Recovery batch | 10 jobs per pass |
| Control session `lock_timeout` / `statement_timeout` | 2 s / 4 s |
| Watchdog cancellation grace | 2 s |

These are initial, configurable engineering defaults, not benchmark results.


Each process has a unique instance UUID and one execution thread. **Implemented:** a per-attempt control thread with its own session (heartbeats, renewal, draining). **2C.1:** the main loop runs bounded recovery between jobs. **2C.2:** separate watchdog thread per running handler.

A **heartbeat** only says a process was recently alive. A **lease** authorizes one attempt on one job and is renewable. An **execution deadline** bounds that attempt and is never extended. A missing heartbeat alone never triggers recovery.

Runtime limits belong to the server's handler registry. API clients cannot set or raise them.

### Renewal and finalization

Both require RUNNING state, the expected worker ID and lease token, an unexpired lease **and** an unexpired deadline. Time must be judged *after* any lock wait:

1. `SELECT ... FROM jobs WHERE id = :id FOR UPDATE` (may block).
2. In a **separate statement**, `UPDATE ... WHERE id = :id AND status = 'RUNNING' AND worker_id = :w AND lease_token = :t AND lease_expires_at > clock_timestamp() AND attempt_deadline_at > clock_timestamp()`.
3. Zero rows means ownership is lost: roll back and discard the outcome.

Renewal sets `lease_expires_at = LEAST(clock_timestamp() + interval '30 seconds', attempt_deadline_at)`.

A single UPDATE is not enough: its time check can be evaluated before it blocks, and `now()` would be stale. The row lock is held until commit, so no recoverer can intervene after the check.

### Watchdog

- The monotonic deadline is calculated from the time sampled before the claim begins plus the server-defined task runtime. The timer thread starts after claim acknowledgement, before handler execution, using that absolute deadline. PostgreSQL time alone decides ownership. A late acknowledgement still prevents execution.
- It runs apart from the control thread, uses no database connection and does no blocking I/O. At the conservative local deadline it sets the handler cancellation event. After the grace interval (`TASKFORGE_WORKER_WATCHDOG_GRACE_SECONDS`, default 2 s, greater than zero and at most 10 s) it terminates the whole worker with `os._exit(124)` if the handler has not returned. Python cannot safely kill one thread.
- Disarm and the hard-exit decision share a lock; the timer is joined before finalization, including on exceptions. A handler returning at or after the local deadline has its outcome discarded even if the timer thread was delayed; the database recovery transaction alone closes the abandoned attempt. No timer can later terminate a successfully disarmed handler's successor. Database fencing remains unchanged.
- A hard exit skips cleanup and never records STOPPED. Recovery occurs in a surviving regular worker after database lease expiry. For local development restart manually; deployment will use the host/container process restart policy, with no new service. Automatic restart is not implemented here.
- The timer covers handler execution and validation, not claim or finalization calls. Control-thread cleanup keeps its own existing timeout. If the entire process cannot schedule Python threads (for example code holding the GIL, or machine suspension), the timer cannot run. Database lease expiry still makes the job recoverable, but cannot stop old side effects. Recovery may start during the grace period; handlers with side effects must be idempotent.

### Recovery

Recovery takes RUNNING jobs with `lease_expires_at <= now()` using `FOR UPDATE SKIP LOCKED`. Because a lease never exceeds its deadline, this also finds expired deadlines through the same index. In one transaction per job it closes the attempt, clears ownership and moves the job to RETRY_WAIT or DEAD_LETTER according to the remaining budget. The row lock plus PostgreSQL's recheck of an updated row stops two recoverers handling one attempt, and excludes a lease renewed in the meantime.

The attempt outcome is `DEADLINE_EXCEEDED` if `lease_expires_at = attempt_deadline_at`, otherwise `LEASE_EXPIRED`. This is diagnostic only: for limits of 30 s or less, or a crash near the deadline, a crash and a timeout look the same. Both consume an attempt and follow the same retry rule.

A pass examines at most the configured batch size (default 10). It runs at startup and then at least the configured interval (default 5 s) apart, between attempts in the regular execution loop. It uses the existing main connection, not the lease-control thread, so it cannot block busy-worker renewal. Each candidate locks the job then the open attempt and reads the database clock after both locks. An inconsistent attempt is logged by job ID and skipped within that pass; repeated corruption occupying a whole batch requires operator intervention. The existing RETRY_SCHEDULED/DEAD_LETTERED events carry a recovery reason. Recovery does not change the worker lifecycle. A failed transaction is rolled back and the loop retries after database backoff; an unknown commit is resolved by later reading the persisted state. The main loop may temporarily delay idle heartbeats during a slow batch. No recovery runs during --once; --exit-when-idle may exit before scheduled retries become due. Server timeouts bound normal lock and statement waits, not every network stall.

On graceful shutdown a worker stops claiming and tries to finish its current job; if it is killed, lease expiry covers it.

### Required integration tests (real PostgreSQL)

- A transaction waits on a row lock until the lease has expired; its renewal and finalization must change nothing (2B).
- Renewal near the deadline is capped; renewal and finalization after it are rejected (2B).
- A deliberately hung handler makes its worker exit, and the job is retried or dead-lettered (2C).
- Concurrent recoverers process each abandoned attempt once (2C).

## Retries

- `max_attempts` defaults to 3, including the first. The count rises when a claim commits, so a job that crashes its worker is still bounded.
- After failed attempt *n*: `capped = min(60, 2 * 2^(n-1))` seconds; delay is uniform in `[0.5 * capped, capped]`.
- Handlers raise explicit retryable or permanent errors. Invalid payload, unknown task type and oversized result are permanent; unclassified exceptions are retryable.
- Permanent failures and exhausted budgets go to DEAD_LETTER.

## Idempotency (submission)

- Scope is `(project_id, idempotency_key)`, enforced by the unique constraint, never by check-then-insert.
- Normalization: validate into a typed model, apply defaults, then serialize as JSON with sorted keys and no insignificant whitespace. NaN and Infinity are rejected. No Unicode normalization; `1` and `1.0` differ.
- Fingerprint: SHA-256 over a format version, task type, payload, priority, max attempts and the schedule *as requested*. The mutable `available_at` is excluded.
- Insert with `ON CONFLICT (project_id, idempotency_key) DO NOTHING RETURNING`. If nothing returns, read the existing row in a new statement. Same fingerprint returns that job; a different one returns HTTP 409.
- Defaults are applied before hashing, so omitting a field equals sending its default. Timestamps are converted to UTC. Key order and whitespace do not matter; `1` and `1.0` differ.
- A replay is revalidated first: if its task has since been disabled, it receives 422.
- Keys prevent duplicate **submission** only. They say nothing about duplicate execution.
- A competing request waits for an uncommitted holder of the key, up to `lock_timeout`, then gets 503 and can safely retry.
- Retention: a key is remembered as long as its job row. If jobs are ever purged, a reused key creates a new job.

## Execution guarantees and limits

- Processing is **at-least-once**, subject to system availability and finite retries. A job can end in DEAD_LETTER without ever succeeding.
- Duplicate execution is possible. Neither exactly-once execution nor exactly-once external side effects are guaranteed.
- Submission idempotency does not make execution or side effects idempotent; handlers must do that themselves.
- Lease tokens protect database state. They cannot undo external side effects.
- Priority ordering is best-effort under concurrency.
- Availability and durability depend on PostgreSQL.
- Python threads cannot be forcibly terminated safely; the watchdog ends the process.
- Lease or deadline expiry revokes database ownership only. It does not prove the old handler stopped.

## Security model

- API keys: 128-bit random public key ID and 256-bit random secret, returned once after commit, stored as a SHA-256 digest of the full credential. Digest comparison uses `hmac.compare_digest`; missing/inactive keys use a dummy digest. This does not imply constant-time database lookups. Sent only in the Bearer header. No key cache; each accepted request performs a fresh lookup using PostgreSQL statement time for expiry, so revocation applies to subsequent authentication checks, not already admitted requests.
- Job submission, list, detail, attempts and events are scoped to the key's project and parameterized. The worker pool remains shared and trusted; global worker monitoring is not a project endpoint.
- Typed, bounded input: 64 KiB payload and 4 KiB event metadata are enforced. A 64 KiB result limit is enforced in 2A; Phase 3A.2 adds active-job quotas and authenticated request budgets.
- Secrets redacted from logs and stored errors. Restricted CORS. HTTPS in public deployment. Database on a private network.
- No privileged key in frontend code; no secrets in Git.
- Handlers come from an explicit allowlist: no remote code, user-controlled commands, unrestricted URLs or arbitrary file access.
- A future public demo defaults to read-only sanitized monitoring (no payloads, results or errors); submission is authenticated and resource-limited.
- Task types are all demonstration handlers, bounded and individually enabled: `text.sha256`, `text.word_count`, `math.sum`, `demo.sleep`, `demo.fail_until_attempt`, `demo.permanent_failure`.

Phase 3A.1 adds the trusted database operator CLI for project creation, key issuance and revocation. It returns no raw token before a successful commit. There is no remote administration API. Phase 3A.2 implements resource limits; production remains closed until further security and release gates. Loopback-only development is still mandatory.

## Resource efficiency

One API process and one or two workers for local development. Bounded pools (each worker needs two connections), adaptive polling, no broker, no Docker requirement.

## Open questions

1. **Claim index under load.** Many not-yet-due, high-priority rows are scanned before due lower-priority ones. Keep the design and measure in Phase 4.
2. **Mixed worker versions.** An old worker could dead-letter a task type it does not know. Acceptable while all workers are upgraded together.
3. **Recovery placement (2C.1 refinement).** Every regular worker runs recovery in its main loop between attempts, preserving lease supervision responsiveness and avoiding a new pool or service. Recovery waits if all workers are busy; revisit placement only if measured recovery latency requires it.


### Phase 3A.2 — project admission controls

All service submissions take a PostgreSQL project row NO KEY UPDATE lock before
the replay check and active count. The lock serializes admission per project,
while remaining compatible with foreign-key checks. READ COMMITTED statements
after acquisition see earlier admissions. Worker transitions among active states
do not increase the count; terminal transitions can only reduce it. Other direct
SQL writers are not part of this admission contract. The unique idempotency
constraint and atomic SUBMITTED event remain the last line of defense.

Authenticated requests separately lock the same project and commit one budget
increment before dispatch. The window starts at the first admitted request and
expires at 60 seconds; database time is sampled after locking. Counters replace
rather than accumulate history. Clock rollback conservatively prolongs a window.
A 429 for rate exhaustion reports Retry-After; a queue quota rejection cannot
predict a completion time. Different project locks are independent; one hot
project is serialized. Database failures fail closed, and a committed admission
can be charged even if the downstream response is lost. Settings are deployment
wide, not dynamic per project. No dependency or infrastructure addition.

Scheduling review: priority descending, due time ascending and SKIP LOCKED
remain unchanged; strict ordering and starvation freedom are not guaranteed.
Future jobs consume quota, and retries retain it. Do not implement ageing or
tenant-weighted scheduling without Phase 4 workload evidence. Public exposure
still needs unauthenticated abuse controls, operator authorization and retention.


### Phase 3B backend — read-only monitoring

The operator credential has a disjoint format from project keys. Configuration
is opt-in, local/test routes only, and the SHA-256 digest is compared before any
database access. No rate-limit/project budget bypass for project endpoints and
no global access for project keys. Only high-entropy generated secrets are
appropriate; rotating the single local token requires restart. Existing trusted
local worker listing is unchanged.

Overview uses REPEATABLE READ plus PostgreSQL read-only transaction mode and a
single database clock sample. Grouped counts distinguish due and future waiting
jobs, expired ownership, worker health, terminal job outcomes in a trailing
24-hour window and attempt statistics. Mean successful attempt duration is based
on finished successful attempts; first-claim latency starts at job creation
(includes scheduled wait). Null means no applicable observations. Bounded job
and attempt pages select metadata fields only. No arbitrary SQL, mutation routes,
payloads, error messages or lease tokens. Synchronous requests run in FastAPI's
threadpool and release sessions after response construction. Per-request
snapshots do not guarantee consistency across pages or endpoints.

Historical aggregates may scan tables; existing database timeouts apply. No
metrics collector, additional connection pool or migration. The dashboard polls these endpoints without bundling privileged credentials. Full production operator identity, expiry/revocation, audit, and
unauthenticated abuse defenses remain outside this local-only increment.

### Phase 3B local operator UI

`dashboard/` is a separately locked React/TypeScript/Vite application.
It renders only verified monitoring API metadata and aggregate fields.
A local Vite proxy (127.0.0.1:5173 dev, 4173 preview) forwards the monitoring
prefix to the loopback API on port 8000. No CORS or FastAPI changes, no new
database connection management, and no dependency on the API for building.
Only the active screen polls, plus an optional selected job attempt panel.
Polling starts immediately and waits 10 seconds after completion; each
request has a 12-second timeout and path changes cancel prior requests.
The client validates rendered response fields before displaying them.
Failed periodic polls retain the previous successful snapshot with a stale
warning; HTTP 401 resets the session. The operator token is entered once,
stored in React state, sent as a Bearer header, and never written to browser
storage. Local browser/process access is trusted; this is not a production
authentication or deployment boundary. No client-side persistence of metrics,
WebSockets, mutations, or claim of globally consistent cross-request snapshots.


### Phase 4A — local request admission and credential redaction

A pure ASGI middleware gates local/test versioned routes before router
dependencies, authentication and database lookups. A fixed-window counter and
in-flight counter share one short lock and constant-size state per app instance.
The counter is deliberately not keyed on untrusted addresses or credentials.
It is separate from transactional PostgreSQL project quotas. A finally block
releases the in-flight slot after the response or cancellation. Request-body
deadline covers streaming after authentication, not TCP or database time.
Origin/Fetch Metadata checks supplement loopback Host/client checks, not
authentication; browser monitoring uses the local Vite proxy. See
docs/SECURITY_REVIEW.md for limitations and remaining public release gates.

### Phase 5A packaging and verification boundary

The same locked Python image runs migration, API and worker as separate
processes. The isolated Compose rehearsal uses a dedicated PostgreSQL 17
volume, a migration-success gate, schema-aware readiness, and bounded
nonzero-exit restart policies. No port is published; the authenticated
local API binds inside its own container. The frontend is built separately
in CI. Production routes and worker guards are unchanged. Container and
remote CI acceptance are pending. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
