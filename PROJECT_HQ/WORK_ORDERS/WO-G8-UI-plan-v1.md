# WO-G8-UI — Simple English administration and answers (plan v1)

Status: proposed plan only · G8 · Tier-F · PM: Opus · Lean bar 2026-12-21.
Paths: R = `autorag`; W = `PROJECT_HQ/WORK_ORDERS`; K = `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit`.
Planning evidence: file reads only; no commands, project execution, edits or runtime results. Usage reading supplied by manager: 79% five-hour / 84% weekly; this job’s forecast leaves >54% / >78%, excluding any other job requiring separate accounting.

**Plan header**

- **Kit sources:** `K/docs/V6_2_GATES_G0_G10.md:14-17,21`; `K/docs/REUSE_MAP.md:24,26-29,32-39,47-54,60-74`; `K/docs/contracts/ACCESS_CONTRACT.md:15-43,46-110,114-149,199-203`; `K/config/config.schema.yaml` and `strings.en.yaml`. Confirm active mappings and PRODUCT-ASSET authorization before edits.
- **Project sources:** `CLAUDE.md:6-23`; `PROJECT_HQ/README.md:5-21`; `PROJECT_HQ/07_DECISIONS_LOG.md:12-21,37-44,65`; `PROJECT_HQ/BACKLOG.md:7-15`; `W/WO-G4-QA-plan-v2.md:17-21,64-74`; `W/WO-G5-REFRESH-plan-v2.md:8-16,77-99`; `W/G5-REUSE-SCOUT.md:1-6`.
- **Adjacent contracts:** g5-build worktree `W/G5-REFRESH-CONTRACT.md:3-13,28`; G6/G9 and G7/G10 draft `attempt-1/result.json.finalMessage` artifacts. Drafts establish intended ownership, not completed prerequisites.
- **Reuse scout result:** ready OSS choices are FastAPI 0.168.0 (MIT), Uvicorn 0.30.3 (BSD-3), Jinja2 3.1.6 (BSD-3), bundled htmx (BSD-2), itsdangerous 2.2.0 (BSD-3), keyring 25.7.0 (MIT/PSF), stdlib SQLite/secrets and existing ConfigService, masking, audit and egress modules. Actual staged artifacts remain unverified.
- **New code:** thin routes, templates, validated forms and adapters around existing G3–G7 services; reuse approved local-account primitives. No replacement answer engine, scheduler, policy store or configuration authority.
- **Dependencies:** no new dependency without PM inspection, licence/transitive review and exact offline artifacts, versions, hashes and sizes. Reuse G6’s approved PDF/XLSX/embedding/reranker closure and mixed Arabic-English evidence; G8 selects no new parser or model library.
- **Process:** reuse scout → plan → one independent plan challenge → PM plan stamp/team card → whole-gate S-A/S-B, two builder sessions maximum → one audit + one result challenge → one fix round → verify → authorized push → private Windows CI → exit stamp.
- **Independence:** separate oracle author; no self-review; auditor/challenger independent of builder. A7: GPT Luna never builds oracle-checked code it planned. PM assigns an eligible builder; this planner does not build.
- **Safety:** standard-user `single_pc`, zero IT/admin prerequisites; loopback `127.0.0.1`; no internet at runtime; real pinned ~0.5B GGUF, no stub; synthetic or owner-dummy data; local accounts; masking ON; English-only questions with `MSG-SEM-05`.
- **Authorization:** plan only, no implementation/commit/push/closure authorized. No skills read or invoked. Back up approved kit edits; preserve unrelated work; rollback only G8 changes and preserve current authorization state.

**Scope and gate boundary**

