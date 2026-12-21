# Test report

## Phase 5A candidate — sandbox (2026-12-21)

Owner confirmed Phase 4C b87fda4 and phase-4c pushed, clean main and
lock check passed (35 packages). Candidate based on matching saved archive.

| Check | Result |
|---|---|
| uv lock --check | Passed (35 packages) |
| Ruff lint and format | Passed (99 Python files) |
| Full unit suite | 357 passed in 16.28 s (8 new guard tests) |
| Integration collection | 218 collected |
| Static YAML parse / migration gate / no host ports | Passed |
| Full PostgreSQL integration | NOT RUN: no PostgreSQL server in sandbox |
| Container build, Compose startup, live smoke and restart | NOT RUN: no Docker Engine in sandbox |
| Dashboard install and tests/build | NOT RUN: offline npm cache lacks locked Vite archive |
| Remote GitHub Actions | Pending owner push and evidence |

No application logic, dependency lock or migration changes. Real smoke
uses authenticated HTTP inside the API container, separate worker, dedicated
PostgreSQL and credential revocation; fixture guard refuses non-sandbox
configuration. No public deployment or production readiness claimed.
See docs/DEPLOYMENT.md for acceptance commands and limitations.

## Phase 4C — owner Windows verification (2026-12-21)

| Check | Result |
|---|---|
| Benchmark unit suite | 22 passed in 4.09 s |
| Full unit | 349 passed in 55.93 s |
| Full integration | 216 passed, 2 skipped in 241.69 s |
| Ruff lint and format | Passed (96 files) |
| Git diff whitespace | Passed |
| Benchmark smoke | 4 trials, 5 verified jobs each |
| Full baseline | 15 trials, 60 verified jobs each |
| Owner lock check | Not supplied for Phase 4C; run before commit |

Total 565 backend automated passes (targeted suite included in unit total),
2 platform skips, no failures. Owner-created dedicated database with exact
disposable marker. Raw report, environment, source hash, measured results,
resource and workload limitations: [BENCHMARKS.md](BENCHMARKS.md).
Owner Git checkpoint pending. No runtime, migration or dependency changes.

## Phase 4C candidate — sandbox (2026-12-21)

Baseline owner-confirmed 41f8263, tag phase-4b, clean main. Final owner
Phase 4B lock/lint/format passed (92 files). New harness only; no runtime,
frontend, schema or dependency changes. Locked sync, lock check, Ruff lint
and format (96 Python files), 349 unit tests (22 new) passed. Integration
collection: 218 tests. Missing benchmark URL refused with nonzero exit and
no output report. No local PostgreSQL server: actual smoke, full benchmark
and full integration execution NOT RUN here. Measured owner results pending.
See docs/BENCHMARKS.md for methods and deferred workload studies.

## Phase 4B — owner Windows verification (2026-12-21)

Owner terminal evidence, Windows Python 3.12.10, pytest 9.2.0, baseline
6e07fcd (phase-4a). Disposable PostgreSQL migrations downgraded to base
and upgraded to 0002 before the targeted suite.

| Check | Result |
|---|---|
| Five real connection-loss tests | 5 passed in 19.04 s |
| Full integration suite | 216 passed, 2 skipped in 294.03 s |
| Full unit suite | 327 passed in 87.96 s |
| git diff --check | Passed |
| Owner lock/lint/format | Output not supplied; run before checkpoint |

Claim outcome unknown was logged after forced disconnect; subsequent attempt
started and finished. Finalization rollback/fencing and interrupted recovery
batch assertions passed. Idle pool reconnect returned readiness 200, created
a job (202) and replayed it (200). Mid-request termination yielded readiness
503, liveness 200, then readiness 200. All five fault tests are included in
the 216 integration passes. Total 543 backend passes, no failures and two
expected Windows skips. These are functional test results, not latency or
throughput benchmarks. Full-server outage, failover, remote CI and Docker
not verified. No application code changed; documentation checkpoint pending.


## Phase 4B candidate — sandbox (2026-12-21)

Baseline: owner-confirmed Phase 4A 6e07fcd, tag phase-4a, clean main.
Locked sync and lock check passed, Ruff lint and format passed (91 Python files).
Linux/Python 3.12.16: 327 unit tests passed in 15.40 s. Full integration
collection: 218 tests, including five new cases in test_faults.py.
No PostgreSQL server installed, so real PostgreSQL execution NOT RUN.
Expected Windows count after verification: 216 integration passes, 2 skips.
No new frontend or runtime code. No full PostgreSQL service outage or
benchmark claimed. See docs/FAULT_SIMULATION.md.


## Phase 4A — owner Windows acceptance (2026-12-21)

Source baseline: a46bc30; Phase 4A patch applied cleanly from repository root.
Owner CMD output: Windows, Python 3.12.10, pytest 9.2.0.

| Check | Observed result |
|---|---|
| Lock / sync | Passed (35 resolved, 34 checked) |
| Ruff lint / format | Passed, 90 files formatted |
| Security boundary targeted unit | 23 passed in 12.93 s |
| Logging targeted unit | 16 passed in 1.80 s |
| Full unit | 327 passed in 46.07 s |
| Full disposable PostgreSQL integration | 211 passed, 2 skipped in 225.82 s |
| Git apply / diff whitespace | Passed |
| Dashboard overview, jobs, attempts, worker health | Screenshots show functioning live data |
| Remaining polling/authentication smoke | Owner confirmed both checks passed |

