# User & Client Discovery (Pre-Build)

**Scope:** Role-play from the client and user side before building, grounded in `CX_Knowledge_Assistant_Build_Kit` (`ALLOWED`/`RESTRICTED` docs, `OWNER_DECISIONS.md`, `PRODUCT_GAPS_2026-12-14.md`, `docs/contracts/*`, `PROJECT_HQ/01_GOAL_AND_RULES.md`). Assumptions are marked `ASSUMPTION`.

---

## A. Persona Summaries

### 1. Non-Technical Admin (Business Owner / App Operator)
- **Who & Goal:** Contact-center operations lead (not an engineer). Wants to connect SQL Server and SOP folders, set who sees what, and keep answers accurate and up to date without touching code, SQL, or terminal (`OWN-10`, `PRD.md`).
- **Realistic Day:** Checks Health screen at 08:30, reviews any overnight refresh alerts or low-rated answers, updates a role when a new team lead joins, and imports a new approved GGUF model file when IT provides one.
- **Concrete Asks & Failure Moments:**
  1. Run First-Run Setup Wizard with one-time code, connect SQL Server (`Test connection`), and press Build (`ACCESS_CONTRACT.md` §6, `PRD.md`).
  2. Pick schedules via visual clock/weekday picker (`PUBLICATION_CONTRACT.md` §3.5) and set `catch_up_on_wake` vs `always_on_host` (`OWN-11`).
  3. Use Scope Picker to limit a supervisor to two queues and preview effective access before saving (`ACCESS_CONTRACT.md` §6).
  4. **Failure (confusing setting):** Sees `graph_lambda_ambig` or `pbdkf2_iterations` on Settings; needs plain-English help, safe range, and `Reset to default` (`OWN-10`).
  5. **Failure (stale/failed refresh):** PC slept past `02:00` or vault was locked (`MSG-PUB-02`, `MSG-PUB-04`); needs one-click `Refresh now` and `Copy details for IT`.
  6. **Failure (wrong number / rollback):** Edits a metric definition or rolls back to `v003` after a bad refresh (`PUBLICATION_CONTRACT.md` §1).

### 2. WFM Analyst (Stage 1 Power User)
- **Who & Goal:** Workforce management specialist. Needs fast, exact interval/daily numbers (offered, AHT, SLA, shrinkage, staffing gaps) and trusted "why" breakdowns without manual Excel merges (`P4` Stage 1).
- **Realistic Day:** At 09:00 checks yesterday's SLA by queue and interval, compares forecast vs actual volume, exports tables to Excel, and checks SOP definitions when metrics disagree.
- **Concrete Asks & Failure Moments:**
  1. "What was yesterday's SLA and AHT on Queue X by 30-minute interval?" + Export to Excel (`PRD.md`).
  2. "Why did SLA drop yesterday?" — expects ranked drivers (volume, handle time, planning gap, attendance gap) with numbers (`SEMANTIC_CONTRACT.md` §5, `PRD.md`).
  3. "Show closing backlog over the last 7 days" — expects last value, not sum (`SEMANTIC_CONTRACT.md` §2.2).
  4. **Failure (refusal — sample vs complete):** Asks for total contacts combining a sample table and full table; gets `MSG-SEM-03` (`SEMANTIC_CONTRACT.md` §8).
  5. **Failure (wrong number / grain):** Asks for monthly target broken down by hour; gets `MSG-SEM-04` instead of a fake split.
  6. **Failure (slow answer):** Waits on a 0.5B dev model or hits `verifier.timeout_ms` (`MSG-SEM-02`, `OWN-12`).

### 3. Contact-Center Supervisor (Stage 2)
- **Who & Goal:** Team lead managing 15–30 agents (`ASSUMPTION`). Wants quick daily KPIs for their own queues/team, coaching context from SOPs, and clear explanations when targets are missed (`P4` Stage 2).
- **Realistic Day:** Checks team SLA and abandon rate before morning huddle, asks why handle time spiked, looks up an escalation SOP, and exports a team summary.
- **Concrete Asks & Failure Moments:**
  1. "How did my team perform yesterday vs last week?" (scoped to their queues only).
  2. "Why did abandon rate spike between 14:00 and 16:00?" (`SEMANTIC_CONTRACT.md` §5).
  3. "What is the official escalation rule for VIP callbacks?" (cited SOP chunk).
  4. **Failure (access denied):** Asks about another supervisor's team or payroll; blocked with `MSG-ACC-01` (`ACCESS_CONTRACT.md` §8).
  5. **Failure (stale data):** Asks for "today's latest SLA" when morning refresh failed; refused with `MSG-PUB-01` (`PUBLICATION_CONTRACT.md` §6).
  6. **Failure (missing notes):** Asks "what are customers complaining about in ticket notes?" — gets 0 results if `sources.index_db_free_text` is OFF (`OD-01`).

