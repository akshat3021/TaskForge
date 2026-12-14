# ADR 0003: At-least-once execution with lease-based recovery

Status: Accepted (architecture supervisor) · not implemented · 2026-12-14

**Context.** A crashed worker must not strand its job, and no database transaction can cover an arbitrary external side effect.

**Decision.** Time-limited leases with a fresh token per claim, renewed by a control thread; expired leases are recovered; renewal and finalization check worker, token, state, unexpired lease and unexpired deadline (ADR 0005). Recovery runs in bounded batches that must not stall renewal.

**Alternatives.** Holding the claim transaction open during execution ties up connections and vacuum. At-most-once loses work on crashes. Exactly-once cannot be promised for external effects.

**Consequences.** Automatic recovery, but possible duplicate execution, so handlers with side effects need their own idempotency. Recovery takes up to about the lease duration plus the recovery interval. Hung handlers are bounded by ADR 0005.
