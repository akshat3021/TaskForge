# TaskForge — Project handoff

**Owner:** Akshat Aswal
**Last confirmed update:** 2026-12-20
**Work status:** PAUSED_BY_OWNER — documentation and continuity only.
**Last accepted source checkpoint:** `8785a11`, tag `phase-2c2`, branch `main`.
**Latest implementation candidate:** Phase 3A.1 (authentication), not accepted or confirmed applied locally. No Phase 3A.2 work has begun.

## 1. Start here in a new chat or agent session

Read this file, [AGENTS.md](AGENTS.md), [PROJECT_STATE.md](PROJECT_STATE.md),
[ARCHITECTURE.md](ARCHITECTURE.md), [ROADMAP.md](ROADMAP.md),
[docs/TEST_REPORT.md](docs/TEST_REPORT.md), and the relevant [ADRs](docs/adr/).
Inspect the actual repository before changing anything:

```cmd
git status --short
git --no-pager log --oneline -8
git tag --list
git diff --stat
git diff --cached --stat
```

Report the checked-out commit, whether pending changes exist, the last accepted
phase and the latest candidate, the unresolved risks, and the next verification
gate. Do not assume chat history or an archive is current. The owner's current
pause applies even if older documentation proposes starting another phase.
Wait for explicit owner permission to resume implementation or runtime
verification. No rebuilding accepted phases unnecessarily.

## 2. Project purpose and engineering constraints

TaskForge is a distributed background job processing engine intended as a
flagship backend/SDE portfolio project and an internship interview learning
resource (target: January 2027). It is not a claim of production deployment,
adoption, exactly-once execution, or measured throughput.

- Owner: B.Tech CSE student familiar with Python, C++, Java, React, databases
  and system design; explanations should support independent interview discussion.
- Owner machine: Windows 10 build 19045, Intel Pentium 3558U (dual core),
  approximately 4 GB RAM. Keep development lightweight.
- Local repository: `F:\TaskForge-Engine`; remote:
  `https://github.com/akshat3021/TaskForge.git`. The repository has been
  private/unreachable to the implementation sandbox; do not assume remote access.
- Software: Python 3.12 (owner 3.12.10), uv (required >=0.11.32), FastAPI,
  SQLAlchemy 2, Psycopg 3, Alembic, PostgreSQL 17 (owner 17.12), Pytest, Ruff.
  Lockfile remains authoritative. React/TypeScript/Vite planned for Phase 3B.
- One PostgreSQL database is the durable queue. Separate API and worker processes
  share a modular Python package. No Redis, Celery, Kafka, Kubernetes or mandatory
  Docker. Polling first; WebSockets deferred unless justified.
- Keep code compact, typed and idiomatic. Avoid boilerplate, speculative abstractions
  and unnecessary dependencies. One agent edits a working tree at a time.
- ChatGPT is the current implementer/reviewer; the owner may explicitly switch to
  Claude Code, Codex or another chat. The owner approves phase changes and commits.

## 3. Accepted history and latest candidate

| Phase | Outcome | Source checkpoint |
|---|---|---|
| 0 / 0.1 | Foundation, configuration, logging, architecture | Included in 5dc6b8d |
| 1A | PostgreSQL schema, safety guard, migrations, readiness | 5dc6b8d |
| 1B | Job API, validation, concurrent idempotency and reads | b35d11e |
| 2A | Independent workers, atomic claim, retries, lease fencing | dee6b40 |
| 2B | Heartbeats, derived worker health, monitoring, supervision | 4b70162 (phase-2b) |
| 2C.1 | Transactional expired-lease recovery | 826285d (phase-2c1) |
| 2C.2 | Watchdog and hung-handler process termination | 8785a11 (phase-2c2) |
| 3A.1 | Project API keys and tenant isolation | Candidate only, not accepted |
| 3A.2 | Resource quotas and rate limiting, scheduling review | Not started |
| 3B | Metrics, operator monitoring and developer dashboard | Not started |
| 4 | Security review, fault simulation, reproducible benchmarking | Not started |
| 5 | Deployment and public release | Not started |
| 6 | Resume integration and interview preparation | Not started |

