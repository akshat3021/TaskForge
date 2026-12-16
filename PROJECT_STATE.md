# Project state

**Status: PHASE_2A_AWAITING_FINAL_ACCEPTANCE** · Last implementation: 2026-12-15

## Phase history
Phases 0, 1A and 1B accepted (1B: supervisor source review, owner's Windows verification, commit `b35d11e`).

## Approved scope
Phase 2A plus the two supervisor corrections (TF-007, TF-008). Phases 2B and 2C are not authorized.

## Completed
Worker process with registration, atomic claiming, six task handlers, lease renewal, guarded finalization, retries with backoff, dead-lettering and graceful shutdown. Phase 1B documentation and validation corrections.

## Supervisor review of Phase 2A
Source review found two issues, now corrected: **TF-007** (clock read between the job and attempt locks) and **TF-008** (control thread not checked after `join`). The supervisor approved the CLI additions, task allowlist, event names, retry semantics, timing defaults and the abandonment policy for lost leases. The supervisor's own run under Python 3.13.5 lacked Psycopg (37 unit failures from the missing dependency), and the integration suite was not independently reproduced.

## Verification
**Owner, Windows 10 (reported, not reproduced here), Phase 1B:** Ruff passed (52 files); 144 unit tests (23.97 s); 71 integration tests (42.94 s); live Swagger; live HTTP 409. Not confirmed: remote GitHub Actions, manual 202/200 smoke responses, live readiness response.

**Implementer, Linux sandbox with PostgreSQL 17.12, Phase 2A and corrections:** 211 unit and 130 integration tests; see [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

**Expected Windows baseline:** the integration suite skips the POSIX SIGTERM test, so before the new regression tests it was **118 passed, 1 skipped**. With the corrections it should be **129 passed, 1 skipped** (130 collected), and 211 unit tests. The owner's repository was not accessible; commit `b35d11e` is unverified by me.

## Unverified
- Phase 2A on Windows, including worker signal handling and Ctrl+C (instructions in README.md).
- Remote CI; Docker Compose.
- Behaviour after a worker crash (not implemented).

## Known limitations
- **No recovery:** a killed worker, a lost lease or an unacknowledged claim leaves a job RUNNING indefinitely (Phase 2C).
- **No watchdog:** a hung handler cannot be stopped; deadlines revoke database ownership only.
- Heartbeats are written only while an attempt runs; a crashed worker stays `ACTIVE`.
- Unsupported task types stay queued; many at the head of the queue slow claims.
- A forced shutdown consumes one attempt.
- A stalled control thread ends the worker with exit status 1, leaving its row `ACTIVE` and any blocked outcome unrecorded (the job is abandoned until Phase 2C).
- No authentication; job routes and workers are local-only.

## Decisions for review
Approved by the supervisor: extra `--exit-when-idle` option; workers use `TASKFORGE_ENABLED_TASKS`; handler exceptions of unknown type are retryable with the class name only; exhausted retryable failure records outcome RETRYABLE_ERROR; abandoned (lease-lost) attempts are not finalized; heartbeat during attempts only; five worker timing settings; event names `CLAIMED`, `SUCCEEDED`, `RETRY_SCHEDULED`, `DEAD_LETTERED`.

## Key files
`taskforge/worker/`, `taskforge/jobs/execution.py`, `taskforge/jobs/registry.py`, `tests/integration/test_worker.py`, `ARCHITECTURE.md`

## Next proposed task
Phase 2B: heartbeat supervision and stale-worker detection, after review.

## Blockers
Supervisor review.
