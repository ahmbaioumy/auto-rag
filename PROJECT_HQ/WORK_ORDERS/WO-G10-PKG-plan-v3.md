# WO-G10-PKG — Portable offline package and bounded pilot (plan v3)

Status: proposed plan v3; not stamped (the v2 stamp is SUSPENDED 2026-12-22); needs verification and a new stamp; implementation requires the applicable PM stamp and separate authorization. Gate G10 Stage 1; Tier-F; Lean bar, 2026-12-21; accountable coordinator: area-manager. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `W\` = `PROJECT_HQ\WORK_ORDERS\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/V6_2_GATES_G0_G10.md:17-23`; `K/docs/REUSE_MAP.md:24,26-39,60-74`; `K/docs/contracts/PUBLICATION_CONTRACT.md:140-153,196,205-218` [v3-9]; `K/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md:91,176-177` [v3-9]; `K/docs/contracts/ACCESS_CONTRACT.md:118,169,199` [v3-6] (AEAD backup, recovery key, ledger, QUARANTINE_RECONFIRM, PUB-P4-010); `K/config/config.schema.yaml` backup/logging/app sections (backup.folder at :2955). Confirm active line mappings before implementation.
- **Project sources:** `CLAUDE.md`; `PROJECT_HQ/07_DECISIONS_LOG.md` (OWN-15/18/19, OD-06 at :59, Q1); `PROJECT_HQ/BACKLOG.md` (BL-G5-04 at :20; BL-G9-01 at :34); `W/WO-G4-QA-plan-v2.md`; G5 refresh contract; `W/WO-G6-DOCS-plan-v2.md`; `W/WO-G9-SEC-plan-v2.md`; `W/WO-G8-UI-plan-v3.md`; `W/WO-G7-PERF-plan-v3.md`; v1 plan + Neon challenge (`run-G7G10-plan`, `run-G7G10-planchal`); PM rulings.
- **Reuse scout:** python-build-standalone (MPL-2.0/PSF) + offline wheelhouse; existing `R/tools/manifest.py`, llama-server (MIT), keyring (MIT/PSF), psutil (BSD-3), SQLite backup API, G3/G5 recovery. PyInstaller not primary; AnythingLLM design-reference only. New code = thin assembly, launcher, lifecycle, uninstall, support export; backup/restore code only if RR-1 shows it is absent. No new dependency without licence/transitive/offline closure, byte sizes/hashes and PM approval.
- No skills authorized. **Builder lanes:** PM records eligible builders; oracle/inventory author is not the builder; A7: GPT Luna never builds oracle-checked code it planned.
- **Review/Lean bar:** G10-ENG = two builder sessions S-A/S-B; 2 auditors + 1 result challenger; GATE-BLOCKING vs BACKLOG; one fix round then verify-only; PM final judge. G10-PILOT is human-only (below).
- **OWN-10/19:** standard user, zero IT/admin, no firewall/share/certificate setup; every new setting has full schema metadata + ConfigService proof + manual/index/glossary (`W/G10-USER-GUIDE.md`). Standard-user single_pc, masking ON, English-only questions, real pinned ~0.5B GGUF, `127.0.0.1` only, zero internet at runtime; synthetic/owner-dummy data only.
- Backup approved kit edits to `_backup_before_G10/`; validate with `build_v64_bundle.py --check` only; never run `build_golden.py` / `run_core_harness.py`; preserve unrelated changes.

## Gate, split and entry

IN (ENG): clean portable extraction/launch, complete provenance, hash-verified assets, rollback, coordinated encrypted backup/restore, bundled guide, local support/incident export, standard-user uninstall, launcher startup/resume.
IN (PILOT): bounded Stage 1 pilot with named users.
Excluded from POC (post-POC) / BACKLOG: MSI/services/drivers, auto-updaters, telemetry, cloud support, shared-PC/RDP, Stage 2/3, cosmetic packaging. [v3-9] The OD-06 company-folder backup is IN, not excluded.
DONE = G10 kit row + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Engineering readiness and human acceptance are separate records; neither implies the other.
[v3-10] Entry: G3 exit stamped; G4-G9 merged and passed (G7 full pass and envelope, G8 UI/study, G9 controls); plans or synthetic-only reports cannot substitute. G6 reranker artifacts are packaged only as G6/G7 approved; G7 eligibility, not presence, controls enablement. G8 owns UI; G10 never recreates it.
**BL-G5-04 (unconditional):** G8 wires `RefreshScheduler.run_startup_or_wake()` into its app lifespan and shows stale/catch-up status. G10 owns the packaged launcher startup/resume trigger that calls that G8 entrypoint (no second scheduler) plus the clean-profile sleep/wake/restart proof, and closes BL-G5-04 in BACKLOG.md citing the proof. G5 semantics hold: latest always refuses; known historical age <= limit allowed; unknown/expired required sources block.

## G10-PKG-CONTRACT.md (frozen and PM-stamped before S-A)

- Layout, manifest/version anchors, supported Windows/arch, entrypoint, app-data paths, writable boundaries, lifecycle, release-rollback compatibility. Immutable app/model assets separate from mutable settings/accounts/knowledge/logs; no developer credentials, sessions, real data, absolute paths, `autorag.testsupport*` or `autorag.tests*` in the archive.
- **Size budget:** PM freezes maximum compressed and extracted bytes (from RR-2 measurements across G6 weights/wheels, G8 UI stack, GGUF) before S-A; any asset beyond budget needs PM approval; every wheel/weight passes `R/tools/manifest.py` exact licence match.
- **Inside hash = damage check only [v3-8]:** the package carries `manifest_anchor.sha256`. The launcher verifies archive members and GGUF against it on every first run; it detects damage, **not** tampering (whoever changes the package can change the inside hash too). On first run it then enrolls DPAPI/keyring entries in the current user's vault. Never skip the check (`dpapi_anchors_verified: 0` is a failure); dev-PC `autorag_g0` keyring anchors are never assumed.
- **Published package hash [v3-8]:** the expected SHA-256 of the whole package file is published **separately from the package** (release record `W/G10-EVIDENCE.md`, handed to the owner by a different route than the package). `W/G10-USER-GUIDE.md` says, before extracting: run `certutil -hashfile <package file> SHA256`, compare every character with the published value, and stop if they differ. The guide copy inside the package never states the expected value.
- **OD-06, the OWNER's decision, restored exactly [v3-9]** (`PROJECT_HQ/07_DECISIONS_LOG.md:59`; `PUBLICATION_CONTRACT.md:141-145`): backups and `revocation_ledger.jsonl` go to a **company network folder** (`backup.folder`) with application-level AEAD encryption (key in Windows Credential Manager/DPAPI, tagged `key_id`, plus a separate-custody offline recovery key per B3); the share host is on the LAN egress allow-list (`network.allowed_hosts`); if unreachable, **queue the backup and warn**; NEVER fall back to an unencrypted local copy. The ledger is also kept locally and written to the share whenever reachable (`:144`). No change to the `backup.folder` default and no PUBLICATION_CONTRACT edit. The admin picks an existing company folder they can already write to; the app creates no share and changes no access rights. While `backup.folder` is not a company network folder, the app warns that backups are not yet off this PC.
- **Recovery-key provisioning and rotation [v3-9]** (`PUBLICATION_CONTRACT.md:142`): at first backup setup and on admin-triggered rotation the wizard creates an offline recovery key and requires the admin to confirm it is saved outside the backup share; never stored unencrypted on the share or in `meta.sqlite`; rotation issues a new `key_id` and keeps earlier ones in the local vault, so older backups stay restorable.
- Restore: verify hashes/audit chain; advance ACL epoch from the maximum authoritative state; replay revocations; invalidate sessions; clean host enters QUARANTINE_RECONFIRM (backup ledger never bypasses it; only the contract's verified live-ACL knowledge-only exception may); missing/wrong recovery key aborts. Rollback selects a verified compatible release and never silently downgrades live state.
- Launcher verifies runtime/model/assets before load; missing/tampered assets fail plainly: no download, repair fetch, PATH dependency or elevation. Network guards initialize before network-capable imports and cover children.

## First-run handoff contract between G8 and G10 [v3-6] (identical text in the G8 and G10 plans)

Ownership: **G8 owns** the first-run wizard and the `MSG-ACC-05` screen (`ACCESS_CONTRACT.md:169`); **G10 owns** the packaged launcher that starts them. G9 owns the bootstrap token and its checks. Sources: `ACCESS_CONTRACT.md:118`, `:199` (ACC-ADMUI-020).

1. The launcher runs as the owning Windows user, starts the G8 entrypoint bound to `127.0.0.1:network.engine_port` and waits for a ready reply. It creates no account and writes no password.
2. With zero users the app is in `BOOTSTRAP_REQUIRED`; G9 writes the owner-only `bootstrap.token` (TTL `auth.bootstrap_token_ttl_min`, default 15).
3. The launcher reads the token and sends it in a POST body to G8's setup-session endpoint. The reply is a one-time code (never the bootstrap token). [v3-R4]
4. [v3-R4] **No secret in any URL, fragment included.** The launcher opens the plain first-run page and shows the one-time code in its own window (no new dependency); the user types it on the page. The code is bound to the owning Windows user (issued only to the launcher that could read the owner-only token, shown only in that user's window), single use, expires after `auth.bootstrap_token_ttl_min`, and is checked in constant time (`hmac.compare_digest`). It allows a limited number of tries (PROPOSED: take the number from `auth.lockout_after_failures`, default 5): after 5 wrong codes only THAT code is cancelled and the launcher shows a new code. Wrong codes NEVER lock out the owner or any account and do not count toward any account's failed sign-ins. `bootstrap.token` itself is never shown.
5. G8 shows `MSG-ACC-05`; Continue creates the first administrator; the token file is deleted.
6. Refusals: [v3-R4] wrong, reused, expired, too-many-tries or missing code, or an unauthenticated client, gets `MSG-ACC-01` and 0 token bytes (ACC-BOOT-022). If users already exist the launcher opens the normal login page.
7. Proof split: G8 tests steps 3-6 with a test caller in place of the launcher, including wrong, reused, expired and too-many-tries codes [v3-R4]; G10 proves steps 1-6 end to end from the extracted package and that no code or token appears in the browser address, process command line or logs. A change to this section needs the same edit in both plans.

## G10-ENG S-A — Contract, inventory oracle, assemble package, launcher, uninstall

Files: `W/G10-REUSE-SCOUT.md`, `G10-PKG-CONTRACT.md`, `G10-USER-GUIDE.md`; `R/tests/fixtures/g10/**`; `R/testsupport/g10_oracle.py`; `R/tests/test_g10_*.py`; `R/packaging/**`; `R/tools/package_release.py`; `R/tools/manifest.py`, `R/manifests/**`, `R/pyproject.toml`, config/schema/strings only in merge order.
1. Independent author freezes the allowlist of release files/assets with expected versions/licences/hashes/bytes, mutable-state boundaries and secret/customer canaries from the inventory, not from the built archive. Red tests first: absent/tampered dependency, unsafe path, model mismatch, missing UI assets, rollback incompatibility, secret/testsupport inclusion.
2. Assemble from standalone Python, offline wheels/native DLLs, vendored htmx, licence texts and the real G0-selected GGUF (re-read the current manifest for the exact pin; G0-EVIDENCE.md:39 names qwen2.5-0.5b-instruct-q4_k_m, historical only). Record compressed/installed bytes per runtime/weight family.
3. Launcher: damage check [v3-8] then DPAPI enroll; start the G8 app; first-run handoff [v3-6]; OD-06 backup/queue/warn and key rotation wiring [v3-9]; startup/resume trigger for BL-G5-04; clean shutdown. Uninstall stops owned processes and removes only app-owned files/tasks/vault entries within verified paths, with explicit retain/export/delete choices; no forensic-erasure claim.

## G10-ENG S-B — Clean-profile proof, rollback, backup/restore, support

Files: S-A files; `R/proofs/prove_g10_package.py`; existing backup/restore paths per RR-1 (built here only if absent, non-essential polish to BACKLOG); `W/G10-EVIDENCE.md`.
1. **Stripped-PATH redirected-profile proof [v3-7]:** no Windows account is created (that needs an administrator). Run as the existing standard user on this PC with every profile folder (USERPROFILE, HOMEDRIVE/HOMEPATH, APPDATA, LOCALAPPDATA, TEMP, TMP) redirected to a new empty location; scrub PATH, PYTHONPATH, PYTHONHOME, VIRTUAL_ENV; extract into a path with spaces and Unicode; assert `sys.executable` and `autorag.__file__` resolve under the extracted root; model answer, local login, bundled UI assets; child-process offline evidence. Use test-only vault entry names and assert they were absent before the run. **Stated limit:** redirection does not isolate Credential Manager/DPAPI, the user registry or software installed for the whole PC, so this is an engineering proof only (limit accepted by top PM [v3-R5]). **The real clean-PC proof is the pilot PC**, recorded in `G10-PILOT-RECORD.md` before any pilot user starts; until then "runs on a clean PC" is not claimed.
2. Startup/sleep/wake/restart: one coalesced missed refresh, stale status kept until success, vault-unavailable refusal, clean shutdown; no claim that scheduling runs while the app is closed.
3. Rollback (including interrupted switch keeps the valid release), encrypted coordinated backup (meta/auth/audit DBs, pinned generation, ledger, hashes), same-host and redirected-profile recovery [v3-7], corruption/wrong-key refusal; [v3-9] [v3-R3] prove now with a stand-in folder: unreachable, queue, warn, encryption and restore, plus key rotation then restore of an older backup and allow-list refusal of an unapproved share (OFF-BKP-019/020). The real company share is proven at the pilot; until then that row stays **OPEN** in G10-ENG, never PASS; real-kill boundaries per G3/G5.
4. **Uninstall proof:** independent pre/post snapshot of (files, sibling non-app canary file, scheduled tasks, keyring entries, running PIDs) for retain-data and delete-data modes; canary survives; zero orphan llama-server/Python.
5. Support path: named responsible person, local incident record, safe diagnostic export (no secrets/customer text), stop/rollback/recovery steps; no automatic transmission. **PUB-P4-010 guard:** a test proves Stage 2 start is refused without named users and exit criteria on record.

## Oracle vectors

- Restore: backup epoch 4, live/ledger epoch 7 -> restored epoch 8, revoked user still denied; positive access proven before revoke/backup (no vacuous all-deny). Clean host with backup ledger only -> QUARANTINE_RECONFIRM, all non-admin access denied until reconfirm.
- Inventory: any file outside the allowlist, any hash/byte mismatch, any testsupport/tests member, any dev path or credential canary = fail. Tampered GGUF or manifest = plain refusal, no download.
- [v3-8] One changed byte in the package = published-hash mismatch, even when the inside hash was recomputed to match.
- [v3-9] Unreachable folder = 1 queued job + warning, 0 unencrypted files; after rotation a `k1` backup restores and a new backup carries `k2`.
- Size: package bytes above the frozen budget = fail unless PM-approved. Interrupted backup/restore/promotion leaves the last valid state.
- Pilot answer key derives from independent synthetic data, never app output.

## G10-PILOT — human-only Stage 1 (not a builder step)

[v3-7] The first step on the pilot PC is the clean-PC proof (published-hash compare, extract, first run), and [v3-R3] a backup to and restore from the real company share. Starts only after the owner approves in `W/G10-PILOT-RECORD.md`: named actual users, duration, exact task list, data scope, tested hardware ceiling, numeric exit bars (proposed: zero wrong numbers, zero leaks/security/offline violations, correct refusals, measurable unassisted task completion; owner sets time/utility thresholds BEFORE outcomes; `13_USER_DISCOVERY.md:154-165` figures are proposals only), stop rules and a named support owner. Record completion, assistance, errors, answer/citation/refusal outcomes and incidents without customer text. Owner signs the decision in the same file; agent walkthroughs never substitute. Stage 2/3 each need their own gate.

## G10 row mapping

| Kit item | Evidence / HOLD condition |
|---|---|
| Clean extraction (CORE-PACK-01) | Redirected-profile engineering proof + pilot-PC clean proof [v3-7]; any developer/runtime/internet prerequisite = HOLD |
| Hashes; dependency inventory (TEAM-PACKAGE-01) | Separately published package hash [v3-8]; inside damage check; independent allowlist, licences/notices, wheel tags, bytes under budget |
| Rollback | Prior release works with compatible state, revocations survive; missing = HOLD |
| User guide | Bundled offline guide with index/glossary |
| Backup/restore | AEAD backup, queue + warn, key rotation [v3-9], wrong-key/corruption refusal, quarantine/revocation vectors, all on a stand-in folder [v3-R3] |
| Real company share backup and restore | [v3-R3] **OPEN** in G10-ENG, never PASS; proven at the pilot, recorded in `G10-PILOT-RECORD.md` |
| Support/incident | Named person, local record, safe export |
| Real client acceptance (CORE-REPORT-01) | G10-PILOT-RECORD signed by owner; absent users/decision = HOLD |
| Admin/network changes | Any elevation, firewall, share creation, certificate or internet requirement = HOLD |

## OWN-10 settings

Reuse `app.deployment_mode`=single_pc (locked), `refresh.host_mode`=catch_up_on_wake, `privacy.mask_customer_data`=true, local-account keys, `backup.daily_time`=03:30, `backup.keep_count`=14 [1,365], `logging.keep_days`=30 [1,365], G7/G9 limits. `backup.folder` keeps its current default (`K/config/config.schema.yaml:2955`); the admin sets the company network folder on the settings page [v3-9]. New app-data/release-retention/support-export keys (only if needed) carry full metadata before code; no hidden launcher limits; settings page = G8.

## Review plan

Two auditors from different families (GPT Sol + agy Claude Sonnet; replace a same-family seat with `opencode-go/qwen4-max`) plus one result challenger, at least one seat other-family from every builder. No model checks work it planned, built or touched (v1 planner not eligible as challenger). Reviewers do not run commands; RUN REQUESTS go to Luna/Hydrogen.

## Build order and merge order

Shared files: `R/pyproject.toml`, `R/manifests/offline_manifest.json`, `R/tools/manifest.py`, `R/engine/config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml` (no `PUBLICATION_CONTRACT.md` edit [v3-9]). [v3-10] G10 builds only after G3 exit stamped and g5-build, G4, G6, G7, G9, G8 are merged and passed in that order, then G10 in its own worktree; no concurrent writers. Final stamp names the tested package and separately links the human pilot record.

## BACKLOG (not gate-blocking)

Excluded from POC (post-POC): MSI/installer; auto-update; Stage 2/3 deployments; deterministic byte-identical builds; installer polish and extra support tooling; GUI uninstaller wizard.

## Challenge findings -> resolution (every v1 GATE-BLOCKING)

| v1 finding (Neon) | v2 closure |
|---|---|
| 1 OD-06 vs OWN-19 backup | [v3-9] Superseded: the owner's OD-06 restored (company network folder, AEAD, queue + warn, rotation) |
| 2 DPAPI anchor + package bloat | Contract trust anchor and size budget; S-A steps 1-2; row mapping |
| 3 BL-G5-04 hedging | Gate section: G8 wires lifespan, G10 launcher calls and proves, closes at BACKLOG.md:20 |
| 4 Non-vacuous clean-host/uninstall proof | S-B steps 1 and 4 (stripped PATH, redirected profile [v3-7], spaces+Unicode, root assertions, snapshots with sibling canary) |
| 5 ENG vs pilot, engine unbuilt | G10-ENG/G10-PILOT split; S-B backup/restore scope with RR-1 check; PUB-P4-010 guard (S-B step 5) |
| 6 Dependency realism, shared-file order (improvement) | Contract archive exclusions; build order and merge order |

## Exit and RUN REQUESTS

Exit (ENG): source/artifact/CI identities; published package hash [v3-8]; stated clean-PC limit [v3-7]; independent inventory/licence/size/model pins; redirected-profile logs/screenshots; offline child-process evidence; rollback/backup/restore/uninstall/startup-wake results; guide/settings coverage; review dispositions. Exit (PILOT): signed G10-PILOT-RECORD. Builders run affected modules only; full suite on private Windows CI. Plan only: no implementation, install, pilot invitation, kit edit, commit, push or closure authorized here.
RR-1: confirm the G3 exit stamp and the SHAs at which G4-G9 were merged and passed [v3-10], whether AEAD backup/recovery key/ledger/QUARANTINE_RECONFIRM exist in `R/engine/`, BL-G5-04 wiring in G8. RR-2: measure runtime/GGUF/G6/G8 sizes, verify licences/hashes, run `manifest --verify` with test-only vault entry names on the redirected profile [v3-7]; PM freezes the size budget. RR-3: a stand-in folder for G10-ENG; for the pilot, the owner provides an existing company network folder the standard user can write to, with its host for the allow-list [v3-9] [v3-R3]. RR-4: owner supplies pilot users, tasks, thresholds, support owner, host. RR-5: authorized worker runs frozen proofs and CI.

## v2→v3 changes

- [v3-6] First-run handoff contract with G8 (same text in both plans).
- [v3-7] No account creation; engineering proof on redirected profile folders; clean-PC proof is the pilot PC; limit stated.
- [v3-8] Inside hash detects damage only; package hash published separately; guide says how to compare.
- [v3-9] Owner's OD-06 restored, recovery-key rotation added, no default change, no PUBLICATION_CONTRACT edit.
- [v3-10] Wording "G3 exit stamped" and "merged and passed".

### Top PM rulings on v3

- [v3-R3] Stand-in folder now; real company share at the pilot; that row stays OPEN in G10-ENG.
- [v3-R4] Typed one-time setup code; no secret in any URL.
- [v3-R5] Redirected-profile limit accepted as written.
