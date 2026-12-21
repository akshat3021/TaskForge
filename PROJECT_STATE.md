# Project state

**Status: PHASE_5C_RELEASE_CANDIDATE** · Checkpoint review: 2026-12-21

## Phase history
Phases 0 to 2C.2 accepted for checkpoint; Phase 2 is complete. Phase 3A.1 runtime verification and Git checkpoint complete (ef71569, phase-3a1); 3A.2 accepted and pushed as a5f4a1c (phase-3a2); Phase 3B monitoring backend accepted on owner Windows and pushed at b80ad55 (phase-3b-monitoring); dashboard accepted and pushed at 383d958 (phase-3b); final documentation a46bc30 pushed. Phase 2A was verified on the owner's Windows laptop, committed as `dee6b40` and pushed.

## Approved scope
Phase 2B plus TF-009 to TF-012 and two Windows-specific test corrections; Phase 2B checkpoint `4b70162`, tag `phase-2b`, pushed and clean (owner screenshot). Phase 2C.1 implements expired-lease recovery and was pushed as `826285d` with tag `phase-2c1` (owner screenshot). Phase 2C.2 implements the execution watchdog and is accepted on the owner's Windows evidence; pushed as `8785a11` with tag `phase-2c2` and clean working tree (owner screenshot). Phase 3A is split into 3A.1 authentication and 3A.2 abuse controls, to keep acceptance gates focused. Implementation and review now take place in the supervising ChatGPT conversation. Handoff documentation commit `f6bbeb4` was pushed to main and clean (owner Git output). Owner resumed on 2026-12-21.

## Supervisor review of Phase 2B
The supervisor accepted the architecture (idle-loop and control-thread heartbeats, at most two connections, independent heartbeat and renewal transactions, derived health, a read-only local worker API, OFFLINE as observation only) and required four corrections, now implemented: **TF-009** (a claim could start after shutdown was observed), **TF-010** (a failed `DRAINING` update was never retried), **TF-011** (the worker listing was not one consistent snapshot), **TF-012** (ownership bounds were not conservative enough around slow database calls). The supervisor verified the archive and patch but could not run the suites, the Linux runtime results below are the implementer's and the Windows results are the owner's.

## Completed
Continuous worker heartbeats (idle loop plus control thread); derived worker health; `GET /api/v1/workers`; hardened lease supervision (rejection reasons, conservative ownership estimate, capped backoff); validated timing settings.

## Phase 2C.1 implementation
Bounded recovery in the regular worker loop; transactional attempt closure, ownership clearing, retry/dead-letter and history events. No heartbeat-based recovery, new dependencies, migration or new threads. Added PostgreSQL regression scenarios and a unit backoff check; owner Windows verification completed.

## Phase 2C.2 implementation
One short-lived watchdog thread per handler uses the pre-claim monotonic deadline. At the deadline it requests cancellation; an uncooperative handler causes process exit 124 after a configurable grace (default 2 s, greater than zero and at most 10 s). No blocking I/O in the watchdog. Disarming and hard exit are serialized, and the timer is joined before outcome finalization. Late handler outcomes are discarded and the database recovery path closes expired attempts. No new task type, dependency, database connection or migration.

## Phase 3A.1 implementation

Project API keys use a 128-bit random public identifier plus a 256-bit random secret, SHA-256 digest storage, constant-time digest comparison, 90-day default expiry and idempotent revocation. Trusted operator CLI creates projects, issues and revokes keys. All job routes derive project identity from an uncached Bearer authentication check. Unknown, invalid, expired and revoked credentials return the same 401. Project credentials cannot see the global worker endpoint. Existing local-only tests explicitly enable trusted local mode; default authentication is on. No schema or dependency change. Production routes remain disabled. Rate limits and quotas are implemented in the 3A.2 implementation below; Phase 3B adds verified local operator authorization for monitoring.