### 4. Company Executive (Stage 3)
- **Who & Goal:** VP/Director (`P4` Stage 3). Wants high-level trends, cross-department totals, and board-ready numbers they can trust—or a clear refusal if data is incomplete.
- **Realistic Day:** Opens app once a day before a leadership meeting, asks 2–3 summary questions, checks "How I got this" when a figure looks surprising, and exports a summary.
- **Concrete Asks & Failure Moments:**
  1. "What was company-wide revenue / SLA last month vs target?" (weighted ratio, never naive average; `SEMANTIC_CONTRACT.md` §2.2).
  2. "Why did gross margin drop in Region North?" (rate vs mix split; `SEMANTIC_CONTRACT.md` §5).
  3. Clicks "How I got this" to verify definition, date range, and data freshness (`PRD.md`).
  4. **Failure (wrong number distrust):** Sees an unverified figure or model-invented prose; blocked by `answer.number_leak_check` (`MSG-SEM-01`).
  5. **Failure (slow/timeout):** Multi-table executive rollup exceeds `verifier.timeout_ms` (`MSG-SEM-02`).
  6. **Failure (revoked mid-session):** Admin changes role scope while executive is viewing; `MSG-ACC-02` blocks export (`ACCESS_CONTRACT.md` §3).

### 5. Non-WFM Department User (Retail Sales / HR — P2 Test)
- **Who & Goal:** Retail regional manager or HR specialist (`ASSUMPTION` per `FIXTURES.md` `F1` Retail Sales). Needs domain-specific answers (store revenue, inventory, HR policy PDFs) with zero WFM assumptions (`P2`).
- **Realistic Day:** Checks store gross margin and closing inventory, searches HR/store SOPs for return or leave rules, and checks regional totals.
- **Concrete Asks & Failure Moments:**
  1. "What is the combined gross margin % across Store A and Store B?" (`SEM-RAT-002`).
  2. "What was Store 1's closing inventory over Dec 1–3?" (`SEM-ADD-001`, semi-additive last).
  3. "Summarize the Tier-2 backup/return runbook" (document citation, `ACC-ACL-002`).
  4. **Failure (access denied):** North manager queries South store or `fact_payroll`; denied with `MSG-ACC-01` (`ACC-DENY-006`).
  5. **Failure (WFM leak):** Sees WFM jargon ("queue", "AHT") in a retail build — violates `P2` (`ENFORCEMENT.md` §5).
  6. **Failure (refusal — missing join):** Combines two unlinked tables; gets `MSG-SEM-03`.

### 6. IT / Security Officer
- **Who & Goal:** Approves installation on company Windows PCs (`ADR-004`). Cares about zero internet egress (`P1`/`OWN-14`), no local admin rights, credential safety, audit logs, and model/dependency licences.
- **Realistic Day:** Reviews `offline_manifest.json` and licence list, checks `audit_events` for failed logins or egress blocks, and verifies backup encryption (`OD-06`).
- **Concrete Asks & Failure Moments:**
  1. Verify app installs and runs as a standard Windows user with zero internet calls (`OFFLINE_RUNTIME_CONTRACT.md` §3).
  2. Verify passwords/DB secrets stay in Windows Credential Manager / DPAPI (`ACCESS_CONTRACT.md` §5).
  3. Inspect append-only `audit_events` and `revocation_ledger.jsonl` (`ACCESS_CONTRACT.md` §7, `PUBLICATION_CONTRACT.md` §4).
  4. **Failure (egress attempt):** A native library or bad config tries to reach an external IP; `psutil` watchdog kills it and shows `MSG-OFF-01` (`OFF-HALT-017`).
  5. **Failure (tampered model):** Modified GGUF fails SHA-256 check at startup (`MSG-OFF-02`).
  6. **Failure (restore leak):** Clean-host restore must enter `QUARANTINE_RECONFIRM` so revoked users stay blocked (`PUB-DR-015`).

