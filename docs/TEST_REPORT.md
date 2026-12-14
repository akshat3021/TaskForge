# Test report: Phase 0 closure and Phase 1A (2026-12-14)

## Environment
AI-assisted Linux sandbox, **not the owner's Windows laptop**: Linux 6.18, 1 vCPU, 3.9 GiB RAM, about 9.7 GB free before PostgreSQL was added, Python 3.12.3, uv 0.11.32, Git 2.43.0. No Docker.

PostgreSQL **17.12** was not present. It was installed into `/tmp` from conda-forge (throwaway, user space, localhost port 55432, unprivileged OS user, non-superuser application role).

## Phase 0 closure gate
- New regression tests against the old code: 14 failed (13 URL cases, 1 non-finite float case). After the fix: 50 passed.
- Lock check, locked sync, Ruff lint and format, pytest, API start with `/health/live`: passed. Lockfile unchanged at the gate.

## Phase 1A results (clean copy, empty uv cache)

| Check | Result |
|---|---|
| `uv lock --check`, `uv sync --locked` | Passed |
| `ruff check`, `ruff format --check` | Passed |
| Unit tests: `pytest -q` | 59 passed |
| Integration tests: `pytest -q tests/integration` | 50 passed (also three consecutive earlier runs) |
| `alembic upgrade head` on a new empty database, `alembic check` | At `0001`; no differences |
| Downgrade to empty and re-upgrade | Passed (integration test) |
| Models vs migration: columns, constraints, indexes from PostgreSQL catalogs | Identical (integration test) |

Readiness with a running API: 200 with the database up; 503 after PostgreSQL was stopped while liveness stayed 200; 200 after restart. No application connections after shutdown; no password in the log.

## Safety and review checks
- Integration suite refused: no test URL; test URL equal to the application database; unmarked database.
- `alembic downgrade base` on the unmarked development database was refused.
- Weakening one CHECK in the migration made two integration tests fail.
- Wrong database password: not present in Alembic's error output.
- Finding: PostgreSQL error detail does include row values (confirmed with a marker payload).
- `pip-audit`: no known vulnerabilities (advisory data only). New packages are 28+ days old, hashed, from PyPI. No previously locked version changed.
- Windows x86-64 wheels, including `psycopg-binary`, install with `--require-hashes`. **No code executed on Windows.**
- `actionlint`: passed. Remote GitHub Actions: **NOT RUN**. Docker Compose containers: **NOT RUN**.

## Failure found during development
The first integration run had one failure caused by a test helper's parameter name collision; fixed in the helper.
