# Benchmarks

**No queue benchmarks have been run.** There is no queue yet. This is the plan for Phase 4.

## Method
Real PostgreSQL 17; record hardware, OS, versions, settings, worker count and commit. Fresh database and fixed seed per run, warm-up excluded, at least three runs reported as median and range. Load generator and database on the same laptop compete for two cores; say so with results.

## Metrics
Submission throughput and latency (p50, p95, p99); claim latency; queue wait (`available_at` to start); completed jobs per second; duplicate executions; recovery time after a killed worker; database CPU, connections and dead tuples.

## Workloads
1. No-op-sized jobs (`math.sum`) with 1, 2 and 4 workers.
2. Fixed-duration jobs (`demo.sleep`).
3. Mixed priorities under backlog, including low-priority wait time.
4. Large backlog of future-scheduled jobs (claim index behaviour).
5. Retry storm (`demo.fail_until_attempt`).
6. Worker kill during load.