Total backend passes: 538, two skips, no failures. Targeted suites are subsets
of the full unit suite and are not added again. Screenshots show 13 jobs
(12 succeeded, one dead-letter), one successful attempt at 534 ms, newly
registered security-verification-worker ONLINE/ACTIVE with heartbeat age
4.3 s, and 10-second polling enabled. Owner confirmed remaining checks in chat;
no separate screenshots provided for sign-out/rejected token or timestamp
change. No fresh Windows frontend build/audit run required for unchanged
dashboard; prior 11 frontend passes remain Phase 3B evidence. No benchmarks,
public deployment, remote CI, or Docker results claimed. Phase 4A accepted
for local use; Git checkpoint pending.


## Phase 4A candidate — sandbox (2026-12-21)

Python 3.12.16, Linux, uv 0.13.15. Baseline 302 unit passes; new full
unit suite **327 passed in 15.89 s** (25 new). Ruff lint and format passed
(89 files); locked sync passed; uv audit --locked reported no known
vulnerabilities or adverse project statuses in 34 packages. Audit is not a
security guarantee. Prior export had three formatting discrepancies in
monitoring files; normalized to pinned Ruff before constructing the patch
against the owner's previously formatted baseline. No logic changes there.
No PostgreSQL server in this sandbox, so integration and Windows dashboard
smoke were NOT RUN for 4A. See SECURITY_REVIEW.md.

## Phase 3B dashboard — owner Windows acceptance (2026-12-21)

Owner output and screenshots; the sandbox did not independently reproduce
the Windows run. No application code changed for this checkpoint.

| Check | Observed result |
|---|---|
| npm test | 11 passed, no failures or skips |
| npm run typecheck | Passed |
| npm run build | Passed in 3.36 s, Vite 7.3.8 |
| npm audit | 0 vulnerabilities reported |
| Live login and overview | Passed; actual backend data returned |
| Jobs and attempts | Passed; recorded successful attempt displayed (63 ms) |
| Dead-letter filter | Exactly one result, demo.permanent_failure |
| Workers | Live dashboard-worker-1 online with heartbeat age 356 ms, historical offline/stopped rows |
| Sign-out and rejected operator token | Login screen returned; invalid credential rejected |
| API outage/recovery | Monitoring request failed displayed; restored live overview after restart |
| git diff --check / git add --dry-run . | Passed / 20 intended files, no generated artifacts or .env listed |

Snapshot: 13 jobs (12 succeeded and one dead-letter), 12 worker records
(one online, five offline, six stopped), 100% success in the trailing 24-hour
window (one terminal job). These are functional observations, not benchmarks.
Totals across latest accepted suites: 302 Python unit, 211 integration,
11 frontend passes = 524; two platform-specific skips. Not a fresh combined run.

Not independently demonstrated in screenshots: valid/invalid project filter,
multi-page navigation, worker health filter result, live active assignment/lease
display, narrow screen rendering, reload-cleared token, continuous heartbeat
changes and empty-window display. API/backend and frontend helper tests cover
some contracts; no claim of exhaustive browser coverage. Remote CI, Docker,
public deployment and production security not verified.


## Phase 3B dashboard candidate — sandbox, 2026-12-21

Baseline: owner Git output confirms b80ad55 / phase-3b-monitoring, clean
main and origin/main. Implementation uses the synchronized checkpoint export;
private remote commit not independently checked. No Python or schema changes.

| Check | Result |
|---|---|
| Node/npm | 24.24.0 / 11.21.3 (Linux sandbox) |
| npm ci (lockfile, clean install) | Passed including offline reinstall |
| npm test | 11 passed (client request/response validation and display helpers) |
| TypeScript check plus Vite production build | Passed |
| Bundle size | JS 211.30 kB (66.51 kB gzip); CSS 8.48 kB (2.55 kB gzip); not a throughput measurement |
| npm audit | Initial Vite 7.2.6 flagged critical; repinned Vite 7.3.8, zero known vulnerabilities reported |
| Built preview HTTP smoke | Passed: index served; synthetic monitoring request forwarded to loopback API stub with expected Host and Bearer header |
| Bundle credential-pattern scan | No full operator-token pattern or Psycopg URL found in the generated assets |
| Browser smoke | NOT RUN: Chromium launcher missing executable |
| Live PostgreSQL-backed UI / Windows / remote CI | NOT RUN; owner acceptance required |

Client tests use synthetic responses: they verify local read paths, request
headers, validation, cancellation, safe errors, response shape and formatting.
They do not replace tests against the actual API or browser interactions.
Python suite unchanged and not rerun for this source-only frontend addition;
last accepted owner backend evidence is below. No production deployment or
benchmark claimed.


## Phase 3B monitoring backend — owner Windows verification (2026-12-21)

Baseline owner Git a5f4a1c, phase-3a2 (282 unit, 205 integration passes and 2 skips). Python compilation, lock check offline and diff whitespace passed. Locked sync blocked by unavailable uvicorn 0.55.0 wheel; Implementer Ruff, pytest and live API NOT RUN here. No migration or dependency changes. Owner Windows evidence:

