# 02 - PRD Gap Analysis (audit v6)

**For the owner, in plain English (5 lines):**
1. The PRD describes the product clearly and most requirements are testable. The weak spots are a few requirements that cannot be tested yet, a few that contradict newer documents, and some that quietly assume things about the customer.
2. The biggest assumption: "login checks a users table in your database". Many companies have no such table. Offer an app-owned user list instead.
3. "Zero human input" is true for the build, but you still must give about eight inputs. The PRD should list them, so nobody is surprised.
4. Some numbers in the PRD are stale (117 settings, 16 test categories). The real numbers are 154 and 20.
5. Each row below has a priority and a test that proves it is fixed.

Labels: PROVEN / ASSUMED / PLANNED. Line numbers refer to files at git `a5488c3`.

## A. Requirement table

| # | Requirement | Current definition | Identified problem | Recommended change | Pri | Acceptance criteria |
| --- | --- | --- | --- | --- | --- | --- |
| R-01 | Automatic build, zero human step | PRD "Setup" (L222-243), CLAUDE.md rule 3 | True only for the Build button. Setup still needs: read-only DB account (IT), roles (required, fail-closed), login-table mapping (`auth.*`, 11 keys), `network.allowed_hosts`, model file import + checksum, authoritative folder, definition answers where no view/doc exists. [PROVEN by schema + PRD] | Add a "Setup checklist (unavoidable inputs)" section; reword success criterion 4 to "zero-step build after setup" | P1 | PRD lists every input; UAT-01 timed with the checklist; README claim reworded |
| R-02 | Login | PRD L149-153: username/password checked against a users table in SQL Server; admin gives table and columns; config names hashing | Customer DB may have no such table, hash format unknown (PRD open point), AD only mentioned at L87 and absent from `auth.method` (enum = `sql_table` only) [PROVEN]. The engine reads every user's hash from the customer DB. | Default = app-owned user store in the engine's local store (PBKDF2/Argon2, admin creates users on a screen); users-table and AD become optional adapters | P1 | UAT: create 3 users on screen, no source table; role scope stored in app; hash never read from source |
| R-03 | Roles limit data | Role scope = list of queues/channels; `roles.scope_dimension` + `scope_column` single pair | One dimension only; scope on documents by folder only; no multi-dimension (queue AND region), no row-level for non-CC fact tables. Value index scope in ARCH §3.8 but no test mark | Allow N scope rules per role (dimension, members); add scope tests to spike held-out DBs | P2 | Held-out DB has 2 scope dimensions; scoped user gets 0 out-of-scope rows via SQL, retrieval, value index, cache |
| R-04 | Users see only own chats | PRD L161, UAT-11 | Needs per-user sessions; POC uses one shared `client_token` and localhost only; multi-user deferral hides the requirement | Per-user session token from the first multi-user build; test with direct API call using another user's id | P2 | UAT-11 plus API test with forged chat id returns 403 |
| R-05 | Ratings 1-5 | PRD "Rating"; ARCH §3.9: 4-5 become candidate examples, 1-2 go to admin | A rating by any chat user can promote an answer to a retrieval example. A wrong but "clean" answer rated 5 reinforces itself. No threshold, no review, no threat entry | Promote only if (a) re-executed result unchanged, (b) second-path agreement, (c) admin-or-N-raters; keep ratings as signal only; add S21 and config keys | P1 | Test: 5 raters rate a planted wrong answer 5; it never becomes an example without admin action |
| R-06 | Numbers are always live | PRD L252-255 "Numbers never memorised... always live" yet "Summaries nightly refresh" and ARCH C1 "staging and summaries" | Two sources of truth; undefined whether the engine copies data. Affects security (data copy on engine), freshness, backup, load on the source | State once: summaries are caches keyed by watermark, never a separate truth; or drop them for v1 | P2 | Answer from a summary equals live query on 20 random questions |
| R-07 | Answer time | `conversation.max_answer_sec` 90; M8 median <=30 s, p90 <=60 s | No concurrency target; `model.max_concurrent_requests` 2 for 10-50 users; 3-6 model calls per answer; faithfulness check adds one per sentence [ASSUMED arithmetic, see 04 §6] | Define "answer budget" in model calls and tokens per intent; target capacity (answers/hour) for the pilot | P1 | Load test: 10 users x 5 questions, p90 <= 60 s or visible queue position |
| R-08 | "Why" answers | PRD success criterion 1; Spike B builds generic why; EVALUATION E8 5/5 | No pass mark for why-answers in the spike (D1-D3 are documents only). The planted problems come from the same generator as the decomposition maths (circular, K-10) | Add mark W: ranked-driver correctness on planted problems incl. 1 planted problem per held-out DB written by the key agent; wording check (no "root cause") | P1 | W >= 4/5 on dev (pack) and >= 3/5 held-out generic; 0 "root cause" wording |
| R-09 | Any industry | PRD goal 3; spike 4 dev + 3 held-out | 3 held-out DBs (1 more CC, 1 public sample, 1 synthetic) cannot prove "any". All synthetic or clean sample; largest probably <70 tables | Reword to "validated on N databases from M industries; any SQL database is a goal, not a claim"; add a messy, wide DB and a shadow build on the owner's real schema | P1 | Claim text matches evidence table in the spike report |
| R-10 | Documents RAG | PRD L222-243 area, ARCH §6 (16 stages) | 0 documents and 0 document questions in the kit [PROVEN: `find` finds none]; Spike B corpus 20-40 docs not written | Key agent writes corpus + 30 EN + 20 AR questions in week 0, hashed | P2 | Corpus and labels hashed in git before Spike B |
| R-11 | Web Reader | PRD L372 "POC (basic)", UAT-18..21 | Contradicts ARCH §12 item 7 and SPIKE "out of scope" (sequenced after the gate). PRD still says admin credentials and "record login once... replay" (G-06) | Mark Web Reader "after spike gate"; require dedicated read-only service accounts, placeholders in recordings | P2 | PRD phase column matches ARCH §12 |
| R-12 | Config-first | CLAUDE.md rule 2: "no hardcoded values"; every key has a screen | Keys the design needs are missing (see D below); all 154 keys have a screen (G-12 not fixed; 37 tagged "Advanced", none "Basic") [PROVEN] | Add missing keys; add `tier: basic|advanced|internal`; <=20 basic keys on screens | P1 (safety keys) / P2 (tiers) | Config script: every doc-referenced key exists; basic tier <= 20 |
| R-13 | Read-only sources | `sources.require_read_only_account` (locked); skill: check `HAS_PERMS_BY_NAME` | SQL Server specific; SQLite (spike) has no permissions; other dialects unspecified; db_datareader account used by POC can read `app_users` hashes [PROVEN: SQL L20921] | Per-dialect read-only verification table; fall back to "enforced by SQL allow-list + read-only transaction" with a visible warning | P2 | Connect with write-capable account on each supported dialect: refused or warned |
| R-14 | Source load | `sources.query_timeout_sec`, `max_rows_per_query`; profile on sample | Build wants "proof on the full table" (ARCH §3.6) but profiles a sample (§3.2, `profile_sample_rows` 100,000). Nightly proofs on a 100M-row table hit the production DB. No run window, no concurrency cap [PROVEN: no key] | Proof tier only when full scan done in a configured window; else max "accepted"; add keys `sources.max_parallel_queries`, `auto_build.run_window` | P1 | Wide/large DB test: source CPU cap respected; proof flag absent when sample used |
| R-15 | Language | PRD "Users type in English" (L395); golden B5 and E5 test Arabic questions; UI English | Contradiction on whether Arabic questions are supported | Decide: Arabic questions in scope or not; mark accordingly | P2 | B5 pass/fail defined; E5 set labelled |
| R-16 | Privacy | `privacy.mask_customer_data` default true; POC profile off; data-protection note (G-16) still missing | `customer_ref` present on 1,680/1,680 rows [PROVEN]; no data-protection assessment for UAE | One-page note for IT; masking decision recorded | P2 | Signed note in repo |
| R-17 | Model licence | ADR-001 "recorded at Gate 0" | Not in spike marks (G-15 open) | Licence table in the spike report before the bake-off | P2 | Table with licence, commercial use, redistribution |
| R-18 | Backup/restore | `backup.*` (3 keys, default folder `backups` = local) | Secrets are machine-bound (OS key store); restoring to a new machine loses credentials and HMAC key; no off-box copy default | Runbook: what is restored, what must be re-entered; off-box target | P2 | Restore drill on a second machine |
| R-19 | Versioning/migration | Knowledge versions (10 kept) | No app-state schema migration, no config schema version, no pack version upgrade path beyond "MAJOR demotes" | Add `schema_version` to config + local store; migration tests | P2 | Upgrade test v1 -> v2 keeps chats and knowledge |
| R-20 | Observability | `logging.*` 3 keys; Health page | No per-stage latency, token counts, retrieval hit rates, LLM-call counts, cache hit rate | Add a metrics list and screen; log to local store | P2 | Health page shows p50/p90 per stage |
| R-21 | Cross-source answers | UAT-21 "database + web report"; web tables go to "local store and same Auto-Builder" | Two execution targets (source SQL, local SQLite); where aggregated sub-results are joined and with what row limits is unspecified | Specify engine-side merge of aggregated sub-results (planner R2) and its size cap | P2 | UAT-21 plan certificate shows two sub-queries merged in engine |
| R-22 | Production hardware | PRD open points L689-695 | Windows CPU-only 32B inference is impractical [ASSUMED]; engine machine undecided | Decide target machine class before pilot; test on it | P1 (before production) | Pilot passes M8 on target machine |

