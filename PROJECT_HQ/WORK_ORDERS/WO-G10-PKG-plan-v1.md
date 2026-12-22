# WO-G10-PKG — Portable offline package and bounded pilot (plan v1)

Status: proposed plan only · G10 Stage 1 · Tier-F · PM: Opus · accountable coordinator: area-manager.
Paths: R = autorag; W = PROJECT_HQ/WORK_ORDERS; K = AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit.

## Plan header
- **Kit sources:** K/docs/V6_2_GATES_G0_G10.md:17-23; K/docs/REUSE_MAP.md:24,26-39,60-74; K/docs/contracts/PUBLICATION_CONTRACT.md:145-169,205-218; K/config/config.schema.yaml:2915-2987.
- **Project sources:** CLAUDE.md:6-23; PROJECT_HQ/README.md:5-21; PROJECT_HQ/07_DECISIONS_LOG.md:10-21,33-44,55-61,65; W/WO-G4-QA-plan-v2.md:5-21,64-74; W/WO-G5-REFRESH-plan-v2.md:77-99.
- **Dependencies:** g5-build W/G5-REFRESH-CONTRACT.md:3-13 and R/engine/refresh_contract.py:74-129; W/run-G6G9-plan/attempt-1/result.json.finalMessage, G6/G9 drafts; PROJECT_HQ/13_USER_DISCOVERY.md:154-165 contains proposals, not owner-approved pilot thresholds.
- **Reuse scout result:** python-build-standalone (MPL-2.0/PSF) + offline wheelhouse; existing manifest verifier, llama-server (MIT), FastAPI/Jinja2/local htmx, keyring (MIT/PSF), psutil (BSD-3), SQLite backup API and G3/G5 recovery. New code = thin assembly, launcher, lifecycle and recovery integration.
- **Reuse limitations:** AnythingLLM is design-reference only; PyInstaller is not primary. Model/ONNX/parser weights remain separate assets. Actual versions, redistribution notices, native DLLs and staged sizes need manifest verification; no new dependency without licence/offline closure and PM approval.
- **Process:** reuse scout → plan → one independent plan challenge → PM stamp/team card → whole-gate S-A/S-B, two builder sessions maximum → one independent audit + one result challenge → one fix round → verify → authorized push → private Windows CI → stamp.
- **Independence/A7:** independent manifest expectations, restore/access oracle and pilot task answer key; no self-review. GPT Luna never builds oracle-checked code it planned; metric implementation remains outside its builder lane.
- **Safety:** standard-user single_pc, zero IT/admin changes, local accounts, masking ON, English questions/MSG-SEM-05, real pinned ~0.5B GGUF, 127.0.0.1 listeners, no internet runtime dependency; synthetic or owner-dummy data only.
- **Authorization:** plan only; no implementation, installation, pilot invitation, kit edit, commit, push or closure authorized. No skills read/invoked; approved kit edits require backup.

## Scope and gate boundary
IN: clean portable extraction/launch, complete artifact provenance, rollback, coordinated backup/restore, bundled guide, local incident support, standard-user uninstall and actual bounded owner-approved Stage 1 pilot.
Excluded from POC (post-POC): MSI/services/drivers, firewall/certificate/NTFS setup, shared-PC/RDP deployment, auto-updaters, telemetry upload, cloud support, production rollout and cosmetic packaging.
DONE = G10 kit criteria + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Engineering readiness and human acceptance are separate records.
Entry: integrated G3-G6 knowledge/answers/refresh/documents, G7 measured envelope, G8 UI/usability and G9 security/resource controls; plans or synthetic-only reports cannot substitute for completed prerequisite evidence.
G6/G7 split remains intact: package only approved document/embedding/reranker artifacts and configuration; G7 eligibility controls reranker enablement, not mere artifact presence.
G8/G10 split: G8 owns UI, no-code setup/settings/manual presentation and real-user usability study; G10 owns distribution, launcher/lifecycle, packaged verification and bounded pilot acceptance. Do not recreate the application UI.
Carry BL-G5-04 startup/wake wiring if shell/launcher lands here: wire the existing scheduler into real packaged startup/resume, coalesce missed runs, preserve stale status until success and prove unavailable-vault behavior.
G5 owns refresh semantics, not a second G10 scheduler: latest always refuses; known historical age <= limit is allowed; expired/unknown required sources block, including cache and mixed answers.
Stage 2/3 each require a separate owner-approved G10 gate; future user-count targets are not tested POC capacity.