| Check | Observed result |
|---|---|
| Initial targeted integration | 6 setup errors, PostgreSQL connection timeout |
| Full PostgreSQL integration | 211 passed, 2 skipped, 286.54 s |
| Full unit | 302 passed, 47.66 s |
| Lock check | 35 packages, 3 ms |
| Ruff lint | All checks passed |
| Ruff format | 87 files already formatted |
| Diff whitespace | Passed |
| Total full-suite passes | 513 |

Initial connection timeout cause unresolved; the subsequent full run passed without a source correction. Targeted monitoring cases are included in the full integration total.

Live operator API verification: 2026-12-21 13:48:47 UTC snapshot: 1 queued/due, 0 running, 0 retry-wait, 11 succeeded, 1 dead-letter, 0 scheduled or expired-running; 0 online, 5 offline, 6 stopped. No applicable 24-hour completion or duration observations, so averages are null. Worker listing returned 11 records; jobs listing returned 5 records and has_more true. No raw payloads, results or error messages were returned by the job metadata list. Manual attempt-history request not reported; integration tests cover it. No token values are recorded. No benchmarks, remote CI or Docker execution claimed. Dashboard not yet implemented; Git checkpoint pending.

## Phase 3A.2 — owner Windows verification (2026-12-21)

Baseline owner checkpoint: ef71569, phase-3a1 (274 unit, 195 integration passed, two POSIX skips). Python compilation, offline lock check and patch whitespace passed. Locked sync is blocked by the missing cached psycopg 3.3.9 wheel; Implementer Ruff, pytest and migration execution NOT RUN; owner Windows verification follows. Remote CI remains NOT RUN. Eight new unit cases and ten new PostgreSQL integration cases cover configuration, quota states, concurrency, tenant separation, rate-window reset, shared keys/instances and additive migration. Windows owner output confirms expected totals: 282 unit and 207 integration collected (205 passes, two expected platform skips).

| Check | Owner Windows result |
|---|---|
| Initial targeted integration | 9 setup errors; test URL not set, tests not run |
| Targeted integration after setting URL | 9 passed, 6.56 s |
| Complete PostgreSQL integration | 205 passed, 2 skipped, 208.58 s |
| Complete unit | 282 passed, 61.29 s |
| Lock check | 35 packages, 109 ms |
| Ruff lint | All checks passed |
| Ruff format | 83 files formatted |
| Development schema | 0002 (head) |
| Alembic check | No new upgrade operations detected |
| Diff whitespace | Passed |
| Total full-suite passes | 487 (targeted tests not double-counted) |

Python 3.12.10, native Windows; runtime evidence supplied by owner, not independently executed by implementer. Targeted tests confirm quota replay/conflict semantics, active and terminal capacity states, concurrent job and request admissions and shared limits across keys/API instances. No manual API smoke result, performance benchmark, remote CI run or Docker run claimed. Owner subsequently confirmed a5f4a1c and phase-3a2 pushed.


## Phase 3A.1 — owner Windows verification (2026-12-21)

**Owner, Windows 10, Phase 3A.1 (2026-12-21):** Python 3.12.10, PostgreSQL integration against the disposable database. Ruff lint passed; initial format check identified one line wrapping correction in `taskforge/api/jobs.py` (no logic change). Targeted authentication unit: 18 passed (19.73 s); full unit: 274 passed (76.69 s); targeted PostgreSQL: 7 passed (44.93 s); full integration: 195 passed, 2 POSIX skips (260.86 s). Total 469 passes. Diff whitespace passed. Live CLI-created project/key authorized `math.sum` submission and detail retrieval (same job, QUEUED); CLI revocation returned Revoked and subsequent authenticated list returned 401. Manual missing-key and readiness response outputs were not supplied; missing-key denial is covered by unit tests. Final Ruff format output was not supplied; owner subsequently confirmed ef71569 and tag phase-3a1 pushed. Remote CI and Docker are unverified.

| Check | Observed result |
|---|---|
| Authentication unit | 18 passed, 19.73 s |
| Full unit | 274 passed, 76.69 s |
| Authentication integration | 7 passed, 44.93 s |
| Full PostgreSQL integration | 195 passed, 2 skipped, 260.86 s |
| Total | 469 passed, 2 POSIX skips |
| Live submission and retrieval | Same queued job returned |
| Revocation | Revoked; subsequent request 401 |

The counts are functional test evidence, not throughput benchmarks. No job execution was asserted by this particular authentication smoke test. The original implementation sandbox record below is retained.

## Phase 3A.1 — project authentication (2026-12-20)

Baseline: owner checkpoint `8785a11`, tag `phase-2c2` (screenshot). Built from the matching saved checkpoint archive, not a private repository clone.

| Check | Result |
|---|---|
| Python compilation | Passed |
| Offline lock check | Passed (35 packages) |
| Diff whitespace | Passed |
| Locked sync | Blocked: required wheels unavailable offline |
| Ruff / pytest / PostgreSQL | NOT RUN |
| Windows / CI / Docker | NOT RUN |

