# Phase 4A — security review and hardening

Status: accepted for local use on owner evidence, Git checkpoint pending, 2026-12-21. Baseline:
Phase 3B source tag at 383d958, final documentation a46bc30 (owner Git output).
This is a scoped application boundary review, not a penetration test or a
public-production security certification.

## Findings and decisions

| ID | Finding | Mitigation |
|---|---|---|
| TF-013 | Invalid but well-formed project keys can cause database work before project-level rate admission. | Constant-size pre-auth shared request budget (600/minute) and concurrency cap (32) on local versioned routes. No database or unbounded per-key state. |
| TF-014 | A size cap alone does not bound a slowly streamed request; ambiguous body metadata accepted. | 10-second body-read deadline, 4 KiB query cap, validated single Content-Type and Content-Length, uncompressed JSON, pre-copy size check. |
| TF-015 | Localhost/Host checks do not by themselves distinguish browser origins; sensitive response caching not explicitly forbidden. | Reject untrusted Origin and Fetch Metadata, preserve same-origin Vite proxy, apply no-store and nosniff on protected responses. |
| TF-016 | Complete credentials in free-text logs or exception messages are not covered by existing field/URL redaction. | Redact complete project and operator token patterns in JSON formatter messages, structured values and tracebacks. |

Existing controls reviewed: digest-only project keys with expiry/revocation,
project-scoped job lookups and idempotency, separate operator credential,
explicit response models, bounded pagination, task allowlist, database quotas,
lease fencing and disabled production job routes. No changes to those
semantics; the owner subsequently passed the full PostgreSQL regression suite.

## Remaining limitations and release gates

- Fixed-window limit is shared by all admitted requests in one app instance.
  It is not a distributed, per-client or fair rate limit; bursts near window
  boundaries are possible, restarts reset it and a trusted local caller can
  consume the shared budget. 429/503 include Retry-After.
- Body deadline begins at body reading after authentication. Raw HTTP framing,
  TCP/header timeouts, request smuggling defense and network DDoS protection
  belong to the HTTP server and deployment edge. The ASGI application can
  receive an already allocated oversized chunk. Liveness, readiness and docs
  are not covered by this versioned-route admission guard; readiness uses DB.
- Browser headers are not identity; non-browser clients can forge them, and
  trusted local processes remain trusted. Do not add a public reverse proxy
  to the local-only API or enable trusted-local authentication bypass publicly.
- Redaction does not recognize arbitrary, partial or transformed secrets or
  logs emitted outside this formatter. Do not log raw credentials or payloads.
- Operator token lifecycle, TLS, durable/distributed edge admission, retention,
  backups and restore, deploy restart policy and public demo isolation remain
  release decisions. No guarantee of exactly-once execution.
- No known vulnerabilities reported by sandbox uv audit; this is database-
  and time-dependent, not proof of absence. The dashboard was unchanged and
  owner previously reported zero npm audit findings at Phase 3B.

Reference guidance: OWASP API4:2023 Unrestricted Resource Consumption
(https://owasp.org/API-Security/editions/2023/en/0xa4-unrestricted-resource-consumption/);
OWASP CSRF Prevention Cheat Sheet
(https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).
The thresholds are conservative local defaults, not benchmark-derived limits.

## Acceptance

Sandbox unit, format and dependency audit checks passed. Owner Windows lock,
sync, lint, format, full unit and disposable PostgreSQL integration suite
passed. Live dashboard compatibility verified; remaining smoke checks owner-
confirmed. See docs/TEST_REPORT.md. Production API remains disabled by design;
no public deployment authorized. Commit and push the checkpoint before 4B.
