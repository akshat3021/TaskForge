# Test report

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