The six distinct accepted source commits through 2C.2 are represented
by the owner's Git history. The owner screenshot confirmed `8785a11` pushed to
`origin/main` with the annotated `phase-2c2` tag and clean tree. Older Phase 2
documentation may still say its push is pending; that specific status was
superseded by this evidence. A later documentation-only commit does not advance
the verified source phase.

**Verified Phase 2C.2 owner Windows evidence:** 256 unit tests and 188 PostgreSQL
integration tests passed; 2 expected POSIX-specific skips (444 passes total).
Ruff and diff whitespace passed. Three targeted deadline/watchdog PostgreSQL
cases passed; hard-exit recovery exercised real worker subprocesses. Phase 2C.1
also had a separately observed manual forced-crash recovery. These are functional
results, not benchmarks. Remote CI and Docker execution have not been verified.

**Phase 3A.1 candidate:** delivered as `taskforge-phase3a1.patch` against the
Phase 2C.2 source snapshot, with `TaskForge-Phase3A1.zip` as a backup.
Original candidate SHA-256: patch `917dc9780061cc5cd8816ef46c9ffe7f6016c3e8176f554a7efa986b99ebe0`;
backup ZIP `597d5eab57ee9363a191bef242baef1072236a439e2a9f7b673551e1ac929305`.
The owner has not yet confirmed applying or executing it. It adds Bearer API
keys (256-bit random secret and separate public ID), SHA-256 digest storage,
project-scoped job routes, expiry and revocation, and a trusted CLI. Authentication
defaults on; explicit unauthenticated trusted-local mode retains fixed-project
development behavior. Global worker monitoring is absent in authenticated mode.
Production job/worker routes remain disabled. No migration or dependency change.
Python compilation, offline lock check, patch application and archive
equivalence passed in the sandbox. Runtime dependencies were unavailable, so
Ruff, Pytest and PostgreSQL tests were not run there. Expected Windows counts:
274 unit passes and 195 integration passes plus 2 skips (469 expected passes,
not measured). No further phase can be accepted on these predicted numbers.

Candidate files not present in the accepted tree include
`taskforge/admin.py`, `taskforge/core/api_keys.py`, `taskforge/api/access.py`,
`tests/unit/test_api_keys.py` and `tests/integration/test_api_keys.py`.
Check for these and inspect the diff before applying the candidate; do not
apply a patch twice. If necessary ask the owner for the candidate archive.

## 4. Architecture and code map

```text
Client -> FastAPI -> PostgreSQL (durable job, attempt and event state)
                         ^
                         |
             Independent worker processes
                | handler / lease control / watchdog
```

| Area | Source |
|---|---|
| API factory, health | taskforge/main.py |
| Job HTTP boundary and queries | taskforge/api/jobs.py, taskforge/jobs/queries.py |
| Submission and request fingerprint | taskforge/jobs/submission.py |
| Models, engine, disposable DB guard | taskforge/db/models.py, engine.py, safety.py |
| Claim, renewal and finalization | taskforge/jobs/execution.py |
| Retry and dead-letter policy | taskforge/jobs/retry.py |
| Recovery and worker health | taskforge/jobs/recovery.py, workers.py |
| Task registry and context | taskforge/jobs/registry.py, context.py |
| Worker CLI, loop, watchdog | taskforge/worker/cli.py, runner.py, watchdog.py |
| Configuration and JSON logging | taskforge/core/config.py, logging.py |
| Auth candidate only | taskforge/core/api_keys.py, taskforge/api/access.py, taskforge/admin.py |
| Migrations and verification | migrations/versions/, tests/unit/, tests/integration/ |

Durable tables: projects, jobs, job_attempts, job_events, workers, api_keys.
Alembic head / expected schema revision: `0001` on accepted and candidate trees.