### 7. Data Owner / DBA
- **Who & Goal:** Owns the production SQL Server. Worried about heavy ad-hoc queries slowing OLTP, write risk, password-table exposure, and PII/secret columns (`D13`, `D26`, `OD-04`).
- **Realistic Day:** Provisions a read-only SQL login (`pymssql`), checks what tables/columns the app reads, and reviews query timeouts and refresh schedules.
- **Concrete Asks & Failure Moments:**
  1. Confirm 100% read-only `SELECT` queries via `sqlglot` AST guard (`SEMANTIC_CONTRACT.md` §3).
  2. Confirm `auth.users_table` and `secret` columns (hashes, gov IDs, cards) are never indexed or sent to the LLM (`D26`, `ACC-SQLE-012`).
  3. Confirm `contact_data` (phone, email) is excluded from value index and LLM prompts (`D26`, `SEM-LEAK-012`).
  4. **Failure (SQL load):** Heavy user queries or full-table scans during business hours; needs incremental refresh (`02:00`) and query timeouts.
  5. **Failure (TLS/cert mismatch):** Hostname/cert mismatch on SQL Server; app refuses insecure `TrustServerCertificate=yes` (`OFF-FWD-016`).

---

## B. Top 30 User Questions and Tasks

| # | Question / Task | Persona | Type | Supported? + Contract (`file:section`) | Priority |
|---|---|---|---|---|---|
| 1 | First-run setup: bootstrap admin, connect SQL Server, test, press Build | Admin | admin | Yes (`ACCESS_CONTRACT.md` §5.1, §6; `PRD.md` Setup) | P0 |
| 2 | Add/test read-only SQL Server connection without IT ODBC install | Admin / DBA | admin | Yes (`OFFLINE_RUNTIME_CONTRACT.md` §1.2, `OD-04`) | P0 |
| 3 | Set up users, roles, and row-level scopes via visual Scope Picker | Admin | admin | Yes (`ACCESS_CONTRACT.md` §2, §6.7) | P0 |
| 4 | Preview effective permissions (rows, columns, docs) before saving | Admin | admin | Yes (`ACCESS_CONTRACT.md` §6.3, `ACC-PREV-004`) | P0 |
| 5 | Import and verify local GGUF model (SHA-256 + licence check) | Admin / IT | admin | Yes (`OFFLINE_RUNTIME_CONTRACT.md` §1, `ACCESS_CONTRACT.md` §6.8) | P0 |
| 6 | Configure per-source refresh schedule via visual picker (no cron) | Admin | admin | Yes (`PUBLICATION_CONTRACT.md` §3.5) | P0 |
| 7 | Choose `catch_up_on_wake` vs `always_on_host` refresh mode | Admin | admin | Yes (`PUBLICATION_CONTRACT.md` §0.1, §3.1, `OWN-11`) | P0 |
| 8 | View Health page (data age, failed refresh, errors + Copy for IT) | Admin | admin | Partly (`PUBLICATION_CONTRACT.md` §6; Health screen in `PRD.md`, not `ACCESS_CONTRACT.md` §6) | P0 |
| 9 | Edit any setting with plain help, safe range, Reset to default | Admin | admin | Yes (`OWN-10`, `ENFORCEMENT.md` §3.2) | P0 |
| 10 | Roll back knowledge to previous verified version without restoring revoked ACLs | Admin | admin | Yes (`PUBLICATION_CONTRACT.md` §2.3, `PUB-REV-012`) | P0 |
| 11 | Run coordinated encrypted backup to network share & disaster restore | Admin / IT | admin | Yes (`PUBLICATION_CONTRACT.md` §4, `OD-06`) | P1 |
| 12 | Answer "What was yesterday's / last month's [KPI]?" (exact SQL, no LLM math) | WFM / Sup / Exec | number | Yes (`SEMANTIC_CONTRACT.md` §2, §3) | P0 |
| 13 | Compute weighted ratios across groups (e.g., SLA %, gross margin %) | WFM / Exec / Non-WFM | number | Yes (`SEMANTIC_CONTRACT.md` §2.2, `SEM-RAT-002`) | P0 |
| 14 | Handle stock/balance metrics (`closing_inventory`) as `semi_additive:last` | Non-WFM / WFM | number | Yes (`SEMANTIC_CONTRACT.md` §2.2, `SEM-ADD-001`) | P0 |
| 15 | Recompute `COUNT_DISTINCT` from base keys (no double counting) | WFM / Non-WFM | number | Yes (`SEMANTIC_CONTRACT.md` §2.2, `SEM-M3-016`) | P0 |
| 16 | Answer "today's latest [KPI]" via live read, bypassing stale cache | WFM / Sup | number | Yes (`ACCESS_CONTRACT.md` §3.3, `PUBLICATION_CONTRACT.md` §3.4) | P0 |
| 17 | Refuse "latest" when source is stale past `max_age_hours` (`fail_closed`) | Sup / Exec | number | Yes (`PUBLICATION_CONTRACT.md` §6 `MSG-PUB-01`) | P0 |
| 18 | Refuse finer grain than source (e.g., monthly metric by hour) | WFM / Non-WFM | number | Yes (`SEMANTIC_CONTRACT.md` §8 `MSG-SEM-04`) | P0 |
| 19 | Refuse combining sample table with complete table as a total | WFM / Non-WFM | number | Yes (`SEMANTIC_CONTRACT.md` §2.3, §8 `MSG-SEM-03`) | P0 |
| 20 | Answer "Why did [KPI] drop?" with ranked drivers + claim levels (`L1`–`L3`) | WFM / Sup / Exec | why | Yes (`SEMANTIC_CONTRACT.md` §5, `DIAGNOSTIC_VALIDATION.md`) | P0 |
| 21 | Search SOPs/PDFs/Excel and return cited spans within user's folder ACL | Sup / Non-WFM | document | Yes (`ACCESS_CONTRACT.md` §3, `ACC-ACL-002`) | P0 |
| 22 | Combine KPI numbers + cited policy/SOP text in one mixed answer | Sup / Exec | mixed | Yes (`SEMANTIC_CONTRACT.md` §2.3) | P1 |
| 23 | Show "How I got this" (definition, filters, freshness, SQL/sources) | Exec / WFM | how-to | Partly (`PRD.md` line 438; UI details not in contracts) | P0 |
| 24 | Search built-in manual, index, and plain-English glossary | Admin / User | how-to | Yes (`OWN-10`, `ENFORCEMENT.md` §3.2, `ACCESS_CONTRACT.md` §6.10) | P1 |
| 25 | Enforce row/table/column ACL (`ALLOW EXCEPT DENY`) & block unauthorized queries | Sup / Non-WFM | number | Yes (`ACCESS_CONTRACT.md` §2, `MSG-ACC-01`) | P0 |
| 26 | Exclude `secret` and `contact_data` from indexes & LLM context | DBA / IT | admin | Yes (`SEMANTIC_CONTRACT.md` §6.3, `ACCESS_CONTRACT.md` §2.3) | P0 |
| 27 | Export verified answer table to Excel (with ACL & D26 rules applied) | WFM / Sup / Exec | number | Partly (`ACCESS_CONTRACT.md` §3, §7 logs export; Excel format/D26 export rules unspecified) | P1 |
| 28 | Search DB free-text notes/comments when admin explicitly enables it | Sup / Non-WFM | document | Partly (`SEMANTIC_CONTRACT.md` §7 `OD-01`; retention/deletion UI not contracted) | P2 |
| 29 | Upload a file inside a chat for one-off Q&A without saving to knowledge | WFM / Sup | document | No (`PRD.md` line 233, 450; absent from all 5 contracts) | P2 |
| 30 | Multi-user departmental/company access over LAN with TLS (`P4` Stage 2/3) | Sup / Exec / IT | admin | No (`OFFLINE_RUNTIME_CONTRACT.md` §0.1 defers LAN TLS to separate ADR) | P1 |

