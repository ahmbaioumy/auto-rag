# WO-G8-UI — Simple English administration and answers (plan v2)

Status: proposed plan; implementation requires the applicable PM stamp and separate authorization. Gate G8; Tier-F; Lean bar, 2026-12-21. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `W\` = `PROJECT_HQ\WORK_ORDERS\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/V6_2_GATES_G0_G10.md:15,21` (G8 row, human study); `K/docs/REUSE_MAP.md:24,26-29,60-74`; `K/docs/contracts/ACCESS_CONTRACT.md` (ACC-ADMUI-020, ACC-SCOPE-021, ACC-BOOT-022, ACC-BULK-023, ACC-MASK-024; screens §§ lines 112-149,199-203); `K/config/config.schema.yaml`; `K/config/strings.en.yaml`. Confirm active line mappings before implementation.
- **Project sources:** `CLAUDE.md`; `PROJECT_HQ/07_DECISIONS_LOG.md` (OWN-10/14/15/17/18/19); `PROJECT_HQ/BACKLOG.md:20-23` (BL-G5-04, BL-PLAN-G8-01, BL-PLAN-G8-02) and `:17` (BL-G5-01); `PROJECT_HQ/WORK_ORDERS/REVIEW-rag-paper-2026-12-21.md:36-40`; `W/WO-G4-QA-plan-v2.md`; G5 refresh contract; `W/WO-G6-DOCS-plan-v2.md`; `W/WO-G9-SEC-plan-v2.md`; `W/WO-G7-PERF-plan-v2.md`; v1 plan + Neon challenge (`run-G8-plan`, `run-G8-planchal`); PM rulings. (The v1 statement that BACKLOG holds only BL-G3-01..09 was stale and is dropped.)
- No skills authorized. **UI stack:** FastAPI, Uvicorn, Jinja2, htmx (vendored file), python-multipart (+ starlette, click, h11, markupsafe transitives). **No itsdangerous:** signed tokens use stdlib `hmac` per G9 v2. Chart.js and openpyxl are BACKLOG, never staged by G8.
- **Builder lanes:** PM records eligible builders; oracle author is not the builder; A7: GPT Luna never builds oracle-checked code it planned.
- **Review/Lean bar:** two builder sessions S-A/S-B; 2 auditors + 1 result challenger; GATE-BLOCKING vs BACKLOG; one fix round then verify-only; PM final judge.
- Standard-user single_pc, zero IT/admin, local accounts, masking ON, English-only questions (`MSG-SEM-05`), real pinned ~0.5B GGUF, `127.0.0.1` only, zero internet at runtime; synthetic/owner-dummy data only.
- Backup approved kit edits to `_backup_before_G8/`; validate with `build_v64_bundle.py --check` only; never run `build_golden.py` / `run_core_harness.py`; preserve unrelated changes.

## Gate, scope trim and boundaries

IN (kit G8 rows only): bootstrap/login/users (CSV import, forced first-login change, admin reset, lockout); connect/test/build; ask with citations, one source line, thumbs, progress/Cancel/plain errors; first-run, schedule, scope and model-import wizards; settings page; built-in manual/index/glossary; minimal read-only Health, "What the app knows" summary and Rating Review; owner/user study.
OUT/BACKLOG: chat uploads/Attach, charts (Chart.js), Excel export, Policy Preview simulator, filterable Audit Log viewer, interactive Exception List resolution (read-only count only), full knowledge explorer, dark mode/polish, free-text rating notes, general dashboards.
DONE = G8 kit criteria + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Missing required evidence = HOLD.
**G7/G8 (no cycle):** G7 delivers its schema keys + manual entries (its S-A merged first); G8 builds the settings page and its exit DOM test covers every key including every G7 key. G8 does not wait on G7 results.
**G8/G9:** G9 owns engine auth/session/lockout/bootstrap and the first-login engine flag; G8 consumes them and owns the HTTP route-level wall and tests. G9 S-A (auth_acl.sqlite) must be merged before G8 S-A; RR-1 confirms, else HOLD. G8 secures every new HTTP surface itself.
**BL-G5-04:** the G8 app lifespan owns `RefreshScheduler.run_startup_or_wake()` and shows stale/catch-up/last-success/next-run status; failed refresh never advances success time. G10's launcher only calls the G8 entrypoint and proves sleep/wake on a clean profile.
**Config boundary:** every new G8 operational setting goes in `K/config/config.schema.yaml` (full OWN-10 metadata, page, manual); `R/config/g1_config.yaml` stays internal path/plumbing anchors only.

## S1 step 1 — dependency gate (before any UI code)

OWN-23 reuse scout + PM approval of the UI stack closure: exact versions, licences (expected MIT/BSD), transitive set, wheel tags, SHA-256, byte sizes, Windows cp312 offline wheels, htmx version/hash/licence vendored under `R/ui/static/`; update `R/manifests/offline_manifest.json` and `R/requirements-ci.txt` only after approval. Map listings are not proof of staging. No CDN link, web font or remote asset ever; system font stack only.

## G8-UI-CONTRACT.md (frozen before S-A)

Route/action authorization matrix; request/response shapes; answer/evidence IDs; status/message IDs; settings save/apply/restart behaviour; ratings schema; source-line strings; lifespan ownership. Sessions/CSRF on every mutation; strict Host/Origin; escaped templates; safe citation links; no CORS; no arbitrary file paths/remote fetch; secrets never in HTML/URLs/logs/storage. Answers consume G4 verified output (no browser-generated numbers), G6 exact quotations/locators incl. Arabic-English, G5 handoff/freshness/ACL; latest always refuses; historical age <= max_age_hours labelled; recheck principal/ACL before release; progress never shows unverified tokens. Queue/cancel from G9 (no second queue). Schedule wizard emits only validated `HH:MM` or a valid 5-field cron built from choices, never typed cron (BL-G5-01).

## S-A — Contract, oracle, administration slice

Files: `W/G8-REUSE-SCOUT.md`, `G8-UI-CONTRACT.md`, `G8-MANUAL-DRAFT.md`; `R/tests/fixtures/g8/**`; `R/testsupport/g8_oracle.py`; `R/tests/test_g8_*.py`; `R/ui/{app,routes,forms}.py`, `R/ui/templates/**`, `R/ui/static/**`, `R/ui/manual/**`; coordinated `R/engine/config.py`, schema/strings, `R/tests/test_literal_scan.py`.
1. Freeze independent oracle cases before product code; oracle imports no product rendering/auth/verifier/settings helpers. Inspect actual merged services first.
2. **`ConfigService.schema_metadata()`** (read-only, in `R/engine/config.py`): returns per key admin_label, description, help, default, recommended, range/allowed, group, tier, locked + reason, secret flag. The page reads only this API, never the YAML directly (BL-G3-07).
3. **Settings page** renders 100% of keys (Basic and Advanced) with current value and all metadata; validates server-side (ranges, locks, nested values, forged POSTs); shows restart-required vs immediate. **OWN-17:** a POST setting `privacy.mask_customer_data=false` is rejected unless the confirmation field is present; warning text from strings; the change is audited.
4. **OWN-18:** auth middleware blocks every route except `/change-password` and `/logout` while `must_change_password` is true (API and UI). CSV import: in-memory streaming parse, no plaintext password written to disk, atomic all-or-nothing validation (length >= 12, valid role, no duplicates), reset invalidates prior sessions; last-admin and lockout preserved from G9.
5. Connect/test/build, first-run, schedule, scope and model-import wizards with no typed code/cron/SQL; scope uses typed policy interfaces and refuses empty selection; model import verifies staged licence/hash, never downloads. Manual/index/glossary written alongside every form.
6. **Scans:** extend `test_literal_scan.py` (or a G8 scan test) to `R/ui/**/*.py` (operational literals, IPs, URLs, inline user strings) and `R/ui/templates/**` + `R/ui/static/**` (zero `http://`, `https://`, protocol-relative `//`, external `@font-face`/`@import`, CDN references; user text comes from `strings.en.yaml`).

## S-B — Answers, status, feedback, whole-gate proof

Files: S-A files; `R/ui/answers.py`, `R/ui/feedback.py`; `R/proofs/prove_g8_ui.py`; `W/G8-USER-STUDY.md`, `G8-EVIDENCE.md`; BACKLOG.md carry-in reconciliation.
1. Integrate real G3-G6 services and the pinned GGUF; render verified answers/citations, refusals, refresh health, safe progress/Cancel, knowledge summary, Rating Review.
2. **BL-PLAN-G8-01 thumbs:** one current vote per (principal, answer ID), replaceable, no cross-user read for non-admin, stored row = {principal_id, answer_id, rating, timestamp} only (no question text, no free-text note); zero outbound traffic on vote; Rating Review shows masked content only.
3. **BL-PLAN-G8-02 source line:** one fixed format from `strings.en.yaml`: `MSG-UI-SRC-01` = "Source: {label}, {locator}, {version_or_date}, data age {age}." (one per permitted source, same shape for SQL, identifier, text and mixed answers); `MSG-UI-SRC-02` = "Source: none used." for refusals. Never "live"; never invents provenance; hand-authored expected strings with a frozen clock.
4. **Real-process proof:** launch the actual server process; psutil listing shows only 127.0.0.1 listeners on `network.engine_port` and a non-loopback host override fails closed; every HTML response carries `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'`; run with egress_guard active from process start; crawl all routes/CSS asserting zero external URLs and zero guard-recorded attempts (no CDN/web-font fetch).
5. G5 carry: change schedule/max-age through the UI, save, restart, show actual scheduling/freshness effect; lifespan wiring (BL-G5-04) exercised across restart.
6. Owner runs the human study (below); engineering readiness recorded separately; G8 HOLD until human evidence passes.

## Oracle vectors

- Records 12.50 + 7.50 = 20.00 authorized; excluded 900.00; exact allowed citations. Source line (frozen clock 2026-12-22 08:00): SQL answer from `sales_demo` saved 2026-12-20 08:00 -> "Source: Sales demo table, table sales_demo, saved 2026-12-20 08:00, data age 2 days."; mixed answer -> two lines in the same shape; refusal -> "Source: none used."
- Freshness: age exactly at limit -> labelled historical answer; just over/unknown -> refusal; `latest` -> `MSG-REF-01`; positive access asserted before revoke/delete/reset.
- CSV: 3 valid users -> count 3; one 11-character password -> 0 imported; duplicate username -> 0 imported; unauthorized import/reset -> rejected; canary password bytes absent from the whole app-data tree; forced-change user calling `/ask` or any API route -> redirected/denied, `/change-password` works.
- OWN-17: forged POST `mask_customer_data=false` without confirm -> rejected, value unchanged; with confirm -> saved and audited; mask ON hides synthetic email/phone/customer-ID canaries in answer, citation, source line and Rating Review; vote user A then user B cannot read it; vote up then down -> one row (down).
- Settings: DOM count = `len(schema_keys)` > 0 (non-vacuous); fixture schema with one missing `help` -> test fails; every key + feature found in manual, index, glossary. ACC-BOOT-022 (standard user, no second OS user): unauthenticated loopback HTTP returns 0 token bytes; token file owner SID/DACL checked by test.

## G8 row mapping

| Kit item | Evidence / HOLD condition |
|---|---|
| Connect, test, build, ask; status/citations | End-to-end with real services/model; independent values and citations |
| Actual-user study | `G8-USER-STUDY.md` results + owner decision; proxy-only = HOLD |
| Keyboard/basic accessibility | Keyboard-only flows, visible focus, labels, error association, contrast |
| Clear setup errors; no jargon | Plain actionable errors, no secrets/false success; glossary for unavoidable terms |
| Manual/index/glossary; hidden configuration | Key-to-page-to-manual DOM matrix at 100%; hidden/bypassable control = HOLD |
| Wizards (first-run, schedule, scope, model-import) | No code/cron/SQL; save/restart proof; empty scope refused; wrong GGUF refused |

## Human study (fixed minimal task script, `G8-USER-STUDY.md`)

Owner sets participant count, time/error criteria and allowed assistance BEFORE the study. One page, same tasks for every user: T1 first-run wizard to first account; T2 connect, test and build on synthetic data; T3 ask a question and read the answer, citation, source line and give a thumb; T4 schedule wizard; T5 scope wizard; T6 model-import wizard; T7 find one setting and its manual/glossary entry. Per user and task: complete y/n, seconds, errors, assistance count, failure note; owner sign-off fields. Agent walkthroughs are labelled simulated and never substitute.

## OWN-10 settings

Reuse: `app.deployment_mode`=single_pc (locked); `auth.method`=local (locked); `privacy.mask_customer_data`=true (warning to disable); `auth.force_password_change_on_first_login`=true; `refresh.host_mode`=catch_up_on_wake; password min 12 [12,128], failed attempts 5 [3,20], lockout 15 min [1,1440], idle 30 min [5,480], absolute 12 h [1,168], `auth.bootstrap_token_ttl_min` 15 [5,60] (schema:2294); `network.engine_port`; per-source schedule/age; model/queue keys. Any new polling, pagination, import-size or display limit gets full metadata + manual before code. Locked security floors preserved.

## Review plan

Two auditors from different families (GPT Sol + agy Claude Sonnet; replace a same-family seat with `opencode-go/qwen4-max`) plus one result challenger, at least one seat other-family from every builder. No model checks work it planned, built or touched (the v1 planner is not eligible as challenger). Reviewers do not run commands; RUN REQUESTS go to Luna/Hydrogen.

## Build order and merge order

Shared files: `R/engine/config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml`, `R/tests/test_literal_scan.py`, `R/manifests/offline_manifest.json`, `R/requirements-ci.txt`, `R/pyproject.toml`, auth/answer/refresh adapters. G8 starts only after g5-build, G4 (+ kit restamp BL-G5-03), G6, G7 (schema keys + manual) and G9 S-A are merged to master; separate worktree; PM records exact SHAs; no concurrent writers. G10 follows G8.

## BACKLOG (not gate-blocking)

Items listed under OUT; CSV import polish beyond all-or-nothing; additional locales; richer exception/audit viewers; rating notes and analytics; theming.

## Challenge findings -> resolution (every v1 GATE-BLOCKING)

| v1 finding (Neon) | v2 closure |
|---|---|
| 1 Literal/asset scan excludes UI | S-A step 6 |
| 2 No real-process bind/CSP/CDN proof | S-B step 4 |
| 3 No metadata API / DOM completeness | S-A steps 2-3; oracle vectors (Settings) |
| 4 OWN-17 warning + feedback PII | S-A step 3 (confirm); S-B step 2; OWN-17 vectors |
| 5 OWN-18 wall, CSV hygiene, bootstrap proof | S-A step 4; CSV and ACC-BOOT-022 vectors; G8/G9 boundary |
| 6 Source-line drift | S-B step 3 (strings keys, fixed format, vectors) |
| 7 UI wheels unstaged, python-multipart | S1 step 1 dependency gate; no itsdangerous; Chart.js/openpyxl BACKLOG |
| 8 G7/G8 cycle | Gate section (G7 keys+manual; G8 page) and build order |
| 10 Shared-file collision with G4/g5-build | Build order and merge order; schedule wizard emits validated values |
| 12 BL-G5-04 ownership | Gate section: G8 lifespan owns it, G10 only calls |
| 9, 11, 13, 14 (improvements) | Scope trim and BACKLOG; config boundary; BACKLOG.md:20-23 cited; fixed study script |

## Exit and RUN REQUESTS

Exit: tested revision, fixture/oracle/model hashes; reuse/licence manifest; route/access matrix; answer/source-line/rating outcomes; account and UI security checks; real-process bind/CSP/egress logs; refresh/save/restart effects; settings/manual matrix; keyboard evidence; actual-user study + owner decision; review dispositions; authorized push and CI identity. Builders run affected modules only; full suite on CI. Plan only: no implementation, kit edit, commit, push or closure authorized here.
RR-1: confirm merged g5-build/G4/G6/G7/G9-S-A SHAs, actual auth/answer/refresh interfaces, shared-file ownership. RR-2: verify UI wheels/htmx/licences/hashes/bytes and the GGUF manifest. RR-3: read-only script over schema checking every key has label/description/help/default/recommended/group/tier/range-or-allowed. RR-4: authorized worker runs frozen UI tests, real-process proof and settings/restart checks on a standard-user profile. RR-5: owner supplies study participants and criteria.