Job lifecycle: QUEUED -> RUNNING -> SUCCEEDED / RETRY_WAIT / DEAD_LETTER.
RETRY_WAIT returns to RUNNING only when due; delayed jobs use available_at.
Claim with SELECT FOR UPDATE SKIP LOCKED and deterministic priority/availability
ordering. Lock job then attempt when required; read the database clock after
locks are acquired. Claim, attempt history and event commits are atomic.
The handler runs outside that transaction. Fenced finalization checks the
worker, lease token and deadlines; stale owners cannot write the result.
A unique project/idempotency-key constraint prevents duplicate submission;
it does not prevent repeated execution or external side effects. Delivery
is at-least-once under the documented retry/recovery assumptions, not
exactly-once. Unknown commit outcomes must not trigger blind re-execution.

Worker health is derived from database heartbeat age, not a recovery trigger.
A lease establishes authority, a heartbeat indicates recent responsiveness,
and a fixed deadline bounds ownership. The watchdog independently requests
cancellation then exits process 124 after grace if a handler does not return.
Recovery closes expired attempts transactionally and retries or dead-letters.

## 5. Local verification runbook (use only after owner resumes)

PostgreSQL 17.12 is installed at `F:\PostgreSQL\bin\psql.exe`.
Development database `taskforge`, disposable integration database
`taskforge_test`, application role `taskforge`. Database credentials stay in
the owner's ignored `.env` or private shell variables; reproduce them locally.
Do not copy actual secrets into chat, docs, commits, screenshots or archives.

```cmd
cd /d F:\TaskForge-Engine
uv lock --check
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
```

Set `TASKFORGE_TEST_DATABASE_URL` privately to the explicitly disposable test
database. Never aim integration tests at the development or production database.
The database comment must be `taskforge:disposable-test`, and the safety guard
must remain intact. Do not weaken it to make tests pass.

```cmd
uv run --locked pytest -q tests/integration --log-level=INFO
set "TASKFORGE_TEST_DATABASE_URL="
git diff --check
```

For local API/worker usage see README.md. Bind to 127.0.0.1 only; no reverse
proxy or public exposure. PostgreSQL can run natively; Docker is optional.

Once resumed, the immediate gate is to reconcile whether Phase 3A.1 is applied,
then run the targeted unit and integration authentication modules and the full
suites, verify real credential issuance, authorized reads/submission and
revocation without exposing the secret, review findings, record actual evidence,
and ask the owner to accept. Do not start 3A.2 until 3A.1 is accepted and the
owner authorizes continuation.

## 6. Open engineering risks / future scope

- Intermittent short-lease renewal failure observed on Windows; isolated reruns
  and final suite passed, cause unresolved. Do not weaken fencing or blindly
  increase timeouts just to turn a failing test green.
- All-busy/stopped workers delay recovery; no automatic restart policy yet.
  Watchdog cannot run while process/GIL frozen and does not supervise database
  claim/finalization network stalls. Lease expiry does not prove execution stopped.
- Global worker monitor needs operator authorization in authenticated mode.
  Rate limiting, project quotas, retention and safe public demo are pending.
- Strict priority/fairness is not guaranteed with SKIP LOCKED and no ageing.
- Exact Windows Ctrl+C semantics, remote CI, Docker and deployment verification
  remain incomplete. No measured performance results or public deployment.

## 7. Handoff maintenance contract

At each review/checkpoint, update PROJECT_STATE.md with current phase, accepted
commit/tag, candidate changes, verified test counts/platform and unresolved
findings; preserve history in CHANGELOG.md and docs/TEST_REPORT.md. Update
ARCHITECTURE.md / ADRs only for real design decisions and ROADMAP.md when
scope changes. Update this file's pause/resume status, checkpoint and candidate
summary so it does not contradict those records. If records conflict, actual
source/Git state and documented owner evidence take precedence; ask before
assuming acceptance. Never invent results or benchmark figures.

To transfer, provide an authorized new session the repository (or current
sanitized source archive), this file, and any uncommitted candidate patch.
A chat can read the handoff without prior conversation access, but cannot
silently access a private repo or the owner's Windows files. Attach the files
when access is missing. Never include .git credentials, .env, virtual environments,
database data, logs or caches. A docs-only checkpoint is not a release milestone.