Added 18 isolated unit cases (all job routes, header parsing, default denial, OpenAPI and access-mode boundary) and 7 real-PostgreSQL cases (digest-only storage, expiry, revocation, tenant isolation, idempotency scope, CLI lifecycle, project override rejection and database failure). Expected totals, **not measured**: 274 unit tests, 197 integration collected (195 pass and two POSIX skips expected on Windows). The original local API regression tests opt into trusted mode; their assertions remain unchanged. Run both targeted modules and the complete suites. Verify a real credential issuance/request/revocation flow without displaying its secret. No public exposure yet.


## Phase 2C.2 checkpoint — owner Windows verification (2026-12-20)

Owner-reported Windows 10 build 19045, Python 3.12.10, PostgreSQL 17.12. The following results are from the owner's machine, not independently reproduced in the implementation sandbox.

| Check | Result |
|---|---|
| Ruff lint / format / diff whitespace | Passed; 74 Python files formatted |
| Initial watchdog module | 4 passed, 1 failed (child package import) |
| Corrected watchdog module | **5 passed**, 2.47 s |
| Full unit suite | **256 passed**, 98.54 s |
| Targeted integration watchdog/deadline cases | **3 passed**, 38 deselected, 44.29 s |
| Full integration suite | **188 passed, 2 skipped**, 211.82 s |
| Total final automated passes | **444**, 2 expected POSIX-signal skips |

The initial failure was a test-harness import error: the child process ran from the isolated temporary working directory and could not import `taskforge`. The incremental subprocess-import fix explicitly passes the repository root to the child and inserts it into its import path. No worker behavior, timeout or assertion was weakened.

The three targeted integration cases passed:
- `test_cooperative_deadline_discards_result_and_recovery_closes_attempt`
- `test_watchdog_kills_hung_worker_and_another_worker_recovers[1]`
- `test_watchdog_kills_hung_worker_and_another_worker_recovers[2]`

The cases exercise cooperative cancellation, hard exit (124) of an uncooperative worker, and recovery with and without attempts remaining on real PostgreSQL. Additional manual crash testing is not claimed; the Phase 2C.1 manual evidence remains below. Phase 2C.2 is accepted on this evidence. The previously observed intermittent short-lease failure remains a known unresolved issue. Remote CI, Docker and independent sandbox locked-runtime execution remain unverified.


## Phase 2C.2 — execution watchdog implementation (2026-12-20)

Baseline: owner checkpoint `826285d`, tag `phase-2c1` (screenshot); implementation uses the saved checkpoint archive, not a private GitHub clone.

| Check | Result |
|---|---|
| Standalone Python watchdog smoke checks | Passed: 30 early disarms, cooperative cancellation, exception cleanup, three actual child exits (124) |
| Python compilation / offline lock check / diff whitespace | Passed |
| Locked sync | Blocked: dependency cache incomplete and network restricted |
| Ruff / pytest | NOT RUN: locked tools unavailable |
| PostgreSQL integration, Windows, CI, Docker | NOT RUN |

Added five watchdog unit tests, two invalid grace setting cases, and three real PostgreSQL integration cases: cancellation independent of the control thread, uncooperative worker hard exit with retry, and uncooperative worker hard exit with exhausted budget. Existing cleanup regression now also checks watchdog thread termination. The fault-injected handler exists only in test child processes and is not publicly submitted. Expected totals are 256 unit and 190 integration collected (188 pass and two POSIX skips on Windows); these are not measured results. Run targeted watchdog tests, then all suites. Do not accept until actual Windows verification.

The handler-only watchdog cannot bound a permanently frozen process or GIL, or a database claim/finalization stall; deployment restart policy is deferred. The previously observed intermittent short-lease failure remains unresolved.

## Phase 2C.1 checkpoint — owner Windows verification (2026-12-20)

Owner-reported Windows 10, Python 3.12.10, PostgreSQL 17.12. The source was changed only for Ruff formatting and a shortened comment after the initial patch; no application logic or test assertions changed.

| Check | Result |
|---|---|
| Ruff lint / format / diff whitespace | Passed; 72 Python files formatted |
| Unit suite | **249 passed**, 76.04 s |
| Initial full integration suite | 184 passed, 1 failed, 2 skipped, 243.81 s |
| Targeted renewable-lease test reruns | 3/3 passed, 6.96 / 4.69 / 4.91 s |
| Final full integration suite | **185 passed, 2 skipped**, 175.52 s |
| Total final automated passes | **434**, 2 expected POSIX skips |
| Live forced worker crash and retry | Passed, evidence below |

The initial failure was `test_a_handler_longer_than_the_lease_finishes_because_the_control_thread_renews`: a 3.5 s sleep with a 2 s renewable lease remained RUNNING after the worker logged ownership lost; outcome discarded. The isolated test passed three times and the complete suite passed on rerun with INFO logging. No timing setting, assertion or fencing rule was changed. Root cause remains unresolved; scheduling or DB latency are possibilities, not established facts. The earlier Phase 2B live ownership loss is also recorded below.

### Live recovery

Two preliminary manual submissions finished normally on the first attempt; neither established crash recovery. For the successful trial, the owner submitted a new `demo.sleep` job (30 s, maximum 2 attempts), polled until RUNNING, and forcibly terminated the victim process tree. The API showed RUNNING, attempt count 1, no result immediately afterward. No database edits or resubmission were needed.