IN: connect/test/build/ask workflow; local sign-in/accounts; first-run, schedule, scope and model-import wizards; settings page; built-in manual/index/glossary; visible job/refresh status, citations, source line and local ratings; owner-run usability study.
Include minimum Health, “What the app knows”, Exception List and Rating Review screens required by ACCESS_CONTRACT, using existing services and authorized metadata.
OUT: chat uploads/Attach button, new retrieval algorithms, enterprise identity, shared-PC deployment, cloud analytics, general dashboard expansion and cosmetic polish.
DONE = G8 kit criteria + no wrong numbers + no data/privacy leaks + no security holes + offline-only + OWN-10 admin simplicity. Missing required evidence means HOLD.
G7/G8 split: G8 implements the settings page; deliver that slice before G7 exit because G7 must prove actual page coverage and the engine literal scan. G7 closure does not establish G8 human usability acceptance.
G8/G10 split: G8 owns application UI, safe first-run handoff, no-code administration and actual-user usability; G10 owns portable distribution, packaged lifecycle/backup/restore and separately approved pilot acceptance. G8 cannot defer its first-run usability to packaging.
G9 validates integrated security/load behavior; G8 must secure every newly exposed HTTP/UI surface immediately. Later G9 work cannot excuse a G8 security hole.

**Contracts/interfaces touched**

Freeze `W/G8-UI-CONTRACT.md`: route/action authorization matrix; validated request/response shapes; answer/evidence IDs; status/message IDs; settings save/apply/restart behavior; ratings schema; source-line rendering; bootstrap handoff and refresh lifecycle ownership.
Consume G4’s verified answer/evidence output without recomputing metrics or generating authoritative numbers in browser/LLM prose; preserve G6 exact original quotations and page/sheet/cell locators, including mixed Arabic-English source data.
Consume G5 `AnswerEntrypoint.prepare`/handoff, generation, ACL and freshness contracts. POC `latest` always refuses with `MSG-REF-01`; historical known age `<= max_age_hours` is labelled and allowed; unknown/expired required sources block.
Refresh display distinguishes scheduled/running/failed/last-success/next-run and source snapshot age; failed refresh never advances success time or implies fresh data. G5’s backend remains the sole refresh authority.
Reuse ConfigService validation/persistence and `auth_acl.sqlite` runtime policy. Sequence shared config/schema/strings/auth/answer/refresh edits with owning gates; no concurrent writers.
Authorize settings/users/ratings review/build/refresh/citation access server-side; recheck current principal/ACL before release. Progress contains safe status only, never unverified answer tokens or hidden names.
Require local authenticated sessions, CSRF protection for mutations, strict Host/Origin handling, escaped templates, safe citation links and no permissive CORS; reject arbitrary file paths/remote fetches. Keep secrets outside HTML, URLs, logs and browser storage.
First-run uses the contract’s owning-Windows-user-only, expiring, single-use setup handoff; unauthenticated HTTP never reveals the bootstrap token. Provide a standard-user app entrypoint for G8 testing, later reused by G10.
Consume G9 queue/cancel limits where available; expose progress, queue position, cancellation and plain model-timeout/failure messages without creating a second queue.

**S-A — Freeze independent expectations and build the administration slice**

Files: new `W/G8-REUSE-SCOUT.md`, `G8-UI-CONTRACT.md`; `R/tests/fixtures/g8/**`, `R/testsupport/g8_oracle.py`, `R/tests/test_g8_*.py`; proposed `R/ui/{app,routes,forms}.py`, `R/ui/templates/**`, `R/ui/static/**`, `R/ui/manual/**`; narrow coordinated `R/engine/config.py` and approved schema/strings edits.
Inspect actual integrated services first: inspected master has no `R/ui/` or G4 answer-router module. Freeze actual auth/service paths and missing prerequisites before implementation; do not code against drafts as implemented services.
Independent author freezes nonempty task/access/status/settings cases and expected UI outcomes before product work; oracle must not import product rendering, authorization, numeric verification or settings-validation helpers.
Build local account bootstrap/login/logout, CSV import, first-login password change and admin reset; preserve lockout, session invalidation, default-deny roles and last-admin protection. No plaintext password retention or indexing of account data.
Build schema-driven settings with current/default/recommended values, plain hover help, safe range, group and Basic/Advanced tier; show locked floors with reasons. Validate nested settings and server-side forged submissions.
Build connect/test/build flow and first-run/schedule/scope/model-import wizards without typed code, cron or SQL; scope selection uses typed existing policy interfaces, model import verifies staged licence/hash and never downloads.
Freeze exact defaults/recommendations/ranges for any necessary new limits before implementation. Complete the built-in feature/settings manual, index and glossary alongside forms.