## B. Contradictions between documents (all PROVEN by grep unless noted)

| # | Document A | Document B | Fix |
| --- | --- | --- | --- |
| X-01 | PRD:653 "117 settings" ; PRD:649 "16 evaluation categories" | schema = 154 keys; EVALUATION = E1-E20 (20 rows) | Update the PRD kit table |
| X-02 | ARCHITECTURE.md C4 "Proposals are never trusted automatically"; C5 "Only verified items produce numbers" | ARCH v5 §7, CLAUDE.md rule 6 (accepted/inferred give labelled numbers) | Update C4/C5 or delete the superseded rows |
| X-03 | COMPANY_PROFILE_SPEC:32 "interview produce profile v1... admin approves" | v5: no interview, no required approval | Reword |
| X-04 | EVALUATION E3 "every expected link found" | SPIKE A1 F1 >= 0.80 dev / 0.70 held-out; probe found 6/7 | One threshold source; config keys `evaluation.mapping_accuracy_*` (90/80) conflict with spike (0.80/0.70) |
| X-05 | SPIKE:39 planner scope R1-R8, R13, R17-R19 | DIRTY DB (3% missing intervals, duplicates, team changes) tests R14, R15, R16; R9-R12 (ambiguity, missing link, time alignment, certificate) absent although certificates are in scope | Include R9-R12, R14-R16 in spike scope |
| X-06 | SEMANTIC_QUERY_PLANNER R9 and skill "ambiguous path = ask the admin" | CLAUDE.md rule 3 (nothing blocks on admin) | Choose a default path by evidence, label, and queue the question |
| X-07 | ARCH §3.2:74 profile on a sample | ARCH §3.6:121 proof = "deterministic evidence on the full table" | See R-14 |
| X-08 | ADR-001 line 16 LanceDB chosen | ADR-002 "in-process index; LanceDB only if measured" | Mark ADR-001 row superseded |
| X-09 | PRD:68 builder is "Opus" ; README:7 "Sonnet in Claude Code" | CLAUDE.md:88-89 Opus for ADR and audit, Sonnet for build | One sentence in PRD |
| X-10 | PRD L272 "Only the admin adds documents" | PRD "User file uploads in chat" | Add "(knowledge layer)" |
| X-11 | PRD L372 Web Reader "POC (basic)" | ARCH §12.7, SPIKE §2 out of scope | Align |
| X-12 | Precedence CLAUDE.md > ARCH > PRD > other specs | SPIKE (marks) and EVALUATION (gates) are both "other specs" and disagree (X-04) | Declare SPIKE the owner of marks during the spike |
| X-13 | Diagram `auto_rag_v5.png` and ARCH:45 label "Self-test" | Renamed "consistency check" everywhere else | Relabel (P3) |
| X-14 | ARCH §0 point 4 "found ... all the sum and flow rules" | `fact_agent_daily`: logged_in_sec = sum of 8 state columns within +-1 s on 2,467 present rows [PROVEN]; probe TOL 1e-6 and 4-term cap miss it | Reword to "all that the key lists" and see P1-6 |

