# Phase 4C — reproducible local benchmarks

Status: owner Windows local baseline verified; Git checkpoint pending. Baseline: owner-confirmed
41f8263 (phase-4b). No runtime, database schema or dependency changes.

## Dedicated database and safety

The harness resets all **TaskForge data** before each trial, so never execute
it against a normal database. It requires a distinct loopback database named
`taskforge_bench`, exact database comment `taskforge:disposable-benchmark`,
PostgreSQL major version 17, and a separate environment variable. It rejects
the application and integration database names, uses no configured operator
credential, checks for other clients before migration, holds a session advisory
lock across the run and checks the marker again before each truncate.
Other tools that do not respect this advisory lock are not mutually excluded;
do not connect any other worker or API to the benchmark database. Existing
benchmark trial data is destroyed on the next trial; the final trial is retained
for inspection. No server-wide changes or service termination.

Create this new database once as your PostgreSQL administrator (do not
relabel an existing application database):

```sql
CREATE DATABASE taskforge_bench OWNER taskforge;
COMMENT ON DATABASE taskforge_bench IS 'taskforge:disposable-benchmark';
```

The benchmark itself upgrades only this database to the current Alembic head.
Do not change your normal .env or TASKFORGE_DATABASE_URL.

Windows Command Prompt, from repository root (replace PASSWORD locally with
the existing database role password, percent-encoded if required):

```cmd
set "TASKFORGE_BENCH_DATABASE_URL=postgresql+psycopg://taskforge:PASSWORD@127.0.0.1:5432/taskforge_bench"
uv run --locked python -m benchmarks.run --jobs 5 --repeats 1 --workers 1 2 --output benchmark-results/smoke.json
uv run --locked python -m benchmarks.run --jobs 60 --repeats 3 --concurrency 4 --workers 1 2 4 --output benchmark-results/windows-baseline.json
set "TASKFORGE_BENCH_DATABASE_URL="
```

Use a fresh result filename for every run. Close other development workloads
and unnecessary browser tabs; keep PostgreSQL running. Do not use the normal
dashboard or worker to observe this benchmark DB. Results are ignored by Git;
share the generated JSON privately with the supervisor for analysis.
Failure exits nonzero without a completed report and terminates its worker
children. If interrupted, wait until the process exits before restarting.

## Method

| Profile | What is timed | What is excluded |
|---|---|---|
| Submission, 1 and 4 concurrent clients | Authenticated POST through the actual FastAPI ASGI routes, from request start to response; elapsed wall time from first lane start to all complete | TCP, Uvicorn, TLS, network latency, app setup and GET warmup, worker execution |
| Drain, 1/2/4 separate worker processes | Equal preloaded queue, start barrier released after all workers register, real run_loop through clean process exit, including shutdown | API seeding, worker process creation/registration, final consistency queries |

Fixed workload: math.sum [10,20,30,40], expected result 100, one attempt
maximum. Real authentication and database-backed project budgets remain
enabled; benchmark-only limits are raised to 100,000/minute to measure the
engine rather than throttle configuration, with at most 8 clients and 4
workers. Normal settings are not edited. Each profile repeats three times
by default, 60 jobs per trial (900 submitted total across 15 trials; 540
execution jobs). The small smoke is 5 jobs per trial and four trials.
Worker pools retain the real worker's per-process connection limits.
The submission load generator reuses one AsyncClient with bounded concurrent
lanes (closed-loop workload). Each trial uses a separate project and key.
A GET warms auth/connection/threadpool before submission timing; this does
not eliminate cold POST SQL overhead. Workers are registered before timing.
Order is fixed, caches and OS scheduling are not controlled; repeats show
variation, not independent laboratory samples.

## Metrics and validity

- Report contains environment, Python/PostgreSQL versions, logical CPUs,
  processor string where provided, Git HEAD/dirty flag, harness hash,
  settings, individual trials and profile summaries.
- Throughput = verified jobs / timed wall seconds. P50/P95/P99 use nearest-rank
  of per-request wall latency. Raw request samples are in JSON. For 60
  samples, P99 equals max; treat it as descriptive, not a tail-SLO estimate.
- Summaries report median/min/max throughput across repeats and median
  per-trial percentile values, not a single pooled percentile.
- Drain records attempt duration from database timestamps and jobs per
  worker; startup is excluded from wall timing but shutdown is included.
  Available-to-start wait includes preloading and registration and is not
  steady-state queue latency.