**S-B — Integrate answers, status, feedback and whole-gate proof**

Files: S-A files; proposed `R/ui/answers.py`, `R/ui/feedback.py`, `R/proofs/prove_g8_ui.py`; coordinated existing service adapters; `W/G8-USER-STUDY.md`, `G8-EVIDENCE.md`; `PROJECT_HQ/BACKLOG.md` carry-in reconciliation.
Integrate real G3–G7 services and pinned GGUF; render verified answers/citations, refusal messages, refresh health, safe progress/Cancel, knowledge summary and bounded exception/rating review.
BL-PLAN-G8-01: local thumbs up/down on each answer; bind one current vote to authenticated principal + answer ID, permit replacement, prevent cross-user access and duplicate accumulation. Feedback is a signal only; no automatic knowledge promotion or telemetry.
BL-PLAN-G8-02: one deterministic plain-English source-summary line per answer, with detailed citations separately. Proposed template: “Sources: {permitted source labels}; data saved {snapshot times}.” Refusal uses “Sources: none used.” Never invent provenance, omit required mixed-source attribution or label a snapshot “live”.
Close G5 carry-forward: change schedule/max-age through UI, save, restart, and demonstrate actual scheduling/freshness effects. Freeze whether G8 shell or G10 launcher owns startup/wake wiring; preserve G5 semantics and do not mark unwired behavior complete.
Run affected tests and one integrated UI proof; owner runs actual nontechnical-user tasks on the functioning app. Record engineering readiness separately; G8 remains HOLD until human evidence passes.

**Independent oracle / expected values**

Freeze synthetic records `12.50` and `7.50` with authorized expected total `20.00`, an excluded `900.00` record, exact allowed citations, forbidden-name/customer canaries and explicit refusal cases; derive expectations by hand/source inspection, never product output.
Freeze G5 boundary vectors: known age exactly limit → labelled historical answer; just over/unknown → refusal; `latest` → refusal. Assert positive permitted answers before revoke/delete/reset transitions.
Freeze settings inventory from schema plus independently enumerated runtime/label settings; compare every entry to actual page and manual coverage. Test invalid ranges, locks, nested values, persistence and restart-required versus immediate effects.
Freeze three-user CSV expected count `3`, mandatory change-before-use, reset invalidating prior sessions, unauthorized import/reset rejection, and ratings replacement without duplicate votes.
Owner approves participant count, task/time/error criteria and allowed assistance before study; measure each actual user’s completion, elapsed time, errors, assistance and task failures. Agent walkthroughs are clearly separate and never substitute.

**Acceptance mapping — one row per G8 evidence/failure item**