Job ID: `caf024d2-83c1-4a46-b6a5-4bf85eddc511`.

| Attempt | Worker instance | Started UTC | Finished UTC | Outcome |
|---|---|---|---|---|
| 1 | a31cc879-af69-42ff-8614-92d7585deb4f | 10:29:16.165228 | 10:30:11.898451 | LEASE_EXPIRED |
| 2 | ee830b77-4fbc-4033-aeab-3b12c6daf101 | 10:30:13.457701 | 10:30:43.515756 | SUCCEEDED |

API events in order: SUBMITTED, CLAIMED, RETRY_SCHEDULED (reason lease_expired, delay 1.118 s), CLAIMED, SUCCEEDED. Attempt 1's recorded duration was 55.733 s (claim to recovery, **not** measured handler runtime or recovery latency after expiry). Attempt 2 lasted 30.058 s. Distinct worker IDs confirm reassignment. This is a functional smoke test, not a benchmark or exactly-once guarantee.

The supervisor verified the documentation patch against the saved Phase 2C.1 implementation snapshot. Independent Linux runtime, remote CI and Docker have not been verified for 2C.1. Watchdog execution is the next phase.

## Phase 2C.1 — original sandbox implementation checks (2026-12-20)

Baseline: owner's pushed `4b70162` / tag `phase-2b` (reported and shown in screenshot); the implementation uses the matching checkpoint export, not a private GitHub clone. Previous Windows verification is below.

| Check | Result |
|---|---|
| Lock check (offline) | Passed: 35 packages |
| Python 3.12 compilation of application and tests | Passed |
| Git diff whitespace | Passed |
| Locked sync | Blocked: required wheels absent from cache; network restricted |
| Ruff lint / format | NOT RUN: locked tooling unavailable |
| Unit suite | NOT RUN |
| PostgreSQL 17 integration suite | NOT RUN: database server and runtime dependencies unavailable |
| Windows / CI / Docker / live recovery | NOT RUN |

New integration scenarios (nine collected cases) cover recovery/retry and stale-token fencing, deadline and lease expiry with exhausted budget, health independence, bounded concurrent recovery, locked-row skipping, inconsistent history, startup recovery and event failure rollback. A new isolated unit case covers database failure/backoff before claiming. The previous process-crash test now expects the survivor to recover the expired attempt, not preserve it indefinitely. Expected totals if all pass: 249 unit, 187 integration collected (185 passing and two POSIX skips on Windows). These are expectations, not measured results.

Run the targeted recovery module first, then all tests against the marked disposable PostgreSQL 17 database. Check a live abandoned job in the development database with a normal worker process, not `--once`. Verify history and the final state; stop the worker before committing. Watchdog and hard-termination tests belong to 2C.2.

## Phase 2B checkpoint — owner Windows verification (2026-12-20)

Owner-reported Windows 10 build 19045 runs. The supervisor reviewed the patches and exercised isolated control-flow simulations, not a full local PostgreSQL suite.

| Check | Result |
|---|---|
| Lock check / locked sync | Passed (35 resolved packages) |
| Ruff lint / format / diff whitespace | Passed; 70 Python files formatted |
| Unit suite | **248 passed**, 44.48 s |
| Final PostgreSQL integration suite | **176 passed, 2 skipped**, 124.99 s |
| Total | **424 passed**; 2 expected POSIX-signal skips |

Two integration tests exposed fragile timing assumptions on Windows. A fake monotonic clock replaced the one-nanosecond heartbeat interval in the shutdown-before-claim test (targeted rerun: 1 passed, 37 deselected, 43.90 s). The crash test had compared a lease captured while the victim was alive with one after its death; it now captures the baseline after termination/OFFLINE, proves a second worker keeps heartbeating and compares every job column (targeted rerun: 1 passed, 37 deselected, 20.23 s). Deterministic worker-health tests still cover valid and expired assignments. Both patches touch tests only; the final full integration run passed.

### Manual smoke test
- Uvicorn started locally; the readiness endpoint returned HTTP 200 with status ready, worker registration and the monitoring API worked, and job submission returned HTTP 202.
- Initial 30 s sleep: after an initial recoverable database startup error, the worker logged lease unconfirmed and ownership lost; result discarded. The monitoring API listed the worker STOPPED with its current job lease invalid; the later job GET showed RUNNING, attempt count 1, no result. The cause of the unconfirmed lease was not established. Recovery is not yet implemented.
- Retest: a 15 s sleep logged attempt started at 08:45:11.563258 UTC and attempt finished, outcome succeeded at 08:45:26.656472 UTC (~15.09 s); the worker returned to the prompt. No ownership loss was logged on this attempt. A further submission was accepted as QUEUED, not verified to completion.
- This is partial manual shutdown evidence, not a verified signal/exit-code trace. The exact Ctrl+C keypress count and the retest worker's persisted STOPPED state/exit code were not captured; double-signal cancellation and longer local runs remain to verify.

Accepted for the Phase 2B checkpoint. The initial abandoned attempt and lease-confirmation scenario carry forward to Phase 2C; no exactly-once or production-readiness claims. Remote CI, Docker and benchmarks remain unverified.

---

