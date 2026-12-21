# Changelog

No releases yet.

## Unreleased

### Local release preparation
- Clarified local-first scope, architecture overview and release checklist. Cloud deployment deferred; production access restrictions unchanged.

### Added
- API application factory with `GET /health/live`.
- Typed configuration with validation that does not echo input values.
- Standard-library JSON logging with field and URL-credential redaction.
- Unit tests, uv lockfile, CI workflow, optional PostgreSQL Compose file.
- Architecture document, decision records 0001 to 0004, roadmap and agent instructions.

### Changed (Phase 0.1 review)
- Architecture: fixed execution deadline and watchdog design (ADR 0005); ADRs 0001 to 0004 marked Accepted; leases, renewal and recovery moved into Phase 2.
- Dependencies re-locked with a 14-day release-age floor.

### Fixed
- Log redaction now covers non-`dict` mappings (such as HTTP headers), sets and more spellings of sensitive names.
- A log call with mismatched format arguments no longer prints the raw arguments to stderr.

### Phase 0 closure
- Phase 0 conditionally accepted by the supervisor; roadmap restored to the canonical phases.
- Fixed: logs emit `null` for NaN and Infinity; database URLs with fragments, whitespace or unlisted query parameters (including passwords) are rejected.

### Phase 1A
- Added SQLAlchemy 2.0.58, Psycopg 3.3.9 (binary), Alembic 1.20.1.
- Database engine with bounded pool and timeouts; six-table schema; initial migration with guarded downgrade.
- `GET /health/ready`; development project command; PostgreSQL integration tests and CI job.

### Phase 1B
- Added `POST /api/v1/jobs` with task validation, transactional submission events and concurrency-safe idempotency; job, attempt and event queries.
- Added task registry and `TASKFORGE_ENABLED_TASKS`; sanitized error responses; loopback-only access to job routes.
- Fixed: the connection pool is disposed even if the application lifespan fails.

### Phase 2A
- Added `python -m taskforge.worker`: registration, atomic claiming, task handlers, lease renewal, guarded finalization, retry backoff, dead-lettering and graceful shutdown.
- Extended the task registry with handlers and result contracts.
- Phase 1B corrections: OpenAPI documents error responses; unknown field names are no longer echoed in validation errors.
- Fixed: NUL characters are rejected in handler results.

### Phase 2A review fixes
- Fixed (TF-007): finalization now reads the clock after both the job and the attempt row locks are held, and requires the attempt to match the claim's worker and attempt number.
- Fixed (TF-008): the worker verifies that the lease-control thread stopped; if not, it starts no further job and exits with status 1. Renewal continues while the outcome is recorded. Added `TASKFORGE_WORKER_CONTROL_JOIN_TIMEOUT_SECONDS`.
- Tests: child worker processes are killed when a test ends or times out.

### Phase 2B review fixes
- Fixed (TF-009): no claim is started once shutdown has been observed, including the `--once` path; a claim already in flight completes.
- Fixed (TF-010): a failed `DRAINING` update is retried at the heartbeat interval until persisted.
- Fixed (TF-011): the worker listing reads its evaluation time, workers and jobs from one read-only REPEATABLE READ snapshot; multiple RUNNING rows per worker resolve deterministically.
- Fixed (TF-012): a claim acknowledged after its ownership window is not run; a late renewal acknowledgement does not extend trust; renewals are scheduled sooner when the window runs short; timestamps are refreshed around blocking calls.
- The first outage backoff respects short heartbeat intervals; ARCHITECTURE.md corrected (renewal no longer writes heartbeats; heartbeats are not limited to active execution).

### Phase 2B
- Workers heartbeat for their whole registered life (idle loop and control thread), independent of lease renewal; a STOPPED worker is never touched.
- Worker health (ONLINE, OFFLINE, STOPPED) derived from heartbeat age; `GET /api/v1/workers` with filters and pagination.
- Lease supervision: renewal rejection reasons, a conservative local ownership estimate, retry backoff capped at the heartbeat interval.
- New settings `TASKFORGE_WORKER_HEARTBEAT_INTERVAL_SECONDS` and `TASKFORGE_WORKER_OFFLINE_THRESHOLD_SECONDS`, with startup validation of timing combinations.
- Lease renewal no longer writes the worker's heartbeat.
- Supervisor's deterministic Windows backoff test correction applied (tests only).

### Phase 2B checkpoint (2026-12-20)
- Tests: replaced a nanosecond timer assumption with a controlled clock; the crash test now captures its comparison snapshot after termination and checks all job fields while another worker polls.
- Recorded the owner's Windows verification (424 passing tests, 2 platform skips) and manual smoke-test results, including the unconfirmed lease on a 30 s attempt. No production code changes in these two test fixes.

### Added (Phase 2C.1)
- Recover expired leases in bounded passes from the regular worker loop, atomically closing the attempt and scheduling a retry or dead-lettering.
- PostgreSQL recovery regression scenarios and a scheduling/backoff unit test.
- Owner verification: 249 unit and 185 integration tests passed (2 POSIX skips); live process crash was recovered by another worker. One intermittent renewal test failure passed three targeted reruns and the final full suite; root cause remains unresolved.