---

## C. Open Questions

### (a) Owner / Business Questions (Goal, Value, People, Privacy)
1. **Stage 1–3 Pilot Users & G10 Exit Numbers (`OD-02`, `P4`):** Who are the named pilot users for Stage 1 (WFM), and what exact pass bars (accuracy %, refusal %, admin self-service %) close G10? *Why:* Gates pilot launch. *Risk:* Moving goalposts or endless pilot. *Gate:* **G10** (draft before G8).
2. **Stage 2/3 Multi-User Hosting vs Single-PC (`P4`):** Will Stage 2 (contact center) run on a shared departmental server (needs TLS + LAN ADR) or on individual PCs? *Why:* Drives auth, refresh host (`OWN-11`), and IT approval. *Risk:* Rebuilding deployment after Stage 1. *Gate:* **G8 / before P4 Stage 2**.
3. **Active Directory / SSO Timing (`D13`):** At Stage 2/3 (100+ users), can admins manage local 12-char passwords, or is AD/LDAP required? *Why:* User onboarding burden. *Risk:* Stage 2/3 adoption stall. *Gate:* **Before P4 Stage 2**.
4. **Customer Data Masking in Production (`D6`):** `privacy.mask_customer_data` defaults to `false`; will IT/legal require it `true` for contact-center or HR rollouts? *Why:* PII in result tables/exports. *Risk:* Security block at G9/G10. *Gate:* **G9**.
5. **DB Free-Text Retention Rules (`OD-01`):** What retention/deletion policy is required before an admin can enable `sources.index_db_free_text`? *Why:* Contract requires it before ON. *Risk:* Feature unusable or non-compliant. *Gate:* **G4 / G6**.
6. **Arabic Questions Scope (`D5`, `D16`):** Are English-only questions acceptable for Stage 2 contact-center supervisors, or when must Arabic questions be scheduled? *Why:* Bilingual workforce usability. *Risk:* Low adoption in Stage 2. *Gate:* **G10 Stage 1 review**.