## Phase 2B review fixes (2026-12-17), implementer's Linux sandbox
Python 3.12.3, uv 0.11.32, PostgreSQL 17.12 (throwaway, localhost). **Nothing here ran on Windows, and the supervisor could not run the suites; these are the implementer's own results.**

| Check | Result |
|---|---|
| Baseline (the delivered Phase 2B snapshot) | 242 unit, 164 integration passed |
| `uv lock --check`, Ruff lint and format | Passed; no dependency, schema or migration change |
| Unit tests | **248 passed** (6 new) |
| PostgreSQL integration tests | **178 passed** (14 new), about 60 s |
| Repeats | The supervision, worker and health tests (100 tests) three more times: all passed; once more, complete, under 3 CPU-bound processes (89 s): passed |
| Live smoke test (default timings, Uvicorn and worker processes) | The same ten-step scenario as for Phase 2B reran with the same results |

**Expected on Windows:** 248 unit; integration 176 passed and 2 skipped (the two POSIX-signal tests). Before these corrections: 242 unit and 162 passed, 2 skipped.

### Regression evidence
The 20 tests that cover the four findings were run against the **previous Phase 2B source** with only the tests updated: **13 failed**, 7 passed.

| Finding | Failed against the unfixed code | Passed either way |
|---|---|---|
| TF-009 shutdown versus claim | shutdown during the heartbeat still claims; `--once` still claims after a signal following registration | a claim already in flight is run and recorded (guard) |
| TF-010 DRAINING retry | a failed update is never retried (unit: bounded retry, persistent failure; integration: transient and persistent) | |
| TF-011 snapshot | a commit between the clock read and the worker read gives a mixed observation; the listing is not a read-only snapshot; equal-lease assignments are not ordered by job ID | which assignment is chosen when leases differ (4 cases; already correct) |
| TF-012 ownership bounds | a late renewal acknowledgement is trusted and renewed again; the first renewal waits the full interval; a late claim acknowledgement still runs the handler; the first outage backoff exceeds a short heartbeat interval | a claim inside its window runs (guard); tolerating failures inside the window and distrusting them beyond it (guard) |

The tests use a controllable monotonic clock (`fake_clock`) for timing decisions, and controlled commits between statements for the snapshot. Remaining real-time pauses (a few hundred milliseconds) only let the loop run so a test can assert that *nothing further happened*; a slow machine can make such a check weaker, never fail it. No new test depends on a socket failing quickly.

### What the new tests cover
- **TF-009:** shutdown during the heartbeat (stop observed after it, before the claim); shutdown after registration on the `--once` path through the real CLI (exit 0, worker STOPPED, job untouched); a claim in flight when the signal arrives completes and a second queued job is not claimed.
- **TF-010:** shutdown during execution, first updates fail, then succeed: `DRAINING` is persisted while the task still runs, heartbeats continue, the task finishes, a clean shutdown records STOPPED, and attempts stop after success; under persistent failure the retries stay at the heartbeat interval, renewals and heartbeats carry on, the task completes, and the row is not claimed STOPPED until the database is available.
- **TF-011:** a heartbeat committed after the clock read and a job finished after the workers were read are both invisible to the listing (no negative age; health, heartbeat and assignment agree); the listing transaction is repeatable-read and read-only, rejects writes, and the pooled connection returns to read committed afterwards; several RUNNING rows resolve to the unexpired one, else the most recently expired, ties to the greater job ID.
- **TF-012:** a claim acknowledged 100 s late runs nothing and starts no thread; a 5 s delay inside the window runs normally; a renewal acknowledged late is not trusted and not repeated; the first renewal comes early when most of the window is gone; renewal failures are tolerated inside the window and distrusted beyond it with no further renewals.

### Defects found while doing this
- Two of my new integration tests initially used the module's default 5 s heartbeat, so the bounded retry never came due within a 3 s task; the tests now set the 0.2 s interval they assume. (The fix was not at fault.)
- A repeat run under CPU load first hit my own 80 s timeout before completing; it was rerun with enough time and completed.

### Not run
Windows, remote GitHub Actions, Docker Compose. No benchmarks.

---

## Owner-reported verification (Phase 2A at `dee6b40`, Windows; not run by the implementer)
Windows 10 build 19045, Python 3.12.10, PostgreSQL 17.12. Lock check passed (35 packages); Ruff lint passed; format passed (65 files); worker unit module 22 passed (9.64 s); full unit suite **212 passed (219.78 s)**; integration **129 passed, 1 skipped (93.01 s)** (the skip is the POSIX SIGTERM test); 341 passing in total; commit and push succeeded.

Live results: `math.sum` [10, 20, 30, 40] reached SUCCEEDED with result 100, one attempt, 63 ms, events SUBMITTED, CLAIMED and SUCCEEDED. A retryable job (succeed on attempt 3) recorded RETRYABLE_ERROR twice and SUCCEEDED once, with two distinct worker IDs, delays of 1.998 s and 2.952 s and seven lifecycle events. A permanent failure reached DEAD_LETTER after one attempt (PERMANENT_ERROR, DEAD_LETTERED event). A 30 s `demo.sleep` finished after about 30.10 s with exit code 0. Readiness returned 200 and `{"status":"ready"}`. These are not benchmarks.

