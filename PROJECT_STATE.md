# Project state

**Status: PHASE_2C1_ACCEPTED** · Checkpoint review: 2026-12-20

## Phase history
Phases 0 to 2C.1 accepted for checkpoint. Phase 2A was verified on the owner's Windows laptop, committed as `dee6b40` and pushed.

## Approved scope
Phase 2B plus TF-009 to TF-012 and two Windows-specific test corrections; Phase 2B checkpoint `4b70162`, tag `phase-2b`, pushed and clean (owner screenshot). Phase 2C.1 implements expired-lease recovery only. Implementation and review now take place in the supervising ChatGPT conversation.

## Supervisor review of Phase 2B
The supervisor accepted the architecture (idle-loop and control-thread heartbeats, at most two connections, independent heartbeat and renewal transactions, derived health, a read-only local worker API, OFFLINE as observation only) and required four corrections, now implemented: **TF-009** (a claim could start after shutdown was observed), **TF-010** (a failed `DRAINING` update was never retried), **TF-011** (the worker listing was not one consistent snapshot), **TF-012** (ownership bounds were not conservative enough around slow database calls). The supervisor verified the archive and patch but could not run the suites, the Linux runtime results below are the implementer's and the Windows results are the owner's.

## Completed
Continuous worker heartbeats (idle loop plus control thread); derived worker health; `GET /api/v1/workers`; hardened lease supervision (rejection reasons, conservative ownership estimate, capped backoff); validated timing settings.

## Phase 2C.1 implementation
Bounded recovery in the regular worker loop; transactional attempt closure, ownership clearing, retry/dead-letter and history events. No heartbeat-based recovery, new dependencies, migration or new threads. Added PostgreSQL regression scenarios and a unit backoff check; owner Windows verification completed.

## Verification
**Owner, Windows 10 build 19045 (reported, not reproduced here), Phase 2A at `dee6b40`:** Python 3.12.10, PostgreSQL 17.12; lock check (35 packages), Ruff lint and format (65 files) passed; worker unit module 22 passed; full unit suite 212 passed (219.78 s); integration 129 passed, 1 skipped (POSIX SIGTERM test) in 93.01 s; 341 passing in total. Live runs: `math.sum` [10,20,30,40] gave 100 in one attempt (63 ms); a retryable job succeeded on attempt 3 across two workers (delays 1.998 s and 2.952 s); a permanent failure dead-lettered after one attempt; a 30 s `demo.sleep` completed in about 30.10 s with exit code 0; readiness returned 200. These are not benchmarks. The Ctrl+C keypress and the final persisted worker state were not observed; remote GitHub Actions, Docker, forced cancellation on Windows and a manual HTTP 200 idempotent replay remain unverified.

**Supervisor's Windows test correction** (`taskforge-phase2a-windows-test-fix.patch`, tests only) replaced a socket-timing assumption in a startup backoff test with deterministic verification. Applied here once; the tree matched the corrected Phase 2A export first.

**Implementer, Linux sandbox with PostgreSQL 17.12, Phase 2B and corrections:** 248 unit and 178 integration tests; a live smoke test with Uvicorn and worker processes; the 13 failing-then-passing regression tests are itemized in the report. See [docs/TEST_REPORT.md](docs/TEST_REPORT.md). I cannot read the private repository, so commit `dee6b40` is unverified by me.

**Owner, Windows 10 build 19045, Phase 2B (2026-12-20):** 248 unit passed (44.48 s); after two test-only portability fixes, 176 integration passed, 2 POSIX-signal tests skipped (124.99 s). Lock check (35 packages), locked sync, Ruff lint and format (70 files), and diff whitespace checks passed. The short manual 15 s job logged a successful finish and the worker returned to the prompt. API readiness returned 200. An earlier 30 s job lost confirmed ownership, discarded its result and remained RUNNING with an invalid lease; the worker was listed STOPPED. The cause of lost confirmation was not established. A second 15 s submission was accepted as QUEUED, not verified to completion. See the test report for details. 424 automated passes on Windows; these are not benchmarks.

**Owner, Windows 10 build 19045, Phase 2C.1 (2026-12-20):** Ruff lint and format (72 files), diff whitespace and 249 unit tests passed (76.04 s). Initial full integration run: 184 passed, 1 failed, 2 skipped; renewable-lease test discarded its result after ownership loss. Three isolated reruns passed (6.96, 4.69, 4.91 s). Final full integration run: 185 passed, 2 POSIX skips (175.52 s). Total final automated passes: 434. Live forced process-tree termination during attempt 1: job remained RUNNING, then recovery closed the attempt as LEASE_EXPIRED, scheduled a retry (1.118 s), and a different worker succeeded on attempt 2 (30.058 s). See [docs/TEST_REPORT.md](docs/TEST_REPORT.md). These are verification runs, not benchmarks.

## Unverified
- Exact Ctrl+C keypress count, retest worker's persisted STOPPED state/exit code, forced cancellation, and reliable 30 s shutdown under local load.
- Remote CI; Docker Compose.
- Independent sandbox runtime reproduction is unavailable; watchdog execution is not implemented.

## Known limitations
- Intermittent loss of confirmed ownership in the short-lease regression test; the final full run and three targeted reruns passed, but the root cause is unresolved. Keep fencing intact and investigate recurrence.
- Recovery runs between attempts, not while all workers are busy. OFFLINE remains observation only. Slow batches can delay idle heartbeats; malformed historical data may require operator intervention.
- **No watchdog:** a hung handler cannot be stopped; deadlines revoke database ownership only.
- A heartbeat shows recent responsiveness of the worker loop or control thread, not that a handler is healthy.
- Timeouts bound normal failures, not every network stall.
- A worker that dies stays `ACTIVE`. The workers table has no retention, so it grows with each process start.
- A forced shutdown consumes one attempt; a stalled control thread ends the worker with status 1 and leaves its row `ACTIVE`.
- No authentication; job and worker routes and workers are local-only.

## Behaviour clarified by the corrections
- No claim is started once shutdown has been observed (loop and `--once`); a claim already in flight is run and recorded, because a signal cannot be atomic with a transaction.
- `DRAINING` is retried at the heartbeat interval until persisted; a failure does not disable heartbeats or renewals, although a blocking call on the shared control thread can delay them.
- The worker listing is one read-only REPEATABLE READ snapshot (this connection only).
- A claim acknowledged after its conservative ownership window is not run (the job is abandoned until an expired-lease recovery pass). Conservative means a result PostgreSQL would still accept can be discarded; stalled calls are not interrupted (watchdog is Phase 2C).

## Decisions for review
Heartbeats come from the idle loop and the per-attempt control thread (not one persistent thread), so no extra thread or connection exists; lease renewal no longer writes heartbeats; health uses "at least the threshold is OFFLINE"; the worker endpoint reports `current_job_lease_valid` beside `current_job_id`; startup rejects timing combinations (threshold below twice the heartbeat, polling slower than heartbeats, control timeouts not below the threshold and join timeout); retry backoff is capped at the heartbeat interval; no schema or dependency change.

## Key files
`taskforge/worker/runner.py`, `taskforge/jobs/workers.py`, `taskforge/api/workers.py`, `taskforge/jobs/execution.py`, `tests/integration/test_worker_health.py`, `tests/unit/test_supervision.py`, `ARCHITECTURE.md`

## Next proposed task
Phase 2C.2: execution watchdog and hung-handler termination, after the owner commits and pushes this checkpoint. Include longer live runs and fault injection; investigate recurring lease-confirmation delays without weakening fencing.

## Blockers
Owner Git checkpoint and push pending. No watchdog yet.
