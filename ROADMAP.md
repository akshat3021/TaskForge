# Roadmap

Current: Phases 0 and 1A accepted; 1B awaiting review.

Each phase needs the previous one accepted by the supervisor. Acceptance always includes passing checks, updated documentation and honest reporting. Do not renumber without approval.

| Phase | Objective | Acceptance gate |
|---|---|---|
| 0 | Foundation | Locked install, lint, tests, API start; design reviewed |
| 1A | PostgreSQL infrastructure and migrations | Upgrade, downgrade, re-upgrade and constraints verified on PostgreSQL 17; readiness works |
| 1B | Job submission, persistence, idempotency | Concurrent duplicate submissions create one job; 409 on mismatch |
| 2A | Worker registration, atomic claiming, execution | No concurrent double claim; jobs finish with the API stopped |
| 2B | Leases, heartbeats, stale-worker protection | Stale and late renewal or finalization rejected, including after lock waits |
| 2C | Retries, dead-lettering, recovery, watchdog | Killed and hung workers recover; concurrent recovery safe |
| 3A | Authentication, advanced scheduling, abuse protection | Cross-project access denied; limits and revocation tested |
| 3B | Metrics and monitoring dashboard | No privileged key in the bundle; read-only by default |
| 4 | Security review, failure simulation, benchmarking | Findings resolved; reproducible results with hardware and versions |
| 5 | Deployment, documentation, public release | HTTPS deployment; safe public demo |
| 6 | Resume integration and interview preparation | Claims traceable to evidence; owner can explain the system |

Phases run in this order, each depending on the one before. React, TypeScript and Vite arrive in 3B.

Schedule risk: the owner targets internship applications in January 2027. Phases 1A to 2C carry most of the technical value and should not be rushed to reach the dashboard.
