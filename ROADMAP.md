# Roadmap

Current: Phases 0 to 2C.2 accepted; Phase 2 checkpoint pushed as `8785a11` (tag `phase-2c2`). Phase 3A.1 accepted and pushed as `ef71569` (tag `phase-3a1`). 3A.2 accepted and pushed as a5f4a1c (phase-3a2). Phase 3B monitoring backend accepted and pushed at b80ad55 (phase-3b-monitoring); dashboard accepted locally on owner Windows; full Phase 3B checkpoint pending. Phase 4 not started. See PROJECT_STATE.md for the remaining runtime limitations.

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
| 4 | Security review, failure simulation, benchmarking | Findings resolved; reproducible results with hardware and versions |
| 5 | Deployment, documentation, public release | HTTPS deployment; safe public demo |
| 6 | Resume integration and interview preparation | Claims traceable to evidence; owner can explain the system |

Phases run in this order, each depending on the one before. React, TypeScript and Vite arrive in 3B.

Schedule risk: the owner targets internship applications in January 2027. Phases 1A to 2C carry most of the technical value and should not be rushed to reach the dashboard.