### (b) Technical Questions (PM Decides)
1. **DBA Load Guardrails (`SEMANTIC_CONTRACT.md` §3):** What default `sql_query_timeout_sec`, `max_rows`, and connection-pool limits protect production SQL Server? *Why:* Prevents OLTP slowdowns. *Risk:* DBA revokes access. *Gate:* **G1**.
2. **In-Chat File Uploads (`PRD.md` line 233):** Are chat attachments in scope for G6/G8, and what size/type/prompt-injection rules apply? *Why:* Uncontracted attack & memory vector. *Risk:* Crash or injection. *Gate:* **G6**.
3. **Slow-Model Wait & Cancel UX (`OWN-12`):** How does the UI show queue position/streaming progress and allow cancelling a slow local LLM answer without hitting `verifier.timeout_ms`? *Why:* 0.5B–32B local models can take 10–60s (`ASSUMPTION`). *Risk:* Users think app froze. *Gate:* **G7 / G8**.
4. **Offline Charting & Excel Export Library:** Which bundled offline JS chart library and Excel writer (`REUSE_MAP.md`) render charts/exports with zero CDN? *Why:* `OFF-UI-010` bans CDNs. *Risk:* Missing feature or egress fail at G8. *Gate:* **G0 / G8**.
5. **Admin Exception List & Rating Review Screens (`PRD.md` line 255, 327):** Where do these two screens live in `ACCESS_CONTRACT.md` §6, and what settings govern them (`OWN-10`)? *Why:* Needed for admin self-improvement loop. *Risk:* `OWN-10` audit fail at G7/G8. *Gate:* **G7 / G8**.

---

## D. Gaps Between User View and Current Contracts / Plan

