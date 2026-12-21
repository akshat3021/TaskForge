# Roadmap

Current: Phases 0–3B accepted and pushed (dashboard `383d958`, tag `phase-3b`; final documentation `a46bc30`). Phase 4A accepted and pushed at `6e07fcd` (phase-4a). Phase 4B accepted and pushed at `41f8263` (phase-4b); 4C accepted at b87fda4 (phase-4c); 5A overall CI success observed; individual job confirmation pending; deferred workload studies documented. See PROJECT_STATE.md.

Each phase needs the previous one accepted by the supervisor. Acceptance always includes passing checks, updated documentation and honest reporting. Do not renumber without approval.

| Phase | Objective | Acceptance gate |
|---|---|---|
| 0 | Foundation | Locked install, lint, tests, API start; design reviewed |
| 1A | PostgreSQL infrastructure and migrations | Upgrade, downgrade, re-upgrade and constraints verified on PostgreSQL 17; readiness works |
| 1B | Job submission, persistence, idempotency | Concurrent duplicate submissions create one job; 409 on mismatch |
| 2A | Worker registration, atomic claiming, execution, plus basic lease renewal and handler-failure retries with backoff (approved overlap) | No concurrent double claim; jobs finish with the API stopped; stale finalization rejected |
| 2B | Continuous heartbeats, derived worker health, `GET /api/v1/workers`, stronger lease supervision | Offline workers detected without touching their jobs; renewal failure scenarios tested |
| 2C | 2C.1 expired-lease recovery; 2C.2 watchdog and hung-handler termination | Killed and hung workers recover; concurrent recovery safe |
| 3A | 3A.1 project authentication; 3A.2 abuse protection and remaining scheduling review | Cross-project access denied; limits and revocation tested; public API remains closed until release gates |
| 3B | Metrics and monitoring dashboard | No privileged key in bundle; read-only; owner browser verification, build and tests |
| 4 | 4A security review; 4B fault simulation; 4C benchmarking | Findings resolved or documented; reproducible results with hardware and versions |
| 5A | Container packaging, migration/startup gates, CI | Isolated stack smoke and remote native/frontend checks pass |
| 5B | Optional cloud deployment and safe public demo (deferred) | Required only before public service exposure |
| 5C | Documentation, architecture diagrams and release | Release checklist and traceable evidence |
| 6 | Resume integration and interview preparation | Claims traceable to evidence; owner can explain the system |

Phase 5C local release preparation may proceed without cloud deployment; final acceptance still requires Phase 5A evidence. React, TypeScript and Vite arrive in 3B.

Schedule risk: the owner targets internship applications in January 2027. Phases 1A to 2C carry most of the technical value and should not be rushed to reach the dashboard.