Not observed: the Ctrl+C keypress and final persisted worker state, remote GitHub Actions, Docker, forced cancellation on Windows, a manual HTTP 200 idempotent replay.

**Supervisor's correction.** The original startup-backoff test assumed several real socket failures within 2.5 s, which failed repeatedly on Windows because connection failures consume time. The supervisor replaced it with deterministic backoff verification and a separate unavailable-database test (tests only, no production change).

## Phase 2B (2026-12-16), implementer's Linux sandbox
Python 3.12.3, uv 0.11.32, PostgreSQL 17.12 (throwaway, localhost). **Nothing here ran on Windows.**

| Check | Result |
|---|---|
| Baseline (corrected Phase 2A plus the Windows fix, applied once) | 212 unit, 130 integration passed |
| `uv lock --check`, Ruff lint and format | Passed; no dependency or migration change |
| Unit tests | **242 passed** (30 new) |
| PostgreSQL integration tests | **164 passed** (34 new), 60 s |
| Repeats | 2 further full integration runs (164 each); the supervision, worker and health tests 3 times under 3 CPU-bound processes (79 each): all passed |

**Expected on Windows:** 242 unit; integration 162 passed and 2 skipped (the SIGTERM drain test and the idle-worker signal test).

### What the new tests cover
- Heartbeats advance for an idle worker, a busy worker (3 s handler) and a draining worker, and stop when it is STOPPED; a late heartbeat neither revives nor touches a STOPPED worker.
- At most one control thread and two connections at any time, across several jobs; pools empty afterwards.
- Health matrix (ACTIVE and DRAINING fresh or stale, STOPPED at any age); exact boundary (just under the threshold is ONLINE, exactly at it OFFLINE) with a fixed clock; one evaluation time per response; health returns to ONLINE when heartbeats resume.
- The API: empty list, newest-first paging with identical timestamps, lifecycle and health filters, job assignment with lease validity (an OFFLINE worker with a valid lease, an expired lease, none), no lease token in output, access rules, bounds, sanitized outage, OpenAPI; the running-job lookup can use its partial index.
- A stale worker's job is byte-for-byte unchanged by listing and by another healthy worker.
- Rejection reasons are told apart; a temporary renewal failure keeps ownership; an outage longer than the lease cancels the attempt without a tight retry loop; an unknown finalization outcome never re-runs the handler; shutdown during an outage is never recorded as clean.
- Real processes: a worker killed with SIGKILL while holding a job turns OFFLINE (never STOPPED) with its lease still valid and its job untouched, a healthy worker keeps heartbeating, and a restart has a new identity; a SIGTERM idle worker records STOPPED and stops heartbeating.

### Checks that the tests detect defects
Disabling each of these made tests fail: the STOPPED guard in the heartbeat, the exact `>=` boundary, the STOPPED health rule, idle heartbeats, busy heartbeats, the ownership estimate, and the post-recording rejection rule.

### Live smoke test (Uvicorn, worker processes, `curl`, default timings, fresh database)
Two workers registered and listed ONLINE. An idle worker's heartbeat advanced (04:12:03.549 to 04:12:09.086). A 12 s `demo.sleep` ran on one worker: its heartbeat advanced 04:12:13.375 to 04:12:18.390 and its lease from 04:12:43 to 04:12:48, and the result `{"slept_seconds": 12}` was persisted after one attempt. The idle worker stopped on SIGTERM (exit 0) and listed STOPPED. The busy worker was killed with `kill -9` while holding a 30 s job: it was reported OFFLINE at a heartbeat age of 15.2 s, still ACTIVE, `current_job_lease_valid: true`, the job RUNNING with one attempt. A restarted worker got a new ID and listed ONLINE beside the OFFLINE and STOPPED ones. After the lease expired (`current_job_lease_valid: false`) the job was still RUNNING with its attempt still open: nothing recovered it. All processes were cleaned up and logs held no passwords or tracebacks.

### Defects found and fixed during this phase
- The first heartbeat from the control thread waited a full interval, so a worker could look up to twice the interval stale right after claiming a job; it now beats at once. (First observed in the live run; its test initially failed for an invalid configuration rather than the defect, and was corrected and re-verified.)
- An older test asserted a log message that this phase renamed, which had made it vacuous; it now checks the current messages and was re-run against a deliberate defect.
- A smoke-test script killed the `uv run` wrapper instead of the worker process and left an orphan; discarded and rerun with direct worker PIDs.

### Not run
Windows, remote GitHub Actions, Docker Compose. No benchmarks.

---

# Earlier phases (unchanged)

## Owner-reported verification (Phase 1B, Windows; not run by the implementer)
Windows 10 build 19045, Python 3.12.10, PostgreSQL 17.12, commit `b35d11e`: Ruff lint passed; format passed (52 files); 144 unit tests passed (23.97 s); 71 integration tests passed (42.94 s), 215 in total; live Swagger and a live HTTP 409 response verified. **Not confirmed:** remote GitHub Actions, the manual 202/200 responses, the final live readiness response.

## Phase 2A review fixes (2026-12-15), implementer's Linux sandbox
Same environment as below. **Nothing here ran on Windows.**

