# Decisions Log

Sources: [OWNER_DECISIONS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md), [REUSE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md), and session rulings (2026-12-14).

## Owner Principles (2026-12-14 — Binding)

- **P1:** 100% offline at runtime (no external APIs; human-staged downloads outside runtime remain allowed). Supersedes private-LAN model (D22), one-shot site import (Q04), and external GPT comparison (Q16/OWN-05) runtime allowances.
- **P2:** Domain-agnostic builder; `contact_center_wfm` is only the first use case / test pack (no core special-casing).
- **P3:** Scheduled per-source refresh is critical (`refresh.mode: scheduled`, per-source schedule, max age, retries, `fail_closed` stale behavior; proven at G5).
- **P4:** Staged rollout: (1) WFM team pilot → (2) contact center → (3) whole company, each as a separate G10 gate with named users and owner-defined exit criteria.
- **OWN-09:** Approved lighter **Tier-S** review path (5 AI steps) for small/use-case tasks not touching data, ACL/security, dependencies, offline, permissions, packaging, UI, or gate exits. Big/risky work keeps full Q28 (**Tier-F**). `tools/check_review_record.py` validates Tier-S records (`tier: S`) since 2026-12-14 (`29cc413`, hardened in `setup-final-fix`).
- **OWN-10 (2026-12-14, Owner-Approved, Binding):** App configured and run by a non-technical admin; zero hard-coded values (every parameter, threshold, schedule, path, and label editable on an in-app settings page with current value, default, recommended value, plain-language hover help, and validated safe range; locked safety floors shown read-only with explanation); built-in manual with index and glossary covering every feature and setting; simple UI.
- **OWN-11 (2026-12-14, Owner-Approved, Binding; resolves `OD-03`):** Refresh host mode is an admin setting (`refresh.host_mode`). Default `catch_up_on_wake`; option `always_on_host` on the settings page with hover help.
- **OWN-12 (2026-12-14, Owner-Approved, Binding):** No fake/stub model. A very small real model (~0.5B quantised GGUF, ~400 MB) runs locally on the dev PC via `llama-server` on `127.0.0.1` (slow answers acceptable). Core engine unit tests need no model. Answer quality is judged on synthetic data (optionally a cloud model with synthetic kit data only), and the final offline proof is on the high-spec PC. G0 measures the dev PC and picks the model, with licence and SHA-256 per `D-REUSE-02`.
- **OWN-13 (2026-12-14, Owner-Approved, Binding):** Test infrastructure: GitHub Actions on a private repo (Windows runner) as a clean-PC check from G1 (needs owner's OK before the first push); Google Colab only for answer-quality checks with synthetic data; real target PCs remain the final proof.
- **OWN-14 (2026-12-15, Owner-Approved, Binding; refines P1):** "Offline" means **NO internet ever**; admin-approved company-internal services on the company LAN are allowed. Admin setting `model.source`: `local` (default) | `company_model_api` | `local_first_with_company_fallback`. Company host on `network.allowed_hosts`, API key in Windows vault (`keyring`), TLS required, "Test connection" button, ACL applied before sending context, audit log records what was sent where.
- **OWN-15 (2026-12-15, Owner-Approved, Binding; refines `OWN-11`):** **NO web hosting on the company network (IT forbids it); engine binds strictly to `127.0.0.1` only (no LAN web server, no LAN HTTPS).** Installed on ONE shared PC, "build for both, decide with IT later" (`OD-08`, before P4 Stage 2): **(A) Remote Desktop (`shared_pc_remote_desktop`, preferred & most secure)** or **(B) Run-from-share (`shared_pc_run_from_share`: read-only/immutable SQLite generations only, refresh/publish only on shared PC, mandatory IT-set per-role NTFS folders or refuse to start with `MSG-OFF-07`, per-PC local vault, zero SQL creds on user PCs, never live SQL)**. Admin setting `app.deployment_mode`: `single_pc` (Stage 1 default) | `shared_pc_remote_desktop` | `shared_pc_run_from_share`. `refresh.host_mode` stays `catch_up_on_wake` for `single_pc` (recommend `always_on_host` on shared PC).
- **OWN-16 (2026-12-15, Owner-Approved, Binding; affirms D5):** English-only questions in v1 (Arabic data supported); plain refusal message `MSG-SEM-05` for non-English questions.
- **OWN-17 (2026-12-15, Owner-Approved, Binding; updates D6):** Masking of customer personal data is an admin setting, **ON by default (`privacy.mask_customer_data: true`)**, with a privacy warning confirmation on disabling.
- **OWN-18 (2026-12-15, Owner-Approved, Binding; refines D13):** App-managed local accounts always (no AD); add CSV bulk user import, forced password change on first login (`auth.force_password_change_on_first_login`), and admin password-reset screens.
- **OWN-19 (2026-12-15, Owner-Approved, Binding; refines `OWN-15`, `OD-07`, `OD-08`):** **Zero IT / PC-admin requirements for the POC.** IT approves nothing until the POC is ready. POC is strictly `single_pc` deployment run as a standard Windows user (zero remote desktop, share/NTFS permissions, firewall rules, certificates, MSI/driver installs, or admin rights). Shared-PC modes (`OWN-15`, `OD-08`) and `OD-07` firewall stay **designed-for / `post-POC` only** (`app.deployment_mode` locked read-only to `single_pc` during POC). Egress proofs use standard-user methods (`psutil` connection table, app audit log, socket-guard logs; zero `pktmon`/elevated capture). Any POC feature/test/proof needing IT or admin = automatic audit **FAIL** (`ENFORCEMENT.md` §3, `ENF-NOIT-012`, `CHECKS.md` Check 12).

## Owner Q1–Q5 Answers (2026-12-14)

- **Q1 (Hardware):** Run G0 on dev PC first, then owner's low-spec PC; request high-spec PC later (Mac mini 64 GB in older docs is non-binding).
- **Q2 (Offline staging):** Download/stage models and weights once outside runtime; run 100% offline at runtime.
- **Q3 (Question pattern):** Generic question pattern tested with WFM + retail pairs (supports P2 domain-agnosticism).
- **Q4 (Test data):** Use kit test data (`poc/` synthetic fixtures) first.
- **Q5 (Go/no-go authority):** Owner is final judge of correctness and pilot acceptance; engineering proposes go/no-go bars.

## Binding PM Reuse Decisions (`D-REUSE-01..06`, 2026-12-14)

- **D-REUSE-01 (SQL driver):** `pymssql 2.4.8` default read-only SQL Server driver (no admin); `pyodbc` only if IT pre-installed MS ODBC 17/18.
- **D-REUSE-02 (Offline weights & zero egress):** Stage all weights/models (`fastembed` + `bge-m3`, `docling`/`rapidocr`, GGUF) once with SHA-256 + licence; runtime enforces `HF_HUB_OFFLINE=1` and zero-egress test.
- **D-REUSE-03 (Search & vector store):** Ship SQLite FTS5 first; G0 inventories `lancedb 0.42.1` Windows wheel/licence only; pre-filter ACL, delete/tombstone, and crash checks gate G6 entry.
- **D-REUSE-04 (Local LLM runtime):** `llama.cpp` `llama-server` on `127.0.0.1` (user-started LM Studio allowed as OpenAI-compatible loopback alternative) with JSON-schema/GBNF constrained decoding.
- **D-REUSE-05 (Packaging, UI & refresh host):** `python-build-standalone` + FastAPI/Jinja2/local `htmx` loopback UI (`127.0.0.1`). Refresh uses per-user Windows Task Scheduler + in-app `APScheduler`; always-on host deferred to P4 company stage.
- **D-REUSE-06 (OS connection-table monitor, 2026-12-14):** `psutil 7.0.0` (BSD-3-Clause, wheel staged per `D-REUSE-02`) scanning engine PID and managed child PIDs (detect-and-kill watchdog).
- **PM Technical Rulings (2026-12-15, `stamp-fix`):**
  - **DBA load caps (`OWN-10`):** `sources.query_timeout_sec` (default `30`), `sources.max_rows` (default `50000`), `sources.max_concurrent_queries` (default `2`).
  - **Admin screens (`ACCESS_CONTRACT.md` §6):** added Health page, "What the app knows" (business profile), Exception list, and Rating review list.
  - **Chat file uploads (`OI-33`):** DEFERRED past G8; Attach button hidden.
  - **Slow-answer UX & model failure (`B6`):** streaming progress, job-queue position, Cancel button, `model.request_timeout_sec` (`60`), `model.pending_queue_max` (`8`), `model.malformed_output_retries` (`1`), and plain messages (`MSG-OFF-05`, `MSG-OFF-06`, `MSG-SEM-06`).
  - **Offline charts & Excel export (`REUSE_MAP.md`):** bundled `Chart.js 4.4.7` (MIT, zero CDN) + `openpyxl 3.1.5` (MIT).
  - **Platform reuse check (`PLATFORM_REUSE_CHECK_2026-12-15.md`):** added BORROW DESIGN references (`WrenAI` MDL/validation, `Cube` `access_policy`, `RAGFlow`/`Onyx` ACL prefilter, `AnythingLLM` Windows packaging, `Malloy`, `Boring Semantic Layer`) labelled as design references only; corrected `MindsDB` licence (`MIT`) and `Vanna` archive status.

## Process & Team Overrides (2026-12-14)

- **B2 before G0:** Owner decision overriding gate-by-gate order so `WO-B2a` (3 WFM plugins) ran before G0 (`WO-B2a-scope.md:5`).
- **Model ladder rule:** Workers follow `Gemini Hydrogen → DeepSeek free → GLM/DeepSeek-pro → GPT Luna → claude-alt/main Sonnet` (Sonnet main account is last resort; if used, Claude Sonnet/Opus cannot audit/challenge that task).
- **Reviewer rule (owner, 2026-12-14):** Reviewers, auditors and challengers only read and judge (read-only viewing commands allowed); all running (tests, scripts, probes) goes to GPT Luna or agy Hydrogen through RUN REQUESTS.
- **Setup batch order (owner, 2026-12-14):** all pending setup items in one round with no review; a full re-audit of the project base comes later. K2 final checks (round-3 re-audit, challenger, client_proxy, area_manager) are deferred to that re-audit.
- **Owner decisions `OD-01..OD-07` (Resolved) & `OD-08` (Open Before P4 Stage 2):**
  - `OD-01`: DB note/comment fields searchable as per-source admin setting (`sources.index_db_free_text`), default OFF; privacy warning + ACL scope + retention/deletion rules required; ON for synthetic dev tests.
  - `OD-02`: pilot users and exit criteria decided at G10; PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off.
  - `OD-03`: resolved by `OWN-11` / `OWN-15` (`refresh.host_mode`, default `catch_up_on_wake` for `single_pc`, recommended `always_on_host` for shared PC).
  - `OD-04`: `pymssql` SQL user/password, no IT install.
  - `OD-05`: snapshot-bounded access up to `max_age_hours`, then blocked; `"latest"` always refused.
  - `OD-06`: backups and `revocation_ledger.jsonl` go to a company network folder with app-level AEAD encryption (DPAPI + separate-custody offline recovery key per `B3`); share host on LAN egress allow-list; queue + warn if unreachable, NEVER fall back to an unencrypted local copy.
  - `OD-07`: strictly `post-POC` (`OWN-19`): OS firewall rules optional at company rollout Stage 2+; zero IT/admin tools or elevated capture in POC; standard-user app egress guard + `psutil` + audit logs always on.
  - `OD-08` (**OPEN — `post-POC`, Owner + IT, before P4 Stage 2**): POC is `single_pc` only (`OWN-19`); `post-POC` choose shared-PC access mode under `OWN-15` (Mode A `shared_pc_remote_desktop` [preferred] vs Mode B `shared_pc_run_from_share` with IT-set per-role NTFS folders; no LAN web hosting).
- **Token flow (`11_TOKEN_FLOW.md`):** BINDING, approved by the owner 2026-12-14.
- **K2 closure (owner order 2026-12-14):** `client_proxy` and `area_manager` steps are covered by the final challenge (`WORK_ORDERS\final-challenge.md`) plus the `challenge-fix` commit; `WO-K2` is CLOSED when that commit lands.

- **Lean quality bar (owner, 2026-12-21, applies to G3-finish through G10):** a gate is DONE when it meets the kit gate criteria (`V6_2_GATES_G0_G10.md`) + no wrong numbers + no data/privacy leaks + no security holes + offline-only + `OWN-10` admin simplicity. All other review findings go to `PROJECT_HQ/BACKLOG.md` (with file:line) and never block. Reviews run once per gate (one other-family audit + one result challenge, new short sessions), findings tagged `GATE-BLOCKING` or `BACKLOG`; one fix round, then a verify-only re-check (round 2 only if a blocker is still demonstrated). Builders run only affected test modules; the full suite runs on GitHub Actions CI. One manager; builders take whole-gate vertical slices after a reuse scout. Load order (owner, 2026-12-21): GPT → agy → claude-alt → main account (manager only); rule A7 and never-self-review stay.
- **RAG research review (2026-12-21, `REVIEW-rag-paper-2026-12-21.md`):** REJECTED DIN-SQL/DAIL-SQL multi-call chains, HyDE, Self-RAG, offline RAGAs — too heavy for the ~0.5B local model or cloud-only. Adds recorded as BL-PLAN-G7/G8/POSTG7 backlog; G4 build adds label-confusion, multi-part, noise and conflicting-source acceptance tests.
- **G6/G9 plans v2 stamped (2026-12-21):** G6/G9 plans v2 stamped (`WO-G6-DOCS-STAMP.md`, `WO-G9-SEC-STAMP.md`). G9 signed session tokens use Python stdlib `hmac`+`base64`+`json` (no `itsdangerous` dependency). G6 OCR off; reranker stays disabled until the G7 hard gate.
- **2026-12-22 — G4:** MSG-SEM-07 (undeclared parameter) and MSG-SEM-08 (unknown column type, fail closed) RESERVED; texts in WORK_ORDERS/G4-NEW-MSG-IDS.md; top PM option A; strings file edited only by the G4 builder.