## Verification
**Owner, Windows 10, Phase 3A.1 (2026-12-21):** Python 3.12.10, PostgreSQL integration against the disposable database. Ruff lint passed; initial format check identified one line wrapping correction in `taskforge/api/jobs.py` (no logic change). Targeted authentication unit: 18 passed (19.73 s); full unit: 274 passed (76.69 s); targeted PostgreSQL: 7 passed (44.93 s); full integration: 195 passed, 2 POSIX skips (260.86 s). Total 469 passes. Diff whitespace passed. Live CLI-created project/key authorized `math.sum` submission and detail retrieval (same job, QUEUED); CLI revocation returned Revoked and subsequent authenticated list returned 401. Manual missing-key and readiness response outputs were not supplied; missing-key denial is covered by unit tests. Final Ruff format output was not supplied. The owner subsequently confirmed commit/tag/push (ef71569, phase-3a1). Remote CI and Docker are unverified.

**Implementer, Phase 3A.1:** Python compilation, offline lock check and patch whitespace passed; locked sync failed because the dependency cache lacks required wheels. Ruff, pytest and real PostgreSQL tests NOT RUN. Added 18 unit and 7 PostgreSQL integration cases; expected totals (not results): 274 unit and 197 collected integration cases (195 passing and two POSIX skips expected on Windows).
**Owner, Windows 10 build 19045 (reported, not reproduced here), Phase 2A at `dee6b40`:** Python 3.12.10, PostgreSQL 17.12; lock check (35 packages), Ruff lint and format (65 files) passed; worker unit module 22 passed; full unit suite 212 passed (219.78 s); integration 129 passed, 1 skipped (POSIX SIGTERM test) in 93.01 s; 341 passing in total. Live runs: `math.sum` [10,20,30,40] gave 100 in one attempt (63 ms); a retryable job succeeded on attempt 3 across two workers (delays 1.998 s and 2.952 s); a permanent failure dead-lettered after one attempt; a 30 s `demo.sleep` completed in about 30.10 s with exit code 0; readiness returned 200. These are not benchmarks. The Ctrl+C keypress and the final persisted worker state were not observed; remote GitHub Actions, Docker, forced cancellation on Windows and a manual HTTP 200 idempotent replay remain unverified.

**Supervisor's Windows test correction** (`taskforge-phase2a-windows-test-fix.patch`, tests only) replaced a socket-timing assumption in a startup backoff test with deterministic verification. Applied here once; the tree matched the corrected Phase 2A export first.

**Implementer, Linux sandbox with PostgreSQL 17.12, Phase 2B and corrections:** 248 unit and 178 integration tests; a live smoke test with Uvicorn and worker processes; the 13 failing-then-passing regression tests are itemized in the report. See [docs/TEST_REPORT.md](docs/TEST_REPORT.md). I cannot read the private repository, so commit `dee6b40` is unverified by me.

**Owner, Windows 10 build 19045, Phase 2B (2026-12-20):** 248 unit passed (44.48 s); after two test-only portability fixes, 176 integration passed, 2 POSIX-signal tests skipped (124.99 s). Lock check (35 packages), locked sync, Ruff lint and format (70 files), and diff whitespace checks passed. The short manual 15 s job logged a successful finish and the worker returned to the prompt. API readiness returned 200. An earlier 30 s job lost confirmed ownership, discarded its result and remained RUNNING with an invalid lease; the worker was listed STOPPED. The cause of lost confirmation was not established. A second 15 s submission was accepted as QUEUED, not verified to completion. See the test report for details. 424 automated passes on Windows; these are not benchmarks.

**Owner, Windows 10 build 19045, Phase 2C.1 (2026-12-20):** Ruff lint and format (72 files), diff whitespace and 249 unit tests passed (76.04 s). Initial full integration run: 184 passed, 1 failed, 2 skipped; renewable-lease test discarded its result after ownership loss. Three isolated reruns passed (6.96, 4.69, 4.91 s). Final full integration run: 185 passed, 2 POSIX skips (175.52 s). Total final automated passes: 434. Live forced process-tree termination during attempt 1: job remained RUNNING, then recovery closed the attempt as LEASE_EXPIRED, scheduled a retry (1.118 s), and a different worker succeeded on attempt 2 (30.058 s). See [docs/TEST_REPORT.md](docs/TEST_REPORT.md). These are verification runs, not benchmarks.

