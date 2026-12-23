# TaskForge — Project handoff

**Owner:** Akshat Aswal
**Last confirmed update:** 2026-12-21
**Work status:** ACTIVE — Phase 5C local release candidate; Phase 5A individual CI evidence pending; cloud deferred.
**Last accepted source checkpoint:** `b87fda4`, tag `phase-4c`, clean main synchronized with origin (owner Git output).
**Latest verified implementation:** Phase 4C benchmarks, accepted on owner Windows evidence.

## 1. Start here in a new chat or agent session

Read this file, [AGENTS.md](AGENTS.md), [PROJECT_STATE.md](PROJECT_STATE.md),
[ARCHITECTURE.md](../../ARCHITECTURE.md), [ROADMAP.md](../../ROADMAP.md),
[docs/TEST_REPORT.md](../TEST_REPORT.md), and the relevant [ADRs](../adr/).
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
gate. Do not assume chat history or an archive is current. The owner resumed on 2026-12-21. Honor future pauses and wait for
explicit owner approval of each subsequent phase. No rebuilding accepted phases unnecessarily.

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
  Lockfile remains authoritative. React/TypeScript/Vite dashboard in Phase 3B (separate npm lock).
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
| 3A.1 | Project API keys and tenant isolation | ef71569 (phase-3a1) |
| 3A.2 | Resource quotas and rate limiting, scheduling review | a5f4a1c (phase-3a2) |
| 3B | Metrics, operator monitoring and developer dashboard | Backend b80ad55; dashboard 383d958 (phase-3b); docs a46bc30 |
| 4 | Security review, fault simulation, reproducible benchmarking | 4A accepted at 6e07fcd; 4B accepted at 41f8263; 4C accepted at b87fda4 (phase-4c) |
| 5 | Deployment and public release | 5A overall CI green; individual jobs pending; 5B deferred; 5C candidate |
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

**Phase 3A.1 (verified and checkpointed):** applied to the
owner's clean `f6bbeb4` (handoff documentation commit). It adds Bearer API keys
(256-bit random secret and separate public ID), digest-only storage, project-scoped
job routes, expiry, revocation and trusted operator CLI. Default authentication
is on; explicit trusted-local mode preserves the development project. Global
worker monitoring is absent in authenticated mode. Production remains closed.
No migration or dependency change.

Owner Windows evidence on 2026-12-21: 18 targeted unit passes (19.73 s),
274 full unit passes (76.69 s), 7 targeted PostgreSQL passes (44.93 s),
195 full PostgreSQL passes and 2 POSIX skips (260.86 s), 469 total passes.
Live authorized submission and retrieval returned the same QUEUED job, then
CLI revocation returned Revoked and the subsequent request returned 401.
Ruff lint and diff whitespace passed; initial formatting check required a single
line-wrap correction, final format output not yet supplied. No manual readiness
or missing-credential response output supplied; tests cover missing credentials.
No claim of production readiness, remote CI or Docker verification is made.

Owner Git output confirms commit `ef71569`, pushed to main and tagged
`phase-3a1`, clean. Phase 3A.2 adds a transactional active-job quota
(default 1000), a shared authenticated request budget (120 per 60 seconds)
and migration 0002. No worker scheduling change. Owner Windows verification
on 2026-12-21: 282 unit passes (61.29 s), 9 targeted project-limit passes
(6.56 s), 205 full PostgreSQL integration passes and 2 skips (208.58 s).
Total 487 passes (targeted cases included in full suite). Lock check resolved
35 packages, Ruff lint and format (83 files) and diff whitespace passed.
Development database is at 0002 (head); Alembic check reports no drift.
Initial targeted run failed setup because the test database URL was unset;
after setting it, all nine passed. Implementer runtime remains NOT RUN.
Owner confirmed commit a5f4a1c, tag phase-3a2 pushed, clean main synchronized with origin. Phase 3B monitoring backend is implemented and runtime verified on owner Windows.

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
| Authentication (3A.1) | taskforge/core/api_keys.py, taskforge/api/access.py, taskforge/admin.py |
| Migrations and verification | migrations/versions/, tests/unit/, tests/integration/ |

Durable tables: projects, jobs, job_attempts, job_events, workers, api_keys.
Alembic head / expected schema revision: `0002` (owner development database confirmed).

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