| Kit G8 item | Required evidence / HOLD condition |
|---|---|
| Nontechnical connect, test, build, ask; visible status/citations | Actual end-to-end tasks with real services/model, independently correct values and permitted citations; missing functional step blocks. |
| Task completion/time/error study with actual users | Owner-run task-level records, predeclared criteria and outcomes; missing human study blocks. |
| Keyboard/basic accessibility | Keyboard-only required flows, visible focus, labels, error association, readable contrast and status announcements; required task inaccessible → HOLD. |
| Clear setup errors | Missing model/vault, invalid connection/input and failed build/refresh produce plain actionable errors without secrets or false success. |
| No technical jargon | Nontechnical users understand required labels/errors/actions; unexplained terms preventing tasks block; glossary supports unavoidable terms. |
| Manual with index/glossary, every feature/setting | Complete feature/key-to-page-to-manual matrix; missing required entry blocks. |
| First-run wizard without code/cron/SQL | Owning-user bootstrap through first account and working setup; no technical command entry. |
| Schedule wizard without code/cron/SQL | Visual schedule, save/restart/runtime proof, truthful sleep/closed-app behavior. |
| Scope wizard without code/cron/SQL | Typed selection/preview/save, empty selection refused, authorized results match independent matrix. |
| Model-import wizard without code/cron/SQL | Local staged real GGUF verification/import/test; wrong/missing artifact safely refused. |
| Proxy mistaken for real user proof | Separate simulated and human records; simulated-only evidence → HOLD. |
| Unresolved task failure | Any required failed task remains HOLD after the single fix/verification cycle. |
| Hidden configuration | Every setting visible with complete metadata and valid persistence/effect; hidden or bypassable controls → HOLD. |
| Missing OWN-10 manual/index/glossary/wizard or technical typing | Explicit completeness check; any missing item or required code/cron/SQL → HOLD. |

**OWN-10 settings, risks and exit**

Reuse schema values: `app.deployment_mode=single_pc` locked; `auth.method=local` locked; `privacy.mask_customer_data=true` with warning confirmation to disable; `auth.force_password_change_on_first_login=true`; `refresh.host_mode=catch_up_on_wake`; existing per-source schedule/age, model paths/timeouts/queue, role/scope and UI labels.
Reuse account defaults: minimum length 12 [12,128], failed attempts 5 [3,20], lockout 15 minutes [1,1440], idle session 30 minutes [5,480], absolute session 12 hours [1,168], bootstrap expiry 15 minutes [5,60]. Preserve established locked security floors.
Any new polling, pagination, import-size, feedback-retention or display-limit setting requires schema default/recommended/help/safe range/group/tier plus manual/index/glossary before code; no hidden operational constants. No new setting is required merely to make feedback/source-line safety optional.
GATE-BLOCKING: wrong displayed numbers/provenance; leakage through HTML/errors/ratings/citations/logs; auth/CSRF/bootstrap bypass; missing offline assets or internet access; IT/admin dependency; misleading freshness; hidden settings; missing required wizard/manual; unresolved human task failure.
BACKLOG carry-ins: preserve BL-PLAN-G8-01/02 exactly as brief-supplied obligations; inspected BACKLOG contains only BL-G3-01..09. Carry G4/G5 settings/UI proof and G7 page dependency; unrelated G3 findings, advanced presentation and polish remain backlog with owner/rationale/file:line.
Exit evidence: tested revision and fixture/oracle/model hashes; reuse/licence manifest; route/access matrix; exact answer/source-line/rating outcomes; account and UI security checks; refresh/save/restart effects; complete settings/manual matrix; keyboard evidence; standard-user offline logs; actual-user study and owner decision; affected tests; audit/challenge dispositions; authorized push and full-suite CI identity.

**RUN REQUESTS**

RR-1: confirm merged G3–G7 revisions, actual auth/answer/refresh interfaces, dirty/shared-file ownership and G8/G9/G10 bootstrap/lifecycle handoffs; reconcile brief-supplied backlog IDs and G7 settings-first sequencing.
RR-2: verify staged UI/auth assets, exact htmx pin, licences/hashes/byte sizes and real GGUF manifest; reuse only approved G6 dependency closure. Map listings alone do not prove offline readiness.
RR-3: authorized worker freezes exact affected-test/UI-proof commands and executes real browser, settings/restart, account, bootstrap and standard-user offline checks; full suite runs on CI only.
RR-4: owner supplies actual nontechnical participants and approves task/time/error/assistance criteria before study; record outcomes and acceptance separately from agent walkthroughs.
RR-5: before each execution task, obtain fresh five-hour/weekly readings and forecast all in-flight work; another job’s usage is not covered by this planner’s forecast.
