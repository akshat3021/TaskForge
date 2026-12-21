# Phase 4B — failure simulation and resilience

Baseline: owner-confirmed commit 6e07fcd, tag phase-4a. These are functional
fault tests, not load or availability benchmarks. PostgreSQL 17 is required.
No application code changes, new dependencies, migrations, services or public
fault injection endpoints.

## Safety and execution

The integration fixture checks that TASKFORGE_TEST_DATABASE_URL differs from
the application database and has the explicit `taskforge:disposable-test`
marker. It resets the test schema and truncates records. Never point it at the
development or production database. Run serially; do not run parallel suites
against the same database.

The new tests terminate only a specific PostgreSQL client backend created by
the test, not the server. The termination helper checks the marker again and
requires matching database and role, a client backend and a PID different
from the control connection. It waits up to five seconds for termination and
asserts success; PostgreSQL rollback removes uncommitted state. No superuser
or extra privilege should be needed to terminate one's own role's sessions.
Do not grant privileges or remove safety checks to make a test pass.

Windows CMD, repository root (set the actual disposable test URL first):

```cmd
uv run --locked pytest -v tests/integration/test_faults.py --log-cli-level=INFO
uv run --locked pytest -q tests/integration --log-level=INFO
```

Owner Windows run: all five targeted tests passed in 19.04 s. Full integration
216 passed, two POSIX-specific skips (218 collected) in 294.03 s. Full unit
327 passed in 87.96 s. See docs/TEST_REPORT.md for measured evidence.

## Fault matrix

| Case | Injection | Invariants checked |
|---|---|---|
| Claim interrupted before commit | Terminate exact backend after claim SQL has flushed, in before_commit | Worker backs off and reconnects; handler runs once, one committed attempt and claim/finish history; no leaked connection |
| Finalization interrupted before commit | Terminate exact backend after result/history flush | Unknown outcome surfaced; no partial result or history; expired attempt recovered, old lease fenced, second owner finishes |
| Recovery batch interrupted | Terminate second recovery transaction before commit | First dead-letter remains durable; interrupted and unexamined rows still RUNNING; next pass closes exactly two; repeat does nothing |
| Idle pool connection lost | Terminate returned API pool connection | Readiness succeeds after pre-ping reconnect; new submission works and idempotent replay returns same job |
| Readiness connection lost mid-request | Terminate the exact connection immediately before schema query | Readiness 503, liveness remains OK, subsequent readiness 200 and pool checkouts released |

The tests use real PostgreSQL transactions; SQLAlchemy events only locate the
injection point. Lease expiry is deliberately set on test rows for deterministic
recovery rather than relying on elapsed time. The before-commit injection
represents the rollback branch of an ambiguous acknowledgement; existing tests
simulate lost acknowledgement after a successful commit. It is not a test
of arbitrary network partitions or actual lost COMMIT packets.

## Existing evidence to rerun (not duplicated)

| Failure | Existing integration source |
|---|---|
| Worker killed, offline state, restart identity | test_worker.py: test_a_killed_worker_turns_offline_and_its_expired_job_is_recovered |
| Watchdog kills hung handler, retry succeeds or exhausts | test_worker.py: test_watchdog_kills_hung_worker_and_another_worker_recovers |
| API absent | test_worker.py: test_once_runs_a_single_cycle_and_a_worker_needs_no_api |
| Concurrent workers, mixed jobs | test_worker.py: test_four_workers_drain_a_mixed_queue_without_double_ownership |
| Concurrent recoverers and stale owners | test_recovery.py |
| Atomic rollback and lost commit acknowledgement | test_claim.py, test_finish.py, test_job_api.py |
| Renewal failures, outage backoff, startup failure | tests/unit/test_supervision.py, tests/unit/test_worker.py |

A historical Windows short-lease test was intermittent. Report any failure;
do not repeatedly rerun until it passes or weaken its assertions. Save first
failure output and use a targeted repeat to investigate.

## Full-server outage is a separate exercise

Session termination tests do not demonstrate resilience to a full database
service outage, disk crash, failover or network partition. The owner uses
one Windows PostgreSQL service for several projects; stopping that service
would affect unrelated databases. Do not do so for this suite. A later
isolated-cluster exercise may stop only a separately provisioned disposable
PostgreSQL instance, verify readiness 503 and liveness 200 during the outage,
restart that instance, then inspect worker backoff, persisted jobs and recovery.
Record observed results and recovery time separately. Do not claim exactly-once
external side effects, automatic failover, durability after storage loss, or
measured availability.

## Phase 4B acceptance

Owner Windows targeted and complete PostgreSQL suites passed; full unit and
diff checks passed. Sandbox lock/lint/format passed; repeat those checks on
owner Windows before committing and pushing phase-4b. Full-service outage
remains outside this scope; no claim of production readiness.
