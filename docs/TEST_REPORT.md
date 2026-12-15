# Test report

## Owner-reported verification (Phase 1A baseline, not run by the implementer)
Windows 10 build 19045, Python 3.12.10, PostgreSQL 17.12, commit `5dc6b8d`: lock check, Ruff lint and format passed; 59 unit tests (51.93 s) and 50 integration tests (11.20 s) passed; migration at `0001 (head)`; `alembic check` clean; development project created; liveness verified. Live readiness and remote CI results have not been supplied.

## Phase 1B (2026-12-15), implementer's Linux sandbox
Python 3.12.3, uv 0.11.32, PostgreSQL 17.12 (throwaway, localhost). **Nothing here ran on Windows.**

| Check | Result |
|---|---|
| Baseline before changes | 59 unit, 50 integration passed |
| `uv lock --check`, `uv sync --locked`, Ruff lint and format | Passed (final clean copy) |
| Unit tests | 144 passed |
| PostgreSQL integration tests | 71 passed |
| `alembic upgrade head` and `check` on a new database | `0001`, no differences; no schema change |

### Concurrency
- 20 threads, separate sessions, one key: 1 created, 19 replayed, one job and one event.
- 20 threads, two conflicting requests: 1 created, 9 replayed, 10 conflicts.
- 20 concurrent HTTP requests in-process: one 202, nineteen 200.
- Held uncommitted insert: the competitor blocked, then replayed after commit or created after rollback.
- Concurrency tests repeated 25 times, and the thread tests 10 more times under CPU load: all passed.

### Checks that the tests detect defects
Replacing `ON CONFLICT` with check-then-insert failed 5 tests; committing the job before its event failed 3; removing the project filter from job lookup failed 1.

### HTTP smoke test (Uvicorn, `curl`, new database)
Ready 200; submit 202; get 200; replay 200 with the same ID; conflicting request 409; list shows one QUEUED job; one `SUBMITTED` event; attempts empty. One job and one event row. With PostgreSQL stopped: submission 503 `database_unavailable`, liveness 200. No payload, password or traceback in logs.

### Defects found and fixed during this phase
- Text containing the characters `\u0000` (not a NUL) was wrongly rejected.
- A malformed `Host` header passed the local-host check, because Starlette falls back to the server address.

Both were reproduced by a failing test before the fix.

### Not run
Windows, remote GitHub Actions, Docker Compose. No performance benchmarks.
