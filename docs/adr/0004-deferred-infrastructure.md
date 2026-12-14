# ADR 0004: Defer Redis, WebSockets and additional infrastructure

Status: Accepted (architecture supervisor) · not implemented · 2026-12-14

**Context.** Every extra service costs memory, operations and failure modes.

**Decision.** No Redis, brokers, WebSockets, Kubernetes or Kafka. Workers poll PostgreSQL; the dashboard will poll the API.

**Alternatives.** `LISTEN/NOTIFY` could cut idle latency without a new service, but needs a polling fallback anyway. WebSockets give fresher dashboards at the cost of connection management.

**Consequences.** Small and easy to run, with up to about 2 s of idle pickup latency by design. Revisit only when a measurement shows a need.
