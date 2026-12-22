# WO-G10-PKG — Portable offline package and bounded pilot (plan v2)

Status: proposed plan; implementation requires the applicable PM stamp and separate authorization. Gate G10 Stage 1; Tier-F; Lean bar, 2026-12-21; accountable coordinator: area-manager. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `W\` = `PROJECT_HQ\WORK_ORDERS\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/V6_2_GATES_G0_G10.md:17-23`; `K/docs/REUSE_MAP.md:24,26-39,60-74`; `K/docs/contracts/PUBLICATION_CONTRACT.md:145-171,196,205-218` (AEAD backup, recovery key, ledger, QUARANTINE_RECONFIRM, PUB-P4-010); `K/config/config.schema.yaml` backup/logging/app sections (backup.folder at :2955). Confirm active line mappings before implementation.
- **Project sources:** `CLAUDE.md`; `PROJECT_HQ/07_DECISIONS_LOG.md` (OWN-15/18/19, OD-06 at :59, Q1); `PROJECT_HQ/BACKLOG.md` (BL-G5-04 at :20; BL-G9-01 at :34); `W/WO-G4-QA-plan-v2.md`; G5 refresh contract; `W/WO-G6-DOCS-plan-v2.md`; `W/WO-G9-SEC-plan-v2.md`; `W/WO-G8-UI-plan-v2.md`; `W/WO-G7-PERF-plan-v2.md`; v1 plan + Neon challenge (`run-G7G10-plan`, `run-G7G10-planchal`); PM rulings.
- **Reuse scout:** python-build-standalone (MPL-2.0/PSF) + offline wheelhouse; existing `R/tools/manifest.py`, llama-server (MIT), keyring (MIT/PSF), psutil (BSD-3), SQLite backup API, G3/G5 recovery. PyInstaller not primary; AnythingLLM design-reference only. New code = thin assembly, launcher, lifecycle, uninstall, support export; backup/restore code only if RR-1 shows it is absent. No new dependency without licence/transitive/offline closure, byte sizes/hashes and PM approval.
- No skills authorized. **Builder lanes:** PM records eligible builders; oracle/inventory author is not the builder; A7: GPT Luna never builds oracle-checked code it planned.
- **Review/Lean bar:** G10-ENG = two builder sessions S-A/S-B; 2 auditors + 1 result challenger; GATE-BLOCKING vs BACKLOG; one fix round then verify-only; PM final judge. G10-PILOT is human-only (below).
- **OWN-10/19:** standard user, zero IT/admin, no firewall/share/certificate setup; every new setting has full schema metadata + ConfigService proof + manual/index/glossary (`W/G10-USER-GUIDE.md`). Standard-user single_pc, masking ON, English-only questions, real pinned ~0.5B GGUF, `127.0.0.1` only, zero internet at runtime; synthetic/owner-dummy data only.
- Backup approved kit edits to `_backup_before_G10/`; validate with `build_v64_bundle.py --check` only; never run `build_golden.py` / `run_core_harness.py`; preserve unrelated changes.

## Gate, split and entry

IN (ENG): clean portable extraction/launch, complete provenance, hash-verified assets, rollback, coordinated encrypted backup/restore, bundled guide, local support/incident export, standard-user uninstall, launcher startup/resume.
IN (PILOT): bounded Stage 1 pilot with named users.
Excluded from POC (post-POC) / BACKLOG: MSI/services/drivers, auto-updaters, telemetry, cloud support, shared-PC/RDP, Stage 2/3, network-share replication, cosmetic packaging.
DONE = G10 kit row + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Engineering readiness and human acceptance are separate records; neither implies the other.
Entry: G3-G9 merged and passed (G7 envelope, G8 UI/study, G9 controls); plans or synthetic-only reports cannot substitute. G6 reranker artifacts are packaged only as G6/G7 approved; G7 eligibility, not presence, controls enablement. G8 owns UI; G10 never recreates it.
**BL-G5-04 (unconditional):** G8 wires `RefreshScheduler.run_startup_or_wake()` into its app lifespan and shows stale/catch-up status. G10 owns the packaged launcher startup/resume trigger that calls that G8 entrypoint (no second scheduler) plus the clean-profile sleep/wake/restart proof, and closes BL-G5-04 in BACKLOG.md citing the proof. G5 semantics hold: latest always refuses; known historical age <= limit allowed; unknown/expired required sources block.

## G10-PKG-CONTRACT.md (frozen and PM-stamped before S-A)

- Layout, manifest/version anchors, supported Windows/arch, entrypoint, app-data paths, writable boundaries, lifecycle, release-rollback compatibility. Immutable app/model assets separate from mutable settings/accounts/knowledge/logs; no developer credentials, sessions, real data, absolute paths, `autorag.testsupport*` or `autorag.tests*` in the archive.
- **Size budget:** PM freezes maximum compressed and extracted bytes (from RR-2 measurements across G6 weights/wheels, G8 UI stack, GGUF) before S-A; any asset beyond budget needs PM approval; every wheel/weight passes `R/tools/manifest.py` exact licence match.
- **Trust anchor (clean host):** the package carries `manifest_anchor.sha256`. On first run the launcher verifies archive/members/GGUF against it, then enrolls DPAPI/keyring entries in the current user's vault. Never skip anchor verification (`dpapi_anchors_verified: 0` is a failure); dev-PC `autorag_g0` keyring anchors are never assumed.
- **OD-06 vs OWN-19 ruling:** POC backup destination = admin-selectable user-writable local path (default under the user profile; removable drive allowed), AEAD-encrypted using existing approved facilities, recovery key shown once for separate custody, zero IT. Unreachable destination queues and warns; never a plaintext fallback. Network-share replication is post-POC (BL-G9-01, with OWN-15 shared modes). `config.schema.yaml` backup.folder default/help and the PUBLICATION_CONTRACT OD-06 note are updated by G10 S-A as a coordinated shared-file edit.
- Restore: verify hashes/audit chain; advance ACL epoch from the maximum authoritative state; replay revocations; invalidate sessions; clean host enters QUARANTINE_RECONFIRM (backup ledger never bypasses it; only the contract's verified live-ACL knowledge-only exception may); missing/wrong recovery key aborts. Rollback selects a verified compatible release and never silently downgrades live state.
- Launcher verifies runtime/model/assets before load; missing/tampered assets fail plainly: no download, repair fetch, PATH dependency or elevation. Network guards initialize before network-capable imports and cover children.

## G10-ENG S-A — Contract, inventory oracle, assemble package, launcher, uninstall

Files: `W/G10-REUSE-SCOUT.md`, `G10-PKG-CONTRACT.md`, `G10-USER-GUIDE.md`; `R/tests/fixtures/g10/**`; `R/testsupport/g10_oracle.py`; `R/tests/test_g10_*.py`; `R/packaging/**`; `R/tools/package_release.py`; `R/tools/manifest.py`, `R/manifests/**`, `R/pyproject.toml`, config/schema/strings only in merge order.
1. Independent author freezes the allowlist of release files/assets with expected versions/licences/hashes/bytes, mutable-state boundaries and secret/customer canaries from the inventory, not from the built archive. Red tests first: absent/tampered dependency, unsafe path, model mismatch, missing UI assets, rollback incompatibility, secret/testsupport inclusion.
2. Assemble from standalone Python, offline wheels/native DLLs, vendored htmx, licence texts and the real G0-selected GGUF (re-read the current manifest for the exact pin; G0-EVIDENCE.md:39 names qwen2.5-0.5b-instruct-q4_k_m, historical only). Record compressed/installed bytes per runtime/weight family.
3. Launcher: anchor verify then DPAPI enroll; start the G8 app; startup/resume trigger for BL-G5-04; clean shutdown. Uninstall stops owned processes and removes only app-owned files/tasks/vault entries within verified paths, with explicit retain/export/delete choices; no forensic-erasure claim.

## G10-ENG S-B — Clean-profile proof, rollback, backup/restore, support

Files: S-A files; `R/proofs/prove_g10_package.py`; existing backup/restore paths per RR-1 (built here only if absent, non-essential polish to BACKLOG); `W/G10-EVIDENCE.md`.
1. **Stripped-PATH clean-profile proof:** fresh standard-user profile, no installed Python/dev PATH/admin/internet; scrub PATH, PYTHONPATH, PYTHONHOME, VIRTUAL_ENV; extract into a path with spaces and Unicode; assert `sys.executable` and `autorag.__file__` resolve under the extracted root; model answer, local login, bundled UI assets; child-process offline evidence.
2. Startup/sleep/wake/restart: one coalesced missed refresh, stale status kept until success, vault-unavailable refusal, clean shutdown; no claim that scheduling runs while the app is closed.
3. Rollback (including interrupted switch keeps the valid release), encrypted coordinated backup (meta/auth/audit DBs, pinned generation, ledger, hashes), same-host and clean-profile recovery, corruption/wrong-key refusal; real-kill boundaries per G3/G5.
4. **Uninstall proof:** independent pre/post snapshot of (files, sibling non-app canary file, scheduled tasks, keyring entries, running PIDs) for retain-data and delete-data modes; canary survives; zero orphan llama-server/Python.
5. Support path: named responsible person, local incident record, safe diagnostic export (no secrets/customer text), stop/rollback/recovery steps; no automatic transmission. **PUB-P4-010 guard:** a test proves Stage 2 start is refused without named users and exit criteria on record.

## Oracle vectors

- Restore: backup epoch 4, live/ledger epoch 7 -> restored epoch 8, revoked user still denied; positive access proven before revoke/backup (no vacuous all-deny). Clean host with backup ledger only -> QUARANTINE_RECONFIRM, all non-admin access denied until reconfirm.
- Inventory: any file outside the allowlist, any hash/byte mismatch, any testsupport/tests member, any dev path or credential canary = fail. Tampered GGUF or manifest = plain refusal, no download.
- Size: package bytes above the frozen budget = fail unless PM-approved. Interrupted backup/restore/promotion leaves the last valid state.
- Pilot answer key derives from independent synthetic data, never app output.

## G10-PILOT — human-only Stage 1 (not a builder step)

Starts only after the owner approves in `W/G10-PILOT-RECORD.md`: named actual users, duration, exact task list, data scope, tested hardware ceiling, numeric exit bars (proposed: zero wrong numbers, zero leaks/security/offline violations, correct refusals, measurable unassisted task completion; owner sets time/utility thresholds BEFORE outcomes; `13_USER_DISCOVERY.md:154-165` figures are proposals only), stop rules and a named support owner. Record completion, assistance, errors, answer/citation/refusal outcomes and incidents without customer text. Owner signs the decision in the same file; agent walkthroughs never substitute. Stage 2/3 each need their own gate.

## G10 row mapping

| Kit item | Evidence / HOLD condition |
|---|---|
| Clean extraction (CORE-PACK-01) | Stripped-PATH clean-profile proof; any developer/runtime/network prerequisite = HOLD |
| Hashes; dependency inventory (TEAM-PACKAGE-01) | Anchor-verified archive/members/GGUF; independent allowlist, licences/notices, wheel tags, bytes under budget |
| Rollback | Prior release works with compatible state, revocations survive; missing = HOLD |
| User guide | Bundled offline guide with index/glossary |
| Backup/restore | Encrypted snapshot, exact state checks, wrong-key/corruption refusal, quarantine/revocation vectors |
| Support/incident | Named person, local record, safe export |
| Real client acceptance (CORE-REPORT-01) | G10-PILOT-RECORD signed by owner; absent users/decision = HOLD |
| Admin/network changes | Any elevation/firewall/share/certificate/internet requirement = HOLD |

## OWN-10 settings

Reuse `app.deployment_mode`=single_pc (locked), `refresh.host_mode`=catch_up_on_wake, `privacy.mask_customer_data`=true, local-account keys, `backup.daily_time`=03:30, `backup.keep_count`=14 [1,365], `logging.keep_days`=30 [1,365], G7/G9 limits. `backup.folder` gets the user-profile default and removable-drive help per the OD-06 ruling. New app-data/release-retention/support-export keys (only if needed) carry full metadata before code; no hidden launcher limits; settings page = G8.

## Review plan

Two auditors from different families (GPT Sol + agy Claude Sonnet; replace a same-family seat with `opencode-go/qwen4-max`) plus one result challenger, at least one seat other-family from every builder. No model checks work it planned, built or touched (v1 planner not eligible as challenger). Reviewers do not run commands; RUN REQUESTS go to Luna/Hydrogen.

## Build order and merge order

Shared files: `R/pyproject.toml`, `R/manifests/offline_manifest.json`, `R/tools/manifest.py`, `R/engine/config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml`, `K/docs/contracts/PUBLICATION_CONTRACT.md`. G10 builds only after G3-G9 are merged: g5-build, G4, G6, G7, G9, G8 in that order, then G10 in its own worktree; no concurrent writers. Final stamp names the tested package and separately links the human pilot record.

## BACKLOG (not gate-blocking)

Excluded from POC (post-POC): Network-share replication (BL-G9-01); MSI/installer; auto-update; Stage 2/3 deployments; deterministic byte-identical builds; installer polish and extra support tooling; GUI uninstaller wizard.

## Challenge findings -> resolution (every v1 GATE-BLOCKING)

| v1 finding (Neon) | v2 closure |
|---|---|
| 1 OD-06 vs OWN-19 backup | Contract OD-06 ruling (user-writable local path, AEAD, recovery key shown once, share replication post-POC); settings section |
| 2 DPAPI anchor + package bloat | Contract trust anchor and size budget; S-A steps 1-2; row mapping |
| 3 BL-G5-04 hedging | Gate section: G8 wires lifespan, G10 launcher calls and proves, closes at BACKLOG.md:20 |
| 4 Non-vacuous clean-host/uninstall proof | S-B steps 1 and 4 (stripped PATH, spaces+Unicode, root assertions, snapshots with sibling canary) |
| 5 ENG vs pilot, engine unbuilt | G10-ENG/G10-PILOT split; S-B backup/restore scope with RR-1 check; PUB-P4-010 guard (S-B step 5) |
| 6 Dependency realism, shared-file order (improvement) | Contract archive exclusions; build order and merge order |

## Exit and RUN REQUESTS

Exit (ENG): source/artifact/CI identities; independent inventory/licence/size/model pins; clean-profile logs/screenshots; offline child-process evidence; rollback/backup/restore/uninstall/startup-wake results; guide/settings coverage; review dispositions. Exit (PILOT): signed G10-PILOT-RECORD. Builders run affected modules only; full suite on private Windows CI. Plan only: no implementation, install, pilot invitation, kit edit, commit, push or closure authorized here.
RR-1: confirm G3-G9 merged SHAs, whether AEAD backup/recovery key/ledger/QUARANTINE_RECONFIRM exist in `R/engine/`, BL-G5-04 wiring in G8. RR-2: measure runtime/GGUF/G6/G8 sizes, verify licences/hashes, run `manifest --verify` on an empty-keyring profile; PM freezes the size budget. RR-3: provide a standard-user test backup destination (local/removable). RR-4: owner supplies pilot users, tasks, thresholds, support owner, host. RR-5: authorized worker runs frozen proofs and CI.