## C. Missing requirements and hidden dependencies

- Setup checklist (R-01). A Windows PC or VM for SQL Server, plus a read-only SQL login created by IT [PROVEN: README steps 1-2].
- Cost: 48 GB Mac mini M4 Pro is listed at USD 2,699 (about AED 9,900) by an external review [source: hardware-corner.net, retrieved 11 Dec 2026]. That uses the whole 10,000 AED budget; ARCH §12.3 asks for 64 GB [ASSUMED to exceed budget; verify at Apple UAE]. The Windows host is extra.
- Time zone, week start and fiscal calendar: ARCH §3.3 says "from config or documents" but the schema has no such key (0 grep hits) [PROVEN].
- Missing config keys the design needs: `model.seed`, LLM decision-cache control, inclusion-share threshold (only `rule_match_share`), sample/coverage threshold, LLM-call and build-time budget, source query concurrency, rating-promotion rules, alternative-value cap, calendar keys.
- Exact pass/fail definition of "answered correctly" when two definitions both fit (SPIKE appendix). See P1-5.

## D. MVP versus future scope

| In MVP (after the spike gate) | Future |
| --- | --- |
| SQL Server + one more dialect via SQLAlchemy; build; typed-query answering; roles; local users; chat; ratings (signal only); documents in authoritative folder | Web Reader, path recording, MFA; user uploads in chat; morning briefing; saved questions; pack export; auto-update; AD login |
