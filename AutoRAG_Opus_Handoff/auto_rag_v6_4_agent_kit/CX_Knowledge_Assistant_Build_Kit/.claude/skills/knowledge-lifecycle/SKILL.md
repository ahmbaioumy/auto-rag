---
name: knowledge-lifecycle
description: Use for refresh, change detection, versioning, impact analysis, re-validation, rollback and knowledge health.
---

# Knowledge lifecycle

- Every build or refresh creates a new knowledge version; nothing is edited in place.
- Detect: row watermarks, key comparison for deletes (weekly full check where no keys), schema snapshots, document hashes, definition conflicts, admin edits.
- Schema drift re-runs inference (architecture v5.1 §3.3-3.7) for affected tables only; items that cannot be re-proven drop to accepted or inferred (labelled) and are listed.
- Impact analysis: for each change, list affected items, metrics, regression cases and saved questions.
- Conflicts block dependent answers; a verified (admin) definition changes only by an admin; a document outside the authoritative folder never changes a definition.
- Publish gate: deterministic checks pass, closed-period regression cases unchanged, golden/benchmark questions do not regress (architecture §3.8). Otherwise keep the previous version and alert.
- Rollback is one call and restores answers exactly (E13).
- Expose health: freshness per source, proven/accepted/labelled shares, open conflicts and exceptions, last evaluation.
- v6.4 refresh rules (`AutoRAG_Knowledge_Layer_Refresh_Research.md`, package root; `docs/V6_2_GATES_G0_G10.md` G5): refresh is per-source and scheduled by default (owner principle P3, 2026-12-14); each source has its own schedule, max age, retries, retry delay and `stale_behavior: fail_closed` (config `refresh.*`, `refresh.daily_time` is only the fallback). The source watermark advances only after a complete validated publish; a failed or partial run never advances it and never prunes the active generation. Keep the last verified generation and show it as stale only up to max_age; past max_age block all answers from that source (OD-05); never present it as "latest". "Latest" means a live authorized read; if freshness cannot be shown, fail closed. A permission revoke invalidates evidence and cache at once and rollback never restores revoked access. A closed app cannot run a schedule by itself: any OS task or always-on host is explicit, and missed, offline or sleep cases show a truthful stale state. Research values are proposals until adopted in a work order.
- v6/Q26b: latest facts use live authorized read-only source reads; do not return an unvalidated answer cache. Record source watermark, ACL version and evidence timestamp. Reconcile deletes and schema/ACL changes even without change tracking by snapshot comparison; stage atomically, replay idempotently and retain the last verified version on failure. If offline or partial source prevents freshness proof, refuse “latest.”