### Added (Phase 2C.2, verified on owner Windows)
- Independent per-handler watchdog requests cancellation at the fixed execution deadline; exits process 124 if the handler does not return during the configurable grace period.
- Disarm and join watchdog before finalization; reject late handler outcomes and leave durable crash recovery to the existing database transaction.
- Test-only hung handler injection in isolated child processes, including recovery to retry and dead-letter.
- Fixed watchdog subprocess test imports while preserving temporary-directory isolation. Windows verification: 256 unit passes, 188 PostgreSQL integration passes and 2 POSIX skips.

### Added (Phase 3A.1, runtime verified on owner Windows)
- Default project-scoped Bearer authentication using the existing API key schema, with digest-only storage, expiry and revocation.
- Trusted operator CLI for project creation, key issuance and revocation; no remote administration endpoints.
- Authenticated mode omits global worker monitoring; explicit trusted local mode preserves the single-project development workflow.
- Authentication and tenant isolation regression tests. Production API routes remain disabled; no dependency or migration changes.
- Owner Windows verification: 274 unit and 195 PostgreSQL integration passes (2 platform skips); real HTTP submission/retrieval and revocation verified. Final format output not supplied; Git checkpoint ef71569, phase-3a1 subsequently confirmed.


### Phase 3A.2 — owner Windows verified
- Shared PostgreSQL project request budgets, 429 with Retry-After on exhaustion.
- Atomic per-project active-job quota, preserving idempotency semantics.
- Additive migration 0002 stores request windows and indexes active jobs.
- Keep production routes closed; scheduling ordering unchanged pending benchmarks.
- Phase 3A.1 accepted checkpoint: ef71569, phase-3a1.
- Owner Windows verification: 282 unit and 205 integration passes, 2 platform skips; migration 0002 at head, no drift, lock/lint/format and diff checks passed. Git checkpoint pending.


### Phase 3B backend — owner Windows verified
- Local opt-in operator authorization, distinct from project API keys.
- Read-only snapshot overview and metadata-only monitoring endpoints for jobs,
  attempts and workers, no new migration or dependencies.
- Phase 3A.2 owner Git checkpoint confirmed: a5f4a1c, phase-3a2.
- Monitoring backend checkpoint b80ad55 pushed and tagged phase-3b-monitoring.

### Phase 3B dashboard — owner Windows accepted
- Local React/TypeScript/Vite operator console with overview, job and attempt inspection, worker health, filtering and paging.
- Memory-only operator session, bounded polling, stale/error states, typed API client and locked npm dependencies.
- Frontend tests and build passed in sandbox and on owner Windows. Live login, overview, job/attempt inspection, dead-letter filtering, worker health, invalid-token rejection, sign-out and API outage/recovery verified.
- Latest accepted backend evidence: 302 unit, 211 PostgreSQL integration passes (2 skips); owner frontend evidence: 11 passes, typecheck/build, audit zero reported vulnerabilities and clean diff/staging preview. Dashboard Git checkpoint pending.


### Phase 4A
- Added bounded local pre-authentication request admission and concurrency.
- Added query and upload deadlines/metadata checks, browser-origin checks and
  no-store/nosniff API response headers.
- Extended JSON log scrubbing to complete TaskForge project/operator tokens.
- Added 25 unit regressions; owner Windows 327 unit and 211 integration passes
  (2 skips), lock/sync/lint/format/diff and dashboard compatibility verified.
  Git checkpoint pending.
- No dependency or schema changes; production job routes remain disabled.


### Phase 4B
- Five PostgreSQL connection-termination fault tests for worker claim,
  finalization, recovery batches, API pooled connection and readiness.
- Documented fault matrix, shared-service safety and residual outage limits.
- No runtime code, dependency or schema change. Owner Windows: five fault
  tests, 327 unit tests and 216 integration tests passed (2 platform skips).
  Git checkpoint pending.


### Phase 4C
- Added a bounded, reproducible authenticated ASGI submission and worker
  queue-drain benchmark harness with separate disposable database, warmup,
  repeated profiles, latency percentiles, worker distribution, CPU/RSS and
  validated JSON reporting. No runtime or schema change.
- Owner Windows baseline: 15 trials, 900 verified jobs including 540 completed
  worker-drain jobs. Median submission 32.52/37.06 jobs/s (1/4 clients);
  median drain 33.37/32.96/21.84 jobs/s (1/2/4 workers).
- Owner regression: 349 unit and 216 integration passed (2 skips); lint,
  format and diff clean. Lock check and Git checkpoint pending. See benchmark
  report for methodology, raw evidence and limits.

### Phase 5A candidate
- Phase 4C checkpoint b87fda4 / phase-4c confirmed pushed by owner; lock check passed.
- Add locked non-root Python container, private Compose sandbox with migration gate,
  bounded restart policy and real HTTP smoke check. Existing native setup unchanged.
- Extend CI with dashboard tests/build and container smoke, including worker restart.
- No new runtime dependencies, schema changes, public routes or deployed cloud service.
  Docker Engine and remote CI verification pending.
