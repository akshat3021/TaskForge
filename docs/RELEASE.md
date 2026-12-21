# Local release checklist

This candidate is a local-first engineering portfolio project, not a hosted production service.

- [x] Core engine, dashboard, fault tests and benchmark evidence present in source archive.
- [x] Overall CI run #27 green (owner screenshot, commit `2739a26`).
- [ ] Confirm individual Ubuntu, Windows, integration, dashboard and container smoke jobs passed; record Phase 5A tag.
- [ ] Review final tracked files for credentials and private data before making repository public.
- [ ] Owner selects license (MIT is a reasonable option for a portfolio project; no license added without approval).
- [ ] Add authentic, sanitized dashboard screenshots and optionally a short demo recording.
- [ ] Run final CI on documentation checkpoint and verify clean working tree.
- [ ] Owner approves publication and creates v1.0.0 tag/release.

## Deferred scope

Cloud hosting, public API access and public dashboard are not release requirements. Production credential lifecycle, shared edge admission, retention, backup/restore and image digest pinning/scanning remain outstanding for production use. Do not expose the isolated stack through a proxy. Existing benchmark figures are local workload measurements, not production capacity.