1. **Missing Multi-User LAN/TLS Contract for P4 Stage 2–3:** `PUBLICATION_CONTRACT.md` §5 lists Stage 2–3 as TLS + shared host, but `OFFLINE_RUNTIME_CONTRACT.md` §0.1 locks `network.engine_host` to `127.0.0.1` ("LAN requires separate TLS ADR"). *Fix:* Author TLS/session ADR before Stage 2.
2. **Missing DBA Load-Cap Settings (`OWN-10`):** Neither `SEMANTIC_CONTRACT.md` §0.1 nor `OFFLINE_RUNTIME_CONTRACT.md` §0.1 exposes SQL query timeout, max rows, or max concurrent DB queries. *Fix:* Add `sources.query_timeout_sec` and `sources.max_rows` to `SEMANTIC_CONTRACT.md` Config Key Map at G1.
3. **Missing Admin Screens in `ACCESS_CONTRACT.md` §6:** `PRD.md` lines 213, 242, 255, 327 require Health page, Business Profile / "What I know" screen, Exception List, and Rating Review List, but §6 omits them. *Fix:* Add these 4 screens + `auto_build.max_exception_questions` to contracts before G7/G8.
4. **Chat File Upload Uncontracted:** `PRD.md` lines 233, 450 include an Attach button, but no contract covers parsing, size caps, or prompt-injection isolation (`S22`). *Fix:* Either defer chat attachments past G8 or add an upload contract at G6.
5. **Slow-Answer / Cancellation UX Gap:** `SEMANTIC_CONTRACT.md` §8 has `MSG-SEM-02` for verifier timeout (5s), but no message or cancel flow for slow LLM generation (`OWN-12`) or request queuing (`PRD.md` line 95). *Fix:* Add queue/progress/cancel UX spec for G8.
6. **Arabic-Question Rejection Message Missing:** `OWNER_DECISIONS.md` D16 defers Arabic questions, but no `MSG-*` tells a user who types Arabic why it is unsupported. *Fix:* Add a plain-English refusal message in `SEMANTIC_CONTRACT.md` §8.

---

## E. Proposed Sharper Goal & G10 User-Side Success Criteria (`OD-02`)

**Proposed Sharper Goal:**
> Enable a non-technical admin—on a standard company Windows PC with zero internet access—to connect read-only SQL databases and document folders, automatically build a verified, access-controlled knowledge assistant in any domain, and give staff exact, cited numbers and plain-English "why" explanations they can trust.

**Measurable G10 User-Side Exit Criteria (Proposed for Owner Sign-Off per `OD-02`):**
1. **Admin Self-Service:** A non-technical admin completes first-run setup, DB connection, role/scope setup, model import, and scheduled refresh in **≤ 30 minutes** with **0 terminal/code/SQL edits** (`G8`).
2. **Numeric Accuracy:** **100%** of verified numeric answers match reference SQL within configured rounding tolerance (`SEMANTIC_CONTRACT.md` §6), with **0** fabricated numbers.
3. **Safe Refusals:** **100%** of out-of-scope, stale-`"latest"`, grain-mismatch, and sample-total test prompts return the exact plain-English refusal (`MSG-ACC-*`, `MSG-PUB-*`, `MSG-SEM-*`) with **0** data leaks.
4. **Freshness & Recovery:** Scheduled and `catch_up_on_wake` refreshes surface source updates within `max_age_hours`; a simulated crash or failed refresh keeps the prior verified version live (**0** half-built states).
5. **Domain Portability (`P2`):** The same unedited core passes discovery, metric, and diagnosis checks on at least **2 non-WFM domains** (e.g., Retail Sales and IT Helpdesk) with **0** WFM terms in core UI/answers.
6. **Usability & Speed:** Pilot users complete **≥ 85%** of realistic daily tasks unassisted in the G8 human study, with "How I got this" citations understood and median query time acceptable on target hardware (`G7`/`G8`).

---

## F. Skills Applied

1. **`non-tech-ux/SKILL.md`:**
   - Step 1–2 (Layout & Connect→Test→Build→Ask): Checked PRD layout, setup wizard, visual pickers, and Health status against `ACCESS_CONTRACT.md` §6 and `PUBLICATION_CONTRACT.md` §3.5.
   - Step 3 (Plain English): Flagged technical settings lacking plain-English clarity (`graph_lambda_ambig`) and enforced `OWN-10` setting rules.
   - Step 5 (Error-card template): Verified all contract `MSG-*` messages give plain what/why/next-step and "Copy details for IT".
   - Step 6 (Simulated-vs-real boundary): Reflected human-only G8 usability study and G10 pilot acceptance in Section E.
2. **`prd-guardian/SKILL.md`:**
   - Step 0–1 (Route & diff-check): Mapped persona asks and gaps to `OWNER_DECISIONS.md` (`P1–P4`, `OWN-09..13`, `OD-01..07`), `PRD.md`, `V6_2_GATES_G0_G10.md`, and `docs/contracts/*`.
   - Step 2–3 (Scope & P2): Verified domain-agnostic core with non-WFM persona (#5) and flagged WFM-leakage risks.
   - Conflict escalation: Recorded contract-vs-PRD gaps (LAN TLS, chat uploads, missing admin screens, DBA caps) in Sections C and D without guessing.