**Implementer, Phase 2C.2 sandbox:** standalone standard-library watchdog checks passed: 30 normal disarm cycles, cooperative cancellation, exception cleanup and three child-process hard exits (124). Python compilation, offline lock check and diff whitespace passed. Full locked install and PostgreSQL execution blocked by unavailable dependencies/server; Ruff and pytest not run. See test report.

**Owner, Windows 10 build 19045, Phase 2C.2 (2026-12-20):** Ruff lint and format (74 files) and diff whitespace passed. Initial watchdog unit run: 4 passed, 1 failed because the isolated child could not import the package. A test-only fix explicitly supplies the repository import path while retaining the temporary working directory. After correction, 5 watchdog unit tests passed (2.47 s); full unit suite 256 passed (98.54 s); targeted PostgreSQL watchdog/deadline cases 3 passed (44.29 s); full PostgreSQL integration suite 188 passed, 2 POSIX-signal skips (211.82 s). Total final automated passes: 444. The integration tests exercised cooperative deadline cancellation, hard worker exit and recovery with retry and with an exhausted attempt budget. No additional manual crash trial is claimed. See [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## Unverified
- Exact Ctrl+C keypress count, retest worker's persisted STOPPED state/exit code, manual second-signal cancellation, and reliable 30 s shutdown under local load.
- Remote CI; Docker Compose.
- Independent sandbox locked-runtime and PostgreSQL verification for Phase 2C.2 remains unavailable.

## Known limitations
- Intermittent loss of confirmed ownership in the short-lease regression test; the final full run and three targeted reruns passed, but the root cause is unresolved. Keep fencing intact and investigate recurrence.
- Recovery runs between attempts, not while all workers are busy. OFFLINE remains observation only. Slow batches can delay idle heartbeats; malformed historical data may require operator intervention.
- The watchdog only supervises handler execution (including validation). It cannot run if the process or GIL is frozen; claim/finalization network stalls are not bounded by this timer. Worker relaunch is external (manual locally; deployment restart policy later).
- A heartbeat shows recent responsiveness of the worker loop or control thread, not that a handler is healthy.
- Timeouts bound normal failures, not every network stall.
- A worker that dies stays `ACTIVE`. The workers table has no retention, so it grows with each process start.
- A forced shutdown consumes one attempt; a stalled control thread ends the worker with status 1 and leaves its row `ACTIVE`.
- Authentication implemented and verified on owner Windows. Jobs and workers are still local-only; global worker monitoring is restricted to explicitly unauthenticated trusted local mode. Project quotas and authenticated request-rate limits are now verified; unauthenticated abuse controls and production operator lifecycle are pending; opt-in local operator authentication is verified in Phase 3B. Revocation does not cancel previously admitted requests or jobs. All database operators and workers remain trusted.

## Behaviour clarified by the corrections
- No claim is started once shutdown has been observed (loop and `--once`); a claim already in flight is run and recorded, because a signal cannot be atomic with a transaction.
- `DRAINING` is retried at the heartbeat interval until persisted; a failure does not disable heartbeats or renewals, although a blocking call on the shared control thread can delay them.
- The worker listing is one read-only REPEATABLE READ snapshot (this connection only).
- A claim acknowledged after its conservative ownership window is not run (the job is abandoned until an expired-lease recovery pass). Conservative means a result PostgreSQL would still accept can be discarded; stalled database claims/finalization calls are not interrupted by the handler watchdog.

## Decisions for review
Heartbeats come from the idle loop and the per-attempt control thread (not one persistent heartbeat thread), so heartbeats require no additional thread or connection; lease renewal no longer writes heartbeats; health uses "at least the threshold is OFFLINE"; the worker endpoint reports `current_job_lease_valid` beside `current_job_id`; startup rejects timing combinations (threshold below twice the heartbeat, polling slower than heartbeats, control timeouts not below the threshold and join timeout); retry backoff is capped at the heartbeat interval; no schema or dependency change.

## Key files
`taskforge/worker/runner.py`, `taskforge/jobs/workers.py`, `taskforge/api/workers.py`, `taskforge/jobs/execution.py`, `tests/integration/test_worker_health.py`, `tests/unit/test_supervision.py`, `ARCHITECTURE.md`

## Phase 3A.2 verified — 2026-12-21
Active-job limits are enforced in submission transactions under a project NO KEY UPDATE lock.
QUEUED (including scheduled jobs), RUNNING and RETRY_WAIT consume capacity; terminal jobs do not.
Replays bypass the queue quota, conflicts remain 409; authenticated replays still count as requests.
Fixed windows use the database clock after locking, shared by all keys and API processes for a project.
Migration 0002 stores a bounded counter/window pair and adds a partial active-job index; no dependency change.
All API instances must use identical limits. Trusted local bypass retains the queue quota only.
Strict priority may starve lower-priority jobs; SKIP LOCKED is not strict ordering. No scheduler changes
are proposed until Phase 4 measurements; production exposure remains disabled.

**Owner Windows evidence (2026-12-21):** Python 3.12.10; lock check 35 packages (109 ms);
Ruff lint passed and 83 files formatted; 282 unit passes (61.29 s); 9 targeted PostgreSQL
passes (6.56 s); 205 full integration passes, 2 platform skips (208.58 s), total 487 passes.
Development schema 0002 (head), Alembic check no new upgrade operations, diff whitespace passed.
Initial targeted test setup failed due to unset test URL; corrected by setting it, no code change.
Tests are functional verification, not benchmarks. Implementer runtime NOT RUN due to unavailable
locked dependencies. Remote CI and Docker remain unverified.

## Phase 3B monitoring backend verified — 2026-12-21
Opt-in local-only monitoring credential (tfo_ plus 256-bit random secret) configured
via SecretStr, digest-only in app state, separate from project keys. Read-only GET
overview, workers, job summaries and attempt summaries; no payloads, results,
error strings or lease tokens. Consistent PostgreSQL snapshots, bounded list pages.
24-hour counts and mean successful-attempt duration; first-claim delay includes scheduled
waiting. No migration, dependencies, persisted metrics, frontend or scheduler changes.

**Owner Windows verification (2026-12-21):** lock check resolved 35 packages (3 ms);
Ruff lint and format passed (87 files); 302 unit passes (47.66 s); 211 PostgreSQL
integration passes, 2 platform skips (286.54 s); diff whitespace passed. Total
513 passes. Initial targeted monitoring setup produced six PostgreSQL connection
timeout errors; full suite subsequently passed, without a code fix, cause unconfirmed.
Live authenticated overview, workers and jobs returned real data: 13 total jobs
(1 queued, 11 succeeded, 1 dead-letter), 11 worker records (0 online, 5 offline,
6 stopped). Jobs pagination limit 5, has_more true. Empty 24-hour duration metrics
were null. Attempt inspection is covered by integration tests; no manual live
attempt request reported. Implementer runtime, remote CI and Docker not run.

## Phase 3B dashboard — 2026-12-21

Owner confirmed clean Git main synchronized with origin at `b80ad55`, annotated
tag `phase-3b-monitoring` pushed. Dashboard implements local operator sign-in,
live aggregate overview, job filters/pagination, attempt history and worker health.
React/TypeScript/Vite only; separate npm lockfile. No Python code, schema or
dependency changes. No mutation endpoints, credentials persisted in the browser,
historical series or public exposure. Sandbox Node 24.24.0: locked install, 11
frontend tests and TypeScript/Vite build passed. npm audit reported a critical
issue in initial Vite pin; repinned to 7.3.8, audit reported zero known vulnerabilities.
Browser smoke was blocked in the sandbox by the missing Chromium executable.
Owner Windows subsequently verified the live dashboard: 11 frontend passes,
typecheck/build (3.36 s), npm audit zero reported vulnerabilities, Git diff
check and dry-run staging passed. Screenshots confirm live operator login,
overview, job/attempt inspection, dead-letter filter, worker health,
sign-out, invalid-token rejection, request failure on API outage and restored
monitoring after restart. Snapshot: 12 succeeded and one dead-letter, one
online, five offline and six stopped workers. Cumulative latest recorded
automated suites: 302 unit + 211 integration + 11 frontend = 524 passes,
two skips. See docs/TEST_REPORT.md for limits; not a benchmark.

## Phase 4A security hardening accepted — 2026-12-21

Based on owner-confirmed Phase 3B tag `phase-3b` at `383d958` and final
documentation commit `a46bc30`. See [security review](docs/SECURITY_REVIEW.md).
Added bounded local pre-authentication admission, concurrency, query length,
body deadline and framing checks, browser-origin checks and credential log
redaction. No migration, Python dependency, worker or frontend change.
Production job/monitoring routes remain closed. Sandbox: 327 unit passes
(25 new), Ruff checks passed, uv audit reported no known issues in 34
packages. Owner Windows: 327 unit and 211 PostgreSQL integration passes,
2 platform skips; lock/sync/lint/format/diff passed. Dashboard compatibility
verified using live records and a new worker; owner confirmed remaining
polling/authentication checks passed. See docs/TEST_REPORT.md.

## Next verification gate

Phase 4A is accepted and owner confirmed clean main pushed at `6e07fcd`
with annotated `phase-4a` tag. Phase 4B adds five actual PostgreSQL
session termination tests covering claim, finish, recovery, readiness and
pool reconnect. See [fault simulation](docs/FAULT_SIMULATION.md). No runtime
code, dependency, schema or frontend change. Sandbox: 327 unit passes,
218 integration collected, lint/format and lock passed. PostgreSQL NOT RUN
in sandbox (no server). Owner Windows: targeted fault suite 5 passed in
19.04 s; full integration 216 passed, 2 skips in 294.03 s; full unit 327
passed in 87.96 s; diff check clean. Targeted cases are included in full
counts (543 backend passes). Lock/lint/format passed in sandbox; repeat on
owner Windows before committing. Owner confirmed commit 41f8263, annotated phase-4b tag pushed and clean main,
lock/lint/format passed (92 files). Phase 4C benchmark harness candidate
uses a separate marked taskforge_bench database, real authenticated ASGI
submission and separate worker processes, exact job/attempt/event checks,
CPU/RSS and JSON reports. See docs/BENCHMARKS.md. Owner Windows: 22 targeted benchmark tests, 349 unit passes, 216 integration passes and 2 skips; lint/format and diff passed. Smoke completed (4 trials); full benchmark completed (15 trials with 60 verified jobs each). Median authenticated ASGI submission: 32.52/37.06 jobs/s (1/4 clients); median drain: 33.37/32.96/21.84 jobs/s (1/2/4 workers). Raw evidence and limitations in docs/BENCHMARKS.md. Owner subsequently confirmed lock check and pushed b87fda4 with phase-4c tag, clean main. Phase 5A adds an isolated no-port Compose stack, non-root locked Python image, migration startup gate, worker restart policy and CI dashboard/container smoke. No production access or cloud deployment. Sandbox 357 unit passes (8 new), 218 integration collected, lock/lint/format and static YAML checks passed. Docker/PostgreSQL execution not run; offline npm cache incomplete. Remote CI must pass before tagging Phase 5A. See docs/DEPLOYMENT.md.
Owner requested direct ChatGPT release preparation and questioned mandatory cloud hosting. Phase 5B is deferred for this local release candidate; public publication remains subject to owner approval.

## Blockers

Public exposure remains blocked on production operator lifecycle, shared
admission and edge protection, retention, deployment verification and a
safe public demo. Remote CI and Docker remain unverified. The earlier
intermittent Windows lease-renewal failure remains a risk.

## Release candidate review — 2026-12-21

Owner screenshot shows successful CI run #27 for commit `2739a26` (2m 49s). Individual job outcomes and tag are not confirmed. The archive was inspected and Python compilation passed; locked tests were not rerun in this review. See [release checklist](docs/RELEASE.md). No production access change.
