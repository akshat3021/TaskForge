# ADR 0001: PostgreSQL as the persistent queue

Status: Accepted (architecture supervisor) · not implemented · 2026-12-14

**Context.** Jobs need durable state, transactional transitions and history, on a 4 GB development machine.

**Decision.** PostgreSQL holds the queue and is the source of truth. Workers claim with `FOR UPDATE SKIP LOCKED` under READ COMMITTED. Lease-sensitive operations lock the row first and check time in a later statement.

**Alternatives.** Redis/Celery/RQ: proven, but add a service, split state across two stores, and hide the mechanics this project exists to demonstrate. Kafka: a log, not a per-job state machine, and far too heavy here. SQLite: no row locks or SKIP LOCKED.

**Consequences.** State changes and history commit atomically. Workers poll, adding idle queries and latency. Frequent updates create dead tuples that rely on autovacuum. Throughput is bounded by one database and is unmeasured.
