# Phase 5A — isolated deployment rehearsal

This is a local/CI packaging and deployment gate, not a public deployment.
The production environment still disables job/monitoring routes and refuses
to run workers. No production guard has been relaxed, no cloud resources
have been provisioned, and no public ports are published.

## Design

One non-root Python image is used for the API, migration and worker processes.
It installs the existing uv lock without development dependencies in a build
stage; the final stage contains the virtual environment, application, migration
files and explicit smoke script, not uv, Node, tests, credentials or source
control metadata. There are no new application dependencies or schema changes.
The Docker build context uses an allowlist. The upstream base image tags
(Python 3.12, uv 0.11.32, PostgreSQL 17) are versioned but not digest-pinned;
capture tested digests and establish image scanning before release.

| Service | Purpose | Startup and lifecycle |
|---|---|---|
| PostgreSQL 17 | Private durable queue | Own named volume; readiness via pg_isready |
| migrate | One-shot Alembic upgrade | Wait for PostgreSQL; failure blocks API and worker startup |
| api | Authenticated sandbox API | Wait for successful migration; bind container loopback only; healthcheck checks schema readiness |
| worker | Independent execution process | Wait for successful migration; nonzero exit restart policy (up to five retries); 150 s stop grace |

The API, worker and migration containers run as UID/GID 10001 with read-only
root filesystem, tmpfs for /tmp, no Linux capabilities and no-new-privileges.
The isolated bridge has no host port mappings. No host volumes, host networking,
Docker socket or source mounts are used. PostgreSQL is reachable by service
DNS only on the Compose network; a user with Docker daemon access remains
trusted. Existing compose.yaml (optional native database) is unchanged.

The worker receives SIGTERM directly (exec-form command) and drains its
current attempt. A hard watchdog exit is nonzero and can trigger restart.
Restart is bounded and is not a substitute for lease expiry/recovery or
external operations; the worker is not declared healthy based on a process
check. Healthcheck failure alone does not restart a Docker container.
The smoke test confirms actual work is executed.

The frontend remains a separately built static application. CI verifies
locked npm install, tests, typecheck and build. No public dashboard or
reverse proxy is enabled. Native dashboard instructions remain unchanged.

## Run on GitHub Actions (recommended for this laptop)

Push the candidate commit and inspect the CI checks for that exact commit.
The existing native Windows/Linux tests and Linux PostgreSQL integration
job remain. New jobs run the dashboard checks and build/start an isolated
Docker stack on a Linux runner. The container job submits a job via real
loopback HTTP, checks missing-key rejection, idempotent replay, worker result
and attempt history, revokes the key and verifies rejection. It repeats the
smoke after a worker restart. The script creates a fresh project/key for each
run and revokes it; it never prints the key. It does not truncate any tables.
The restart check is an orderly service restart, not a forced watchdog crash.
CI removes its own throwaway volume even on failure.

A green remote run (including the container job) is required for acceptance.
If Docker build/start fails, inspect that job rather than weakening the
local-only API policy. No paid cloud service or Docker Desktop is required
for this route.

## Optional local Docker rehearsal

Requires a Docker Engine with Compose v2 and enough memory/disk to build
Linux containers. On the owner's 4 GB dual-core machine, prefer CI rather
than installing Docker. Use only the dedicated sandbox project below.
Choose a fresh hex-only password (avoid URL and Compose interpolation
characters); do not reuse application or PostgreSQL administrator credentials.

Windows CMD, from repository root:

```cmd
set "TASKFORGE_SANDBOX_DB_PASSWORD=REPLACE_WITH_FRESH_HEX_PASSWORD"
docker compose -p taskforge-phase5a -f compose.sandbox.yaml config --quiet
docker compose -p taskforge-phase5a -f compose.sandbox.yaml up -d --build --wait --wait-timeout 180
docker compose -p taskforge-phase5a -f compose.sandbox.yaml ps --all
docker compose -p taskforge-phase5a -f compose.sandbox.yaml exec -T api python -m deploy.smoke
docker compose -p taskforge-phase5a -f compose.sandbox.yaml restart worker
docker compose -p taskforge-phase5a -f compose.sandbox.yaml exec -T api python -m deploy.smoke
docker compose -p taskforge-phase5a -f compose.sandbox.yaml down
set "TASKFORGE_SANDBOX_DB_PASSWORD="
```

Do not open a browser to the container: the API is reachable only inside its
own network namespace. For diagnostics, use `docker compose ... ps --all`
and `docker compose ... logs --tail=100`, with the same project/file flags.
The password is visible to trusted Docker administrators via container
configuration; do not share full Compose configuration or inspect output.
Host and native databases are not used. Stopping the stack preserves its
named volume; use the same password when starting again. To intentionally
delete only this disposable sandbox's data, run the same explicit
`down --volumes` command instead of `down`. Never use it against another
Compose project or your normal database.

## Release blockers carried into Phase 5B

Production access policy, operator credential lifecycle, public-demo data
isolation, distributed admission/edge limits, HTTPS, backup/restore and
retention, image digest pinning/scanning and cloud verification remain open.
Do not expose this sandbox or place a proxy in front of it.