## Contract/interfaces touched
Freeze W/G10-PKG-CONTRACT.md: package layout, manifest/version anchors, supported Windows/architecture, executable entrypoint, app-data paths, writable boundaries, startup/shutdown lifecycle and release rollback compatibility.
Consume existing manifest verification, ConfigService, local auth/vault, G5 publication/pinning/refresh, G8 shell and G9 process guards; sequence shared edits with their owners.
Launcher verifies required runtime/model/assets before load; missing/tampered assets fail plainly with no download, repair fetch, PATH dependency or elevated fallback.
Separate immutable application/model assets from mutable settings, accounts, knowledge and logs; never ship developer credentials, sessions, real data, absolute developer paths or testsupport.
Package rollback selects a verified compatible release and preserves current authorization; incompatible data/schema restoration fails closed or uses the approved restore path, never silently downgrades live state.
Backup captures consistent meta/auth/audit databases, pinned generation, ledger and hashes; use existing approved AEAD/vault facilities and separate-custody recovery keys, never custom cryptography.
Restore follows PUBLICATION_CONTRACT: verify hashes/audit integrity, advance ACL epoch from the maximum authoritative state, replay revocations and invalidate sessions; clean-host restore enters QUARANTINE_RECONFIRM.
A backup-time ledger never authorizes bypassing clean-host quarantine; missing/wrong recovery key aborts. Only the contract's verified live-ACL knowledge-only exception may avoid quarantine.
OD-06 requires an encrypted approved off-box destination, while schema defaults show local backups. Resolve this before build; do not silently treat the local default as approval or require new IT setup. Unreachable destination queues/warns, never plaintext fallback.
Uninstall stops owned processes, removes only app-owned files/tasks/vault entries within verified paths, and gives explicit retain/export/delete choices for user data and backups; no claims of forensic erasure.

## Independent oracle and expected values
Freeze an independent allowlist of release files/assets, expected versions/licences/hashes/bytes, mutable-state boundaries and forbidden secret/customer canaries; do not derive the expected inventory from the built archive.
Freeze synthetic positive answers/citations and denied accounts before lifecycle tests; independently enumerate expected state after backup, restore, rollback, restart and uninstall.
Restore vectors include backup epoch 4/live-or-ledger epoch 7 → epoch 8 with revoked user still denied; clean host with backup ledger only → quarantine and all non-admin access denied pending reconfirmation.
Prove correct positive access before revoke/backup transitions; no vacuous all-deny pass. Use G3/G5 real-kill boundaries for interrupted backup/restore/promotion, preserving the last valid state.
Human pilot task answers derive from independent synthetic/reference data, not app output; record completion, assistance, errors, exact answer/citation/refusal outcomes and incidents without customer text.
Package hash/provenance checks do not claim deterministic byte-identical builds unless demonstrated; bind the tested artifact to the executed source revision and CI artifact.

