# ADR 0002: Modular monorepo and independent worker processes

Status: Accepted (architecture supervisor) · not implemented · 2026-12-14

**Context.** API and workers share domain rules but must fail and scale independently.

**Decision.** One repository and Python package. Separate API and worker processes, each worker with one execution slot, connecting directly to PostgreSQL with synchronous sessions.

**Alternatives.** Executing inside the API couples failures. Microservices add contracts and deployment work without benefit. Thread or async pools inside a worker complicate leases and isolation.

**Consequences.** Shared code cannot drift; workers survive API outages. Each worker costs memory and two connections. Workers and API must be upgraded compatibly with the schema.
