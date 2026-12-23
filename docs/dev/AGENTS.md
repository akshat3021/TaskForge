# Engineering instructions (canonical)

Before implementing any phase, read `HANDOFF.md` (including pause/resume status), `PROJECT_STATE.md`, `ARCHITECTURE.md` and the relevant records in `docs/adr/`. Reconcile the actual Git state with the last accepted checkpoint and pending candidates. Do not resume work from older instructions when the handoff records an owner pause.

## Roles
ChatGPT implements and reviews in the project conversation. Claude Code or Codex may implement only if the owner explicitly switches agents. The project owner gives final approval. No work on the next phase starts without supervisor approval.

## Working tree
- One coding agent modifies a working tree at a time.
- Inspect Git status before modifying; preserve unrelated user changes.
- No destructive Git operations. Do not commit or push unless the owner asks.
- Stay within the authorized scope.

## Engineering
- Prefer the simplest correct design. Functions over classes where enough; no speculative layers, empty modules or dead code. Justify every dependency.
- Type annotations, clear names, explicit transaction boundaries, no silent broad exception handling. Comments explain why and invariants.
- Before a significant component, consider contracts, failure cases, concurrency, security and resource use.
- If the approved architecture is flawed, explain the problem and an alternative. Material changes need approval.
- Target machine: dual-core, ~4 GB RAM. No mandatory Docker or heavy background services.
- Never log or commit secrets. Database error messages can quote row values: log constraint names or SQLSTATE.
- A schema change updates the models, adds a migration and bumps `SCHEMA_REVISION`. Destructive downgrades call `require_disposable_database`.

## Evidence and tests
- Test behaviour, invalid input, boundaries and failures. No placeholder or redundant tests.
- Concurrency and transaction tests use real PostgreSQL, never SQLite or mocks.
- Never weaken tests to hide defects. Never fabricate output, results or benchmarks. Mark unrun checks NOT RUN with the reason.
- Claim no production readiness, security or performance that has not been demonstrated.

## Commands
`uv sync --locked`, `uv lock --check`, `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, `uv run --locked pytest -q`, and `uv run --locked pytest -q tests/integration` (needs PostgreSQL 17; see README)

## Completion
1. Self-review: complexity, assumptions, security, leaks, errors, edge cases, dependencies, docs, scope.
2. Update `HANDOFF.md`, `PROJECT_STATE.md`, `CHANGELOG.md` and `docs/TEST_REPORT.md`.
3. Report changed files, commands, actual results and unresolved concerns.
4. Explain key decisions, critical code paths, alternatives, limitations and interview concepts to the owner.
5. Stop for review.