## S-A — Freeze package contract and assemble portable release
Files: W/G10-REUSE-SCOUT.md, G10-PKG-CONTRACT.md; R/tests/fixtures/g10/**; R/testsupport/g10_oracle.py; R/tests/test_g10_*.py; proposed R/packaging/** and R/tools/package_release.py; existing R/tools/manifest.py and R/manifests/**.
Write independent red tests for absent/tampered dependencies, unsafe paths, writable boundaries, model mismatch, missing UI assets, rollback incompatibility and secret inclusion.
Build from approved standalone Python, offline wheels/native DLLs, local web assets and licence texts; stage the real G0-selected GGUF with its exact SHA-256 and separate model licence.
G0-EVIDENCE.md:39 names qwen2.5-0.5b-instruct-q4_k_m; re-read the current manifest for exact pin/licence—historical proof is not present-artifact verification.
Use G6-approved document/embedding/reranker closure; record compressed and installed bytes for every weight/runtime family. Arabic-English mixed-source correctness must survive packaging; English-only question policy remains unchanged.
Keep runtime offline even during first run, missing-weight errors and repair guidance; guards initialize before network-capable imports and cover managed children.

## S-B — Clean-host lifecycle proof and bounded pilot
Files: S-A files; proposed R/proofs/prove_g10_package.py; narrowly owned launcher/G5 startup wiring; actual backup/restore integration paths frozen in contract; W/G10-USER-GUIDE.md, G10-PILOT-RECORD.md and G10-EVIDENCE.md.
Extract and launch on a clean target-standard Windows user profile without installed Python, developer PATH, admin rights or internet; test spaces/Unicode paths, model answer, local login and bundled UI assets.
Run actual startup/sleep/wake/restart, one coalesced missed refresh, vault-unavailable refusal and clean shutdown; no claim that in-process scheduling runs while the app is closed.
Demonstrate release rollback, encrypted coordinated backup, same-host/clean-profile recovery and uninstall using synthetic data; recovery must preserve revocations and avoid partial active state.
Pilot starts only after owner approves named actual users, duration, exact task list, data scope, tested hardware/concurrency ceiling, measurable exit bars, stop rules and named support owner.
Propose zero wrong numeric answers, zero leaks/security/offline violations, correct refusals, and measurable unassisted admin/task completion; owner sets time/utility thresholds before the pilot, not after outcomes.
Record real client acceptance separately from engineering audit/CI. Agent walkthroughs cannot replace users; missing users, approval or owner exit decision leaves G10 HOLD.

## Acceptance mapping — G10 row evidence and failure conditions
| Kit item | Required test/evidence and failure disposition |
|---|---|
| Clean extraction — CORE-PACK-01 | Fresh standard-user target profile launches complete package without developer/runtime/install/network prerequisites. |
| Hashes | Archive/member/model/runtime hashes verified before use; tampering/missing asset refuses safely. |
| Dependency inventory — TEAM-PACKAGE-01 | Complete direct/transitive/native/model inventory, licences/notices, wheel tags, hashes and bytes; no unapproved artifact. |
| Rollback | Verified prior release restores operation with compatible state; revoke/session protections survive; interrupted switch preserves valid release. |
| User guide | Bundled offline first-run, settings, model import, refresh, recovery, uninstall and troubleshooting guide with index/glossary. |
| Backup/restore | Consistent encrypted snapshot, independent exact state checks, corruption/wrong-key refusal and clean-host quarantine/revocation proof. |
| Support/incident path | Named responsible person, local incident record, safe diagnostic export, stop/rollback/recovery instructions; no automatic external transmission. |
| Separate real client acceptance — CORE-REPORT-01 | Owner-approved bounded pilot, actual named users, measured task outcomes and separately recorded owner decision. |
| Admin/network changes required | Any POC requirement for elevation, firewall/share/certificate setup or internet = HOLD; no waiver implied by packaging. |
| Missing rollback | Missing working release/data recovery evidence = HOLD. |
| No actual pilot users/owner decision | Engineering readiness alone cannot close G10; human acceptance remains HOLD. |

## OWN-10 settings, risks and exit
Reuse app.deployment_mode=single_pc locked, refresh.host_mode=catch_up_on_wake, privacy.mask_customer_data=true, local account controls, model/source paths and G7/G9 limits; show locks with explanations.
Reuse backup.daily_time=03:30, backup.keep_count=14 [1,365], logging.keep_days=30 [1,365]; reconcile backup.folder with OD-06 before declaring its default/recommendation safe.
Any new app-data/release-retention/support-export setting must have schema current/default/recommended/help/safe range/group/tier and manual/index/glossary entries before code. S-A freezes exact values; no hidden launcher limits or shell-only administration.
GATE-BLOCKING: missing offline assets/provenance, wrong model/number, secret/PII leakage, auth revival after restore, unsafe extraction/uninstall, partial recovery, runtime internet, admin dependency, missing startup wiring, missing manual/settings, unapproved or absent human pilot.
Other polish and later-stage deployment go to BACKLOG with owner/rationale/file:line. BL-G5-04 is brief-supplied; inspected BACKLOG.md has only BL-G3-01..09, so reconcile its persisted record without dropping the obligation.
Exit evidence: exact source/artifact/CI identities; independent inventory and licence/size/model pins; clean-profile screenshots/logs; standard-user offline/child-process evidence; rollback/backup/restore/uninstall outcomes; startup/wake proof; guide/settings coverage; pilot approval/results/owner decision; review dispositions.
Builders run affected modules only; full suite on private Windows CI after authorized normal push. Final stamp names the tested package and separately links human acceptance; neither may be inferred from the other.

## RUN REQUESTS
RR-1: confirm integrated G3-G9 revisions, actual shell/backup/restore paths, BL-G5-04 ownership, dirty/shared-file boundaries and release compatibility policy; absence of a prerequisite is not a package pass.
RR-2: verify current standalone runtime, GGUF SHA/licence, all G6 wheels/weights/native dependencies, archive/installed sizes and clean-target compatibility; PM reviews any new dependency.
RR-3: resolve OD-06 destination/default conflict and provide a standard-user approved backup/recovery test destination; if satisfying the contract requires new IT setup or an owner-policy change, HOLD and obtain the specific decision.
RR-4: obtain owner-approved named pilot users, duration/tasks/data, numerical exit thresholds, support owner and target host; proposed discovery-document figures are not approval.
RR-5: authorized worker freezes/runs exact affected-test/package-proof commands, real clean-profile lifecycle/offline tests and CI; verify executed source/artifact identities before stamp.
