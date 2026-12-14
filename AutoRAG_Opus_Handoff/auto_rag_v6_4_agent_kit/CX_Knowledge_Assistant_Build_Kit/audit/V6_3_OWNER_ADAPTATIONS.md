# Owner-specific adaptations (kept separate from external checks)

**Status:** owner-directed constraints and product acceptance conditions, not externally derived standards. Freeze alongside but do not mix with `V6_3_EXTERNAL_CHECKLIST.json`.

## Product boundary and local-first operating choices

- **Q26a / Q26b:** The product is the local connector between interchangeable user-supplied local models, an independent per-company knowledge layer, and existing databases/files. The connector mediates read-only, permission-filtered evidence; models receive no source credentials. “Latest” uses a live authorized read, checks source and ACL freshness, and fails closed when freshness is unknown. Refresh handles insert/update/delete/schema/ACL changes, atomic publication, replay and rollback; change tracking is optional and read-only reconciliation is the fallback. These are acceptance requirements, not demonstrated runtime features.
- **Q01–Q26b:** Preserve all current owner decisions in `docs/V6_REQUIREMENTS_TRACEABILITY.md`, `config/v6-defaults.json`, `config/v6_1-core-defaults.json`, and ADR-004/005. For v6.3, use these as the product-specific overlay; do not relabel them as external best practice.
- **Q27:** Use evidence-controlled G0–G10 with no calendar commitments. The canonical labels and exits remain in `docs/V6_2_GATES_G0_G10.md`; this audit appends readiness evidence without changing gate definitions.
- **Q28:** Build-time Opus team process: 2–4 separate reviewer contexts before work; unanimous scope-bound review; one named worker; independent validator; read-only auditor; separate challenger; simulated client proxy; area manager; PM recommendation last. This organization is for development only and is not a product runtime agent system.
- **D14 and v6.1 core selection:** Keep pinned embedded LanceDB + SQLite FTS5 as a gated target, not a proven choice; compare with the runnable stdlib SQLite baseline and allow a documented fallback if the dependency cannot meet offline/ACL/performance checks.
- **Release model:** Product runtime is strict offline by default. Optional private LAN and explicit administrator-controlled public-site import remain separate modes; no remote AI runtime. Single-PC standard-user local-browser proof precedes later enterprise hosting. Staff/concurrency targets remain goals, not promises.

## Owner-specific readiness overlays

These checks augment, but never replace, the external-derived EXT checklist:

| Overlay ID | Owner condition | Linked external checks | Product gates | Evidence must show |
|---|---|---|---|---|
| OWN-01 | Zero source writes; model has no source credentials; user supplied model is swappable | EXT-05, EXT-13, EXT-14 | G1/G9 | Read-only source identity, connector boundary tests, model swap and denied-write logs |
| OWN-02 | Current facts are live and permission-scoped even between refreshes | EXT-06, EXT-14, EXT-15 | G1/G5/G9 | Separate-writer update/delete/ACL tests, freshness watermark, cache invalidation, fail-closed offline case |
| OWN-03 | Install-free standard-user Windows loopback POC | EXT-03, EXT-04, EXT-19 | G0/G8/G10 | Clean-user launch, no admin/service/network setting change, full offline artifact inventory and launch log |
| OWN-04 | English UI, mixed Arabic/English company data; no assumed external model access | EXT-04, EXT-10, EXT-11, EXT-13 | G1/G6/G8 | Held-out Arabic, English, mixed-script tests and offline network evidence |
| OWN-05 | Approved external GPT comparison uses only synthetic/public sanitized fixture data | EXT-01, EXT-08, EXT-17 | G7 | Same questions and evidence, separate end-to-end and same-evidence model-only comparison, recorded human approval of the sanitized set |
| OWN-06 | Company-specific semantic/industry knowledge remains separable, versioned, reversible and locally updatable | EXT-05, EXT-07, EXT-16 | G2/G3/G5 | Pack and company definitions have provenance, authority/scope/date, conflict cases, rollback and held-out evaluations |
| OWN-07 | Every one of 18 engine areas and G0–G10 maps to reviewable evidence, including gaps | EXT-01–20 | G0–G10 | Crosswalk contains artifact path/anchor or explicit missing evidence; runtime claim is separately recorded |
| OWN-08 | Independent review cannot be silently represented by role names in one context; no self-approval | EXT-02 | G0–G10 | Distinct reviewer context identifiers and scope hash, explicit PM authorization after unanimity, downstream role separation; checker output is structural only |

## No implied owner approval

This audit evaluates the package and identifies readiness gaps. It does not grant a product gate, permit production access, authorize LAN/public mode, or treat a simulated user/client as actual acceptance. Existing owner approval and deployment gates continue to govern later stages.