Phase 3B monitoring backend accepted on owner evidence (2026-12-21):
302 unit passes (47.66 s), 211 full PostgreSQL integration passes and 2 skips
(286.54 s), 513 full-suite passes total. Lock check resolved 35 packages (3 ms);
Ruff lint passed, 87 files formatted, diff whitespace passed. Initial targeted
integration setup had six connection timeout errors; subsequent full suite passed,
cause unconfirmed. Live operator overview, workers and jobs requests returned real
data: 1 queued, 11 succeeded, 1 dead-letter, 0 online, 5 offline, 6 stopped;
jobs page limit 5, has_more true. No manual attempt-history request claimed.
Owner confirmed backend checkpoint b80ad55 and phase-3b-monitoring pushed, clean main.
Dashboard implementation follows that snapshot; owner browser acceptance completed. All operator routes
remain local-only, read-only, opt-in; production operator lifecycle, retention,
public exposure and benchmarking remain pending.

### Dashboard verification and checkpoint

Owner Windows verification on 2026-12-21: 11 frontend tests passed; typecheck,
build (3.36 s), npm audit (zero vulnerabilities reported) and Git diff checks passed.
Live login, real overview, job/attempt inspection, dead-letter filter, worker
heartbeat display, invalid-token rejection, and sign-out observed in screenshots.
During API outage the dashboard displayed a request failure; after API restart
live data returned. The live overview displayed 13 jobs (12 succeeded, one
dead-letter) and 12 workers (one online, five offline, six stopped).
See docs/TEST_REPORT.md for unverified optional interactions and limitations.
Latest recorded totals: 302 backend unit, 211 PostgreSQL integration and
11 frontend passes; two platform skips. Not a single combined new run.

Owner confirmed Phase 3B tag at 383d958 and documentation pushed through
a46bc30. Phase 4A adds local admission hardening, browser boundary,
body deadline and log-token redaction; see docs/SECURITY_REVIEW.md.
Sandbox: 327 unit passes, lock/lint/format and dependency audit passed.
Owner Windows: 327 unit and 211 integration passes, 2 platform skips;
lock/sync/Ruff/diff checks passed. Dashboard live overview, job/attempt history,
new worker heartbeat and owner-confirmed remaining checks passed. Owner confirmed commit 6e07fcd and phase-4a tag pushed. Phase 4B adds five
real PostgreSQL fault tests (docs/FAULT_SIMULATION.md). Unit/lint/format and
integration collection passed in sandbox. Owner Windows: five targeted faults
passed (19.04 s), 216 integration passed and two skipped (294.03 s), 327 unit
passed (87.96 s); diff check passed. Owner lock/lint/format output not supplied;
repeat before committing. Git checkpoint pending. No server-wide stop or fault injection in runtime code.
Owner confirmed clean pushed 41f8263 (phase-4b), final lock/lint/format
passed (92 files). Phase 4C harness adds dedicated marked benchmark database
and authenticated submission/drain measurements; see docs/BENCHMARKS.md.
Owner Windows: targeted benchmark suite 22 passed, full unit 349 passed, integration 216 passed (2 skips); Ruff/diff clean. Smoke and all 15 baseline trials verified. Raw JSON and interpretation in docs/BENCHMARKS.md. Owner confirmed lock check, clean main at b87fda4 and pushed phase-4c. Phase 5A candidate adds isolated Compose rehearsal, non-root locked image, explicit migrate gate and CI dashboard/container smoke jobs. See docs/DEPLOYMENT.md. Remote checks pending; do not tag until verified.
Do not overwrite the repository using a backup ZIP.

## 6. Open engineering risks / future scope

- Intermittent short-lease renewal failure observed on Windows; isolated reruns
  and final suite passed, cause unresolved. Do not weaken fencing or blindly
  increase timeouts just to turn a failing test green.
- All-busy/stopped workers delay recovery; bounded container restart policy in Phase 5A candidate, runtime verification pending.
  Watchdog cannot run while process/GIL frozen and does not supervise database
  claim/finalization network stalls. Lease expiry does not prove execution stopped.
- New global monitoring API requires an opt-in operator token; legacy trusted-local worker listing remains.
  Project limits are verified on owner Windows; distributed admission, edge protection, retention,
  production operator access and safe public demo remain pending.
- Strict priority/fairness is not guaranteed with SKIP LOCKED and no ageing.
- Exact Windows Ctrl+C semantics, remote CI, Docker and deployment verification
  remain incomplete. Measured local baseline is recorded in docs/BENCHMARKS.md; no public deployment.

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