- CPU seconds are for the measured coordinator/ASGI interval or each worker's
  timed interval, not total host CPU or PostgreSQL CPU. Peak RSS/working set
  is a lifetime process peak (Windows working set; Linux/macOS RSS), nullable
  on unsupported systems; not incremental RAM or aggregate simultaneous RAM.
- Verify exact IDs, QUEUED/SUCCEEDED states, attempt counts, result, no
  leftover ownership, exact expected events and STOPPED worker rows.
  Unexpected status/timeout/mismatch fails the entire run; do not publish
  partial performance results or discard slower successful trials.
- No claim of exactly-once side effects, HTTP network performance,
  peak production capacity, historical queue scaling, or disaster recovery.

For later comparison, use the same apparatus, versions and job counts.
Report actual output, percentiles and observed worker distribution, including
poor scaling if it occurs. Do not invent numeric results.

## Prior plan and deferred workload studies

The original Phase 4 plan additionally proposed fixed-duration sleep jobs,
mixed-priority backlog/fairness, large future-scheduled backlogs (claim index
behaviour), retry storms and worker kills under load. These remain separate
workloads, not represented by the math.sum baseline. Phase 4B supplies
functional fault evidence but not measured recovery time under load. Database
CPU, connection peaks and dead tuples are not instrumented by this harness.
Do not present the baseline as evidence for those deferred studies.

## Acceptance

Run the targeted benchmark unit suite, full unit and prior integration suite
on owner Windows, then smoke and full benchmark against the dedicated DB.
Review JSON integrity, timings, variations, CPU/RSS availability, and
limitations before signing off. Sandbox has no PostgreSQL server; the
benchmark is **NOT RUN** there.


## Measured owner baseline — 2026-12-21

Source: owner Windows CMD transcript and [raw report](benchmarks/windows-baseline.json)
(line endings normalized). Windows 10 build 19045, Intel64 Family 6 Model 69
Stepping 1, 2 logical CPUs, Python 3.12.10 and PostgreSQL 17.12. Run started
17:31:35 UTC and finished 17:33:30 UTC. Report Git HEAD is the accepted
Phase 4B commit 41f8263 with dirty worktree (uncommitted Phase 4C candidate).
The reported harness SHA-256 matches the checkpoint source bytes.
No network or production workload was tested.

Smoke (5 jobs per trial, one repeat): submission 7.66/15.30 jobs/s for
1/4 clients; drain 3.80/8.80 jobs/s for 1/2 workers. All four trials verified.

Full baseline (60 jobs per trial, 3 repeats):

| Profile | Median jobs/s | Minimum | Maximum | Median trial P50 ms | P95 ms | P99 ms |
|---|---:|---:|---:|---:|---:|---:|
| Submit, 1 client | 32.520 | 15.740 | 36.688 | 25.686 | 44.128 | 104.221 |
| Submit, 4 clients | 37.058 | 33.407 | 39.439 | 82.961 | 253.278 | 651.673 |
| Drain, 1 worker | 33.366 | 28.363 | 38.558 | — | — | — |
| Drain, 2 workers | 32.963 | 25.750 | 47.706 | — | — | — |
| Drain, 4 workers | 21.838 | 20.603 | 34.577 | — | — | — |

All 15 trials verified 60 jobs (900 submitted, including 540 completed
drain jobs). Every drain trial's worker distribution totals 60; every
worker participated. Two-worker splits were 30/30 or 29/31; four-worker
counts ranged from 14 to 16 each. All reported throughput values agree
with verified count divided by timed wall duration. Across the full
baseline the API process peak working set was 87.39–92.20 MiB and
individual worker peaks were 84.38–85.35 MiB. These are lifetime
per-process peaks, not simultaneous aggregate memory or PostgreSQL RAM.

Four submission clients delivered 1.14x median throughput with higher
latency. Two and four workers delivered 0.99x and 0.65x single-worker
median drain throughput. The fastest individual drain trial was 47.71
jobs/s, not sustained throughput. Resource contention on this two-logical-CPU
host is plausible, not proven; database/host CPU, I/O and lock wait profiles
were not measured. The large spread over just three repeats prevents
strong scaling conclusions. One worker is a reasonable local default for
this workload; larger machines and longer/mixed workloads need separate tests.
P99 is the sample maximum here; the percentages above are not latency SLOs.

Owner regression: 22 targeted benchmark tests passed; 349 unit and 216
integration tests passed, two platform skips. Ruff lint and formatting
(96 files) and diff checks passed. Owner lock recheck and Git checkpoint
remain pending. Sandbox results are separate; PostgreSQL was not run there.
Deferred studies above remain unverified.