| Check | Result |
|---|---|
| Baseline (Phase 2A export) | 208 unit, 119 integration passed |
| `uv lock --check`, Ruff lint and format | Passed; no dependency change |
| Unit tests | **211 passed** (3 new) |
| PostgreSQL integration tests | **130 passed** (11 new), ~37 s |
| Repeats | 3 consecutive full runs plus 2 runs of the worker and finish tests under 3 CPU-bound processes: all passed |

**Expected Windows result:** 211 unit; integration 129 passed and 1 skipped (the POSIX SIGTERM test). Before the new tests the baseline was 118 passed, 1 skipped. Windows signal handling is **not verified**; README.md gives the Ctrl+C procedure.

### TF-007 (clock sampled before the attempt lock)
New tests hold the attempt row lock from a second transaction, start finalization while ownership is valid, let the lease (or the fixed deadline, where the lease equals it) expire during the wait, and release the lock. Against the **unfixed** code they failed (finalization returned True); with the fix it returns False and job, attempt and events are unchanged. A test also requires the attempt to match the claim's attempt number (failed before the fix).

### TF-008 (control thread not checked)
New tests: a stalled renewal stops the worker with `ControlThreadStalled` and the second queued job is never claimed; a stall holding the job row lock blocks finalization, so the result is discarded and the job stays RUNNING; `main()` exits with status 1 and the worker row stays `ACTIVE`; renewal continues during finalization and a rejection after the commit is not reported as a loss; the control thread and both connections are released after normal and abnormal attempts. Against the **unfixed** code the stall tests hung or failed and the finalization test failed (the cleanup tests are non-regression guards and passed). Removing the settling check or the liveness check each made tests fail.

### Process-test cleanup
Child worker processes are now registered and killed and reaped when a test ends, including after a timeout. A test verifies the helper against a deliberately long-running child, and no stray processes remained after the runs.

### Defect found in my own test
A stall test disposed the connection pool while a deliberately stalled thread still held a connection, producing a `ResourceWarning` in an unrelated test. The ordering was fixed in the test; production workers exit instead.

## Phase 2A (2026-12-15), implementer's Linux sandbox
Python 3.12.3, uv 0.11.32, PostgreSQL 17.12 (throwaway, localhost). **Nothing here ran on Windows.**

| Check | Result |
|---|---|
| Baseline before changes (Phase 1B export) | 144 unit, 71 integration passed |
| `uv lock --check`, Ruff lint and format | Passed; no dependency change |
| Unit tests | **208 passed** (64 new) |
| PostgreSQL integration tests | **119 passed** (48 new), ~33 s |
| Repeated integration runs | 6 of 6 passed; 3 more of the worker, claim and finish tests under 3 CPU-bound processes passed |

### Concurrency and process evidence
- 8 workers claiming 20 jobs concurrently: each job once, none lost, 20 attempts.
- 4 workers, 100 mixed jobs (retries and permanent failures included): all reached the expected state and attempt count; no job was ever owned twice at once (tracked); 110 attempts, none left open; work shared by several workers.
- 6 concurrent finalizations of one attempt: exactly one applied.
- 2 separate worker processes and 24 jobs: all succeeded once; both processes took work; both ended `STOPPED`.
- Lease expiring while a renewal or a finalization waited for the row lock: both rejected, nothing changed.
- One healthy run without duplicates is not evidence of exactly-once execution.

### Checks that the tests detect defects
Finalizing without the row lock, ignoring the lease token, renewing past the deadline and not skipping locked rows each made tests fail.

### Live end-to-end run (Uvicorn, worker processes, `curl`, new database)
`math.sum` of [10, 20, 30, 40]: QUEUED with no worker, then SUCCEEDED with result `{"sum": 100}`; one attempt; events SUBMITTED, CLAIMED, SUCCEEDED. A delayed job stayed QUEUED until due, then succeeded. With two workers: a retryable job got a RETRY_SCHEDULED event (1.111 s delay) and succeeded on attempt 2; a permanent failure reached DEAD_LETTER. Both workers took work (7 and 6 attempts) and exited 0 on SIGTERM with state `STOPPED`. With the API stopped, a third worker processed two persisted jobs. Final state: 13 SUCCEEDED, 1 DEAD_LETTER, no open attempts, no leftover ownership. Worker logs contained no payloads, passwords or tracebacks.

### Defects found and fixed
- A worker would crash at startup: the log field `name` collides with Python's `LogRecord.name` (only at INFO level, so first tests missed it). A regression test now logs a full job at INFO.
- NUL characters in handler results were not rejected, because JSON escapes them.
- Flush failures inside COMMIT would have been reported as "outcome unknown"; flushing before COMMIT fixed it, and tests assert the exception type.
- The lease control thread could die silently, leaving a handler running without renewals; it now cancels the handler. `run_loop` no longer swallows unexpected exceptions.
- Several errors in my own tests (parameter collision, constraint-violating setup); fixed in the tests, not by weakening assertions.

### Not run
Windows, remote GitHub Actions, Docker Compose. No benchmarks.

## Release preparation review

Owner screenshot: CI #27 overall success, commit `2739a26`, 2m 49s. Individual job outcomes not supplied. Archive review: Python compilation passed; locked test suites not rerun (available uv 0.10.0 is below required 0.11.32; Docker unavailable). No new runtime code in this documentation patch.
