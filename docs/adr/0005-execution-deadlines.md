# ADR 0005: Fixed execution deadline per attempt

Status: Accepted (architecture supervisor) · deadline/recovery and watchdog implemented; verified on owner Windows (2026-12-20) · 2026-12-14

**Context.** A control thread renews leases independently of the handler, so a hung handler could keep its job RUNNING indefinitely.

**Decision.** Each attempt gets a deadline at claim time from the server-side limit of its task type (default 60 s, maximum 120 s), using database time. Leases are capped at it and it is never extended. A worker watchdog on a monotonic clock terminates the process if the handler will not stop; a local operator restarts it (external restart policy at deployment). Schema in Phase 1A, capped leases in 2B, watchdog and recovery in 2C.

**Alternatives.** Unbounded renewal leaves the defect. A subprocess per job allows a clean hard kill but costs memory and startup time on this hardware; reconsider if handlers need isolation. Killing a thread is unsafe in Python.

**Consequences.** Stuck jobs become recoverable. Work longer than 120 s is unsupported in V1. An unresponsive process cannot enforce its own limit, and old side effects may overlap a retry.
