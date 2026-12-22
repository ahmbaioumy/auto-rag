# CX Knowledge Assistant (Auto-RAG Builder): Product Requirements (v5)

> **Current v6.1 implementation addendum (2026-12-13):** use the connector boundary/fast-path architecture in `../CLAUDE.md`, `V6_1_CORE_ARCHITECTURE_AND_RESEARCH.md`, and `ADR-005-v6-1-core-retrieval-and-model-adapter.md`. This is still a design/proof kit, not app code. The simplest POC is Connect → Test → Review → Build → Ask. Known approved metrics/exact IDs use live authorized SQL without an LLM; FTS5 is lexical; D14 LanceDB 0.42.1 is a gated hybrid target. Optional LM Studio uses loopback API only and is neither bundled nor copied. Test evidence is synthetic SQLite only (`poc/v6_1_core_validation/results.json`); no local model, LanceDB, SQL Server or GPT was run. Parent v6 specs and owner Q/R decisions remain otherwise preserved.

> **Current governing addendum: v6.0.0-review.1 (2026-12-13).** This v5 PRD is retained as historical requirements. Apply latest owner Q/R decisions from `OWNER_DECISIONS.md` and `V6_REQUIREMENTS_TRACEABILITY.md`; the v6 local connector boundary and freshness contract in ADR-004 control conflicts. This is a reviewed design kit only; no application runtime is present. Read `../CLAUDE.md` and `V6_ROADMAP_AND_OPEN_GAPS.md` before implementation. Do not follow legacy "current next step" instructions below.

> **Q26a/Q26b:** the app connects existing databases/files to an independent company knowledge layer and user-supplied interchangeable models; it does not train models, migrate source data, write source records, or expose source credentials to a model. “Latest/current” requires a fresh authorized live read and validated source/ACL state; offline/partial uncertainty fails closed. Full requirements and acceptance cases: `V6_REQUIREMENTS_TRACEABILITY.md` and `ADR-004-v6-connector-boundary-and-deployment.md`.

Dec 11, 2026 (v5); updated Dec 12, 2026 (v5.6; hardened in kits v5.5 and v5.6) · @baio

> **How to read this PRD (v5.6)**
>
> - **What is current:** everything except the history sections listed below. The current plan is the proof gates **G0 to G4** (`docs/SPIKE_v5_AUTO_BUILD.md`); no product screens are built before the spike gate.
> - **What overrides this PRD:** `docs/KNOWLEDGE_LAYER_SPEC.md` (the knowledge layer), `docs/AUTO_RAG_ARCHITECTURE_v5.md` and `docs/SPIKE_v5_AUTO_BUILD.md` override any older sentence here. Full order, highest first: `CLAUDE.md` > `docs/OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > this PRD > other specs > history files. Owner decisions D1 to D12 and the architect decisions D13 to D29 (login, search stores, synonyms, language, Web Reader timing, deferred list, fallback, builder, evaluation thresholds, spike sign-off, industry-first stage, recall mark, key agent, sensitive columns, wording of "automatic", seeds, promotion rule) are in `docs/OWNER_DECISIONS.md`.
> - **History sections (kept for the record, not requirements):** "Design review: challenge and audit" with all its sub-sections (the v1.1 challenge table, Final challenge v2.0, Architecture review v3.0, Second architecture review v3.1, Fifth review v5, Final review v3.2); the v3.2 engine picture under "Engine internals"; and the "Decisions awaiting your approval" lists under "Open points" (resolved or superseded; see the notes there).
> - **Deferred (not in the current scope, specified for later):** the Web Reader (after G4, D17), Arabic questions (D5, D16), HMAC/Ed25519 signing and the core-purity AST scanner (D18).
> - **Version warning:** the online PRD document (claude.ai) is outdated. The zip of this folder is current.

## Goal and non-negotiable rules

**Goal:** a 100% local, plug-and-play **automatic RAG builder** for any industry. A non-technical admin connects a database (and optionally document folders and internal web apps) and presses Build. The system discovers, understands and verifies the data by itself and builds a versioned knowledge layer. Setup is configuration only (see the setup checklist below); after it, **no human step is required** for the build or any refresh. Staff then chat with their data and get correct numbers, contributing drivers and cited document answers, and the knowledge keeps itself up to date. Contact Center/WFM is the first test domain. The design is in `docs/AUTO_RAG_ARCHITECTURE_v5.md`; this PRD and that document must agree.

![How the automatic RAG builder works (v5)](diagrams/auto_rag_v5.png)

**What success looks like**

1. **[Superseded by ADR-004 (Windows standard-user loopback browser): the deployment text here is v5 history; current deployment is a portable single-PC standard-user launch with a loopback browser UI.]** **POC:** on a Mac mini with a dummy database, the same open-source model that cannot answer "What was yesterday's SLA?" on its own answers it correctly, with the cause, through this system.
2. **Company:** the ready software is taken to IT, moved to a company machine and connected to the real data with config only.
3. **Portable:** the same build works for another company or another industry by connecting its database and pressing Build: no domain pack, interview or code change is required. Packs are optional accelerators.
4. **Automatic:** on databases it has never seen, including other industries, the build reaches the spike marks with zero human input after the configuration-only setup (`docs/SPIKE_v5_AUTO_BUILD.md`).

**Non-negotiable rules**

| Rule | Means |
| --- | --- |
| 100% local | No internet, cloud service, external API, telemetry, online licence check or online update, ever. Every connection goes to an address inside the local network, checked against an allow-list in config. Anything else is blocked by a built-in network guard and logged. |
| Everything bundled | Model files, embedding model, document readers, fonts and chart libraries ship inside the installer. New models are imported from a file in the shared folder, never downloaded by the app. |
| Config first | Every parameter lives in config, edited through admin screens. Nothing is hardcoded. |
| Non-technical admin | Every admin task is done through screens in plain English. A task that needs code, a terminal or a file edit is a defect. |
| Read-only sources | The system never writes to any database or website it reads. |
| Numbers from data, not the model | Every number comes from a query or a parsed source; the model only plans and explains. |

**Build rule:** any library, runtime or feature that calls the internet is rejected at audit. The build team works only with the dummy database; real data never leaves the company.

## Generic core and domain packs

The software is a generic core that learns each database from the data's behaviour (keys, joins, totals that add up, flows, stock levels, ratios), not from industry names. Domain packs are **optional accelerators** that add named KPIs, synonyms and specialist calculations (Contact Center/WFM is the first). The core must build and answer with no pack.

![Generic core and domain packs](diagrams/generic_core.png)

Connectors and an optional domain pack plug into the core; the Auto-Builder produces the company profile (knowledge layer). Moving to a bank or to retail means connecting the new database and pressing Build. A finished build can be exported as a draft pack to speed up the next company in the same industry.

| Layer | Holds | POC example | Changes for a new industry? |
| --- | --- | --- | --- |
| Generic core | Sources, entities, attributes, relationships, metrics, dimensions, rules, documents, evidence, permissions, retrieval, analytical operations, evaluation, knowledge lifecycle | Schema scanner, semantic layer, SQL builder, diagnostic framework, question router, versioning | No |
| Domain pack: definitions | Vocabulary, entities, standard fields, KPI formulas and variants, glossary in English and Arabic, calendar, validation rules, diagnosis rules, golden tests | `domain/packs/contact_center_wfm/definitions.yaml` | Replaced |
| Domain pack: plugins | Tested code for calculations YAML cannot express | Erlang C, driver decomposition, backlog flow | Replaced |
| Connectors | How to read a source type | SQL Server, documents, Web Reader | Only for a new source type |
| Company profile | Auto-built data map, metrics, rules, assumptions with trust levels and evidence; admin corrections; roles | Result of the automatic build | Rebuilt per company |

**Rules**

- Core code uses only generic vocabulary. Domain terms (queue, agent, SLA, AHT, Erlang, the half-hour "interval"), company terms (Prestige) and source names (CALLS\_OFF) live in the pack, the company profile and connector metadata. A cheap purity word check (a test) scans core code; the heavier AST scanner is deferred beyond G4 (D18). The real proof is a retail test pack running end to end with no core change.
- The core loads any pack that passes the pack contract (`docs/DOMAIN_PACK_CONTRACT.md`), with no core code change.
- Proof: the automatic build with **no pack** passes the spike marks on the CC databases (original, cryptic names, dirty, different structure), retail, and three held-out databases the builder never sees (a differently structured CC database, one public sample after a licence check, and one non-contact-center database) (`docs/SPIKE_v5_AUTO_BUILD.md`). The retail test pack also runs end to end (E15).
- Discovery works only inside connections and folders the admin adds. The system never scans the network for databases.

## Overview and goals

Build a plug-and-play, fully local auto-RAG builder on a generic core, tested first on contact-center data: point it at any SQL database, press Build, and staff can chat with their data as soon as the build passes its deterministic checks. The model is never retrained. Each company gets its own knowledge layer, built and refreshed automatically, and the open-source model can be swapped at any time.

The proof of concept runs on one Mac mini against a dummy database that mirrors the real one. Ready software then goes to IT, and the same build connects to the real database, or to another company's database (for example a bank), by changing config only.

**Goals**

- Automate the whole retrieval-augmented generation (RAG) flow: connect, build the knowledge layer, verify it, refresh, chat. No human step is required; the admin's optional exception list only improves it. The admin never touches RAG internals.
- Answer "what" and "why" questions on contact-center performance, for example: why did SLA drop yesterday on the Prestige queue?
- Find cause and effect across tables that share no SQL keys (IVR volume → queue load → AHT → SLA).
- Stay 100% local: no data leaves the machine or the company network.
- Every parameter lives in config. Nothing is hardcoded.

**Target builder:** the app is built by AI coding agents (Sonnet for building; the independent auditor agent for the gates, D20) that never see the real data, so the engine must discover any tables and columns on its own.

## Design review: challenge and audit

**Verdict: doable, with three changes.** The model must not calculate or freely write SQL on its own; a non-technical admin must never touch config files or code; and the model must be mid-size, not 3–4B. All three are built into this version.

**The concept, challenged.** Plain RAG works for documents but not for numbers. Turning SQL rows into text chunks gives wrong, stale figures. The real product is a contact-center *semantic layer* (verified KPI definitions and table meanings) plus a *WFM diagnosis engine* (rule-based cause finding), with the model planning the steps and explaining the result. That layer is also what makes the product reusable from a telecom to a bank.

| # | Challenge | Risk if ignored | Decision in v1.1 |
| --- | --- | --- | --- |
| 1 | Model writes free SQL on unknown tables | Wrong numbers stated with confidence | **Metric catalog**: each KPI is defined once (v5: from view/report SQL, authoritative documents or templates; formerly the interview) and checked against a trusted figure. SQL is built from the catalog. Free SQL is a labelled fallback only. |
| 2 | Model does the maths and root cause | Invented causes | **Diagnosis engine** with WFM rules: volume vs forecast, staffing vs required (Erlang C), AHT, abandons, IVR, shrinkage. The model only explains the ranked result. |
| 3 | Small model (3–4B) | Weak SQL, poor Arabic, shallow reasoning | Target a mid-size quantised model (around 14–32B) on a 48–64 GB machine. A model bake-off in Phase 1 picks it. |
| 4 | One engine, up to 50 users | Slow answers at peak | Request queue with visible position; concurrency limit in config; repeated questions cached until the next refresh. |
| 5 | Admin is non-technical | Stuck on connection strings, config, errors | Everything through guided screens (see Admin experience). The config file exists underneath but is never needed. |
| 6 | A refresh produces bad knowledge | Silent wrong answers | Knowledge is versioned. A new version goes live only if the publish gate passes (architecture §3.8); gate runs use the full evaluation; one-click rollback to the last good version. |
| 7 | Source tables change (new or renamed columns) | Silent failures | Schema-change check on every refresh, with a plain-English alert; v5 re-runs inference for only what changed and lists it in the optional exception list. |
| 8 | Customer personal data in interaction text | Exposure through chat or logs | Role filters and no personal data in logs. Masking of customer data is off by default (owner decision D6) and can be switched on later with `privacy.mask_customer_data`, no code change. |
| 9 | SQL Server dummy database on a Mac | Setup friction on Apple silicon | Builder ships a one-click demo database kit and proves it runs on the Mac mini; fallback is hosting the demo database on a Windows PC. |
| 10 | Login against a company users table | The table holds password hashes the engine would have to read; IT may require Windows or Active Directory login | v5.5 (D13): users are managed inside the app by default (`auth.method: local`); a company users table is an optional adapter (`sql_table`); Active Directory is a later feature. |
| 11 | People expect the model to "learn" | Wrong expectations | It learns through the knowledge layer and admin corrections, never by retraining. This is stated in the app's help. |

### Final challenge (v2.0)

The last review checked every feature against the 100% local rule and the goal. Seven conflicts were found and resolved.

| # | Conflict found | Resolution |
| --- | --- | --- |
| 12 | Web Reader was reading international vendor websites, which are on the internet | Web Reader reads only sites inside the local network, on an allow-list of local domains and address ranges in config. Vendor cloud sites are out of scope. |
| 13 | Vendor API connector needed internet | Removed. |
| 14 | Engine installer downloaded the model | Installer bundles the model; new models are imported from a file. |
| 15 | Model runtimes (LM Studio, Ollama) can check for updates or browse online models | The engine bundles its own local runtime and runs it with outbound access blocked. LM Studio is used only in the before-and-after demo. |
| 16 | In-house company model could sit on an external service | The model slot accepts it only if it runs inside the company network. |
| 17 | POC scope grew to 30+ features, risking a POC that never finishes | Features are tiered: POC must-haves are the setup wizard, the automatic build and build report (v5; formerly the interview), SQL and document connectors, nightly and manual refresh, chat with diagnosis, admin console and the offline test. The Web Reader moved to the product phases after G4 (D17). Everything else is phase 2. |
| 18 | Engine was planned on a Mac, but company machines are likely Windows | Engine and desktop app must both run on macOS and Windows. |

**Two more checks for the build team:** the chosen model's licence must allow company use (and resale, if the product is sold later), and stored chats can contain customer data, so chat retention days go in config.

### Architecture review (v3.0)

An independent architectural brief was challenged point by point (`docs/REVIEW-v3.md`). Adopted: generic core with domain packs, executable pack plugins, five knowledge trust levels, a Knowledge Lifecycle Manager, per-category evaluation gates, a core-first roadmap and a threat model. Modified: discovery stays inside admin-given connections (no network scanning); zero-failure gates apply to deterministic layers only; twelve review documents were consolidated into six. Verdict: conditional go.

### Second architecture review (v3.1)

A second brief raised eight issues; all were accepted (`docs/REVIEW-v3.md`, v3.1 section). It found one real error: the v3.0 plugin spec applied Erlang C to chat by dividing handle time by concurrency, which is not a valid model and was circular (the test data used the same shortcut). Erlang C is now voice only, diagnosis reports contributing drivers with claim levels, and a formal semantic query planner, plugin security model, company profile format and production-safe defaults were added. Verdict: ready for Phase 0 after product-owner approval; nothing is implemented yet.

### Fifth review (v5): automatic and any industry

An independent audit (`docs/audit/`) confirmed that no product code exists yet. It found that the rulebook contradicted the plan, that some spike pass marks could be gamed, and that the document side was unplanned. It also recommended narrowing the product to an "assisted data assistant" for contact centers. The product owner rejected that narrowing: the product is an automatic RAG builder for any industry. v5 keeps the goal and fixes the method:

- the Auto-Builder learns from data behaviour and verifies its knowledge with calibrated confidence;
- labelled assumptions replace mandatory approval;
- one retrieval layer serves data knowledge and documents;
- the full 16-stage document lifecycle is specified;
- the spike proves zero-human builds on several industries.

A feasibility probe on the cryptic-name database found, from data alone, 6 of 7 entity joins and all the sum and flow rules (`poc/feasibility/`). It did not detect level-type measures such as averages and headcounts, so v5.1 makes "do not sum" the default. The gatekeeper review (`docs/audit/08_Gatekeeper_Review_v5.md`) approved v5 with ten conditions (V1–V10), all applied in v5.1:

- every wrong number counts, labelled or not;
- only proven knowledge gives unlabelled numbers;
- held-out databases decide the spike;
- secrets (hashes, salts, government ids, card numbers) are never indexed, sent to the model or shown; contact data (phone, email, customer references) is never indexed or sent to the model as context (D26);
- documents can set definitions only from an authoritative folder;
- the spike is planned at about 10 weeks;
- the generated-SQL fallback is off.

Verdict: proceed to the v5.1 spike after the owner approves it.

### Final review (v3.2)

A final challenge of v3.1.1 found no critical issue and seven high ones, all corrected (`docs/FINAL_REVIEW_v3.1.1.md`). The most important: the driver ranking was a valid split of load per agent but missed the planning gap and was not a measure of service-level impact; the voice model overstates collapse under overload (8.7% predicted vs 21.3% observed on Prestige), so it is used for ranking only; a checksum had been described as a signature; and the plugin worker's limits were unstated. Phase 0 has a ticket-by-ticket plan (`docs/PHASE_0_EXECUTION_PLAN.md`). Verdict: ready for Phase 0 after your approval.

## Users, roles and access

There are two kinds of people: one or more admins who run the system, and 10–50 chat users who only ask questions.

| Role | Can do | Cannot do |
| --- | --- | --- |
| Admin | Set connection strings, select tables, run Build, answer the optional exception list, manage the knowledge layer, upload documents, run or schedule refresh, manage users and roles, review ratings and benchmarks, edit config | — |
| Chat user | Log in, chat, upload a file inside a chat, rate answers, export results | See other users' chats, change the knowledge layer or config |

**Login** (architect decision D13, closes D2)

- **Default: users are managed inside the app** (`auth.method: local`). The admin creates users and assigns roles on a Users screen. Users, roles and their data scope live in the engine's local store, never in the company database, so the engine never reads password hashes from a source database in the default mode.
- Passwords are stored only as strong salted hashes: PBKDF2-HMAC-SHA256 with `auth.pbkdf2_iterations` (default 600,000) and a minimum length (`auth.min_password_length`, default 12). Lockout after repeated failures (`auth.lockout_after_failures`). A weak hash is never allowed for local users.
- **Optional adapter: a company users table** (`auth.method: sql_table`). The admin sets the connection, the table name and the column names (username, password, salt, role, active flag) in config, and names the hashing method the table already uses. With this method the users table is never read by the build and never indexed or sent to the model (threat S19), and its hashes are read only to check a login.
- **Active Directory** is a later feature. It is not a config value yet.
- The very first admin account is created during setup (part of configuration, D1).

**Data access by role**

- The admin creates roles and assigns users to them.
- A role is either "all data" or limited to a set of queues, channels or business areas (for example "Email team = email queues only").
- The limit is applied to every query and every retrieved knowledge item before the model sees it, not left to the model to obey.

**Chat privacy:** each user sees only their own chats.

## Architecture

**[Superseded by ADR-004 (Windows standard-user loopback browser): the deployment text here is v5 history; current deployment is a portable single-PC standard-user launch with a loopback browser UI.]** One always-on engine machine does all the thinking. Users run a light desktop app opened from the shared folder, and no browser is used.

![Architecture](diagrams/architecture.png)

Every question goes from the desktop app to the engine. In the POC the engine accepts connections from its own computer only; opening it to other PCs is a production step that needs TLS and per-user sessions. Only the engine runs the model, queries SQL Server read-only, and reads config and documents from the shared folder.

- **Engine machine:** the Mac mini for the POC; later a high-spec company PC or a data-center server. Moving it is a config change.
- **Desktop app:** must run on Mac (POC) and Windows (company users). It holds no model and no data.
- **Model slot:** connects to the bundled local runtime, or to the in-house model only if it runs inside the company network. Swapping the model never touches the knowledge layer.
- **Shared folder:** holds the app, config, documents to load, backups and logs. The knowledge layer lives on the engine machine so many users never write to the same files.

### Engine internals

Every source goes through the same ingestion pipeline into one versioned knowledge store, and every answer is built from that store plus live queries.

![Engine internals](diagrams/engine_internals.png)

*This engine picture is from v3.2. Where it differs, the v5 flow above (and `AUTO_RAG_ARCHITECTURE_v5.md` §2) wins: interview → Auto-Builder, SQL builder → typed query + planner.*

A new connector only has to deliver data to Ingestion; nothing after it changes. The model is called only where language is needed: naming and settling ties during the automatic build, understanding and planning questions (typed queries), and writing explanations. Numbers and causes come from the planner-built SQL and the diagnosis engine.

## Admin experience for a non-technical admin

The admin is a contact-center professional, not an engineer. Every admin task must be doable by clicking through screens, with no code, terminal, config file or SQL.

| Admin need | How the app delivers it |
| --- | --- |
| Install the engine | One installer for the engine machine. It bundles the local model runtime and the model files, needs no internet, and starts automatically on boot. |
| Connect a database | A form with Server, Database, Username, Password and a **Test connection** button. The app builds the connection string. A raw string box is under "Advanced". |
| Understand tables | Nothing is required: the build report lists each table with a plain name, 5 sample rows, what the engine learned and how sure it is (proven, accepted, assumed). The admin may Fix any item. |
| Define KPIs | Nothing is required: metrics are built from view/report SQL, authoritative documents, an optional pack or generic templates. The admin may correct a definition and compare its value with a known report. |
| Change settings | Settings screens with plain labels, safe defaults, a short help line under each field, and a "Reset to default" button. Invalid values are blocked before saving. |
| Know if it is healthy | A Health page with green, amber and red lights for engine, model, database, last refresh, evaluation gates and knowledge health. |
| Fix problems | Every error says what happened, why, and the next step in plain English, with a **Copy details for IT** button. |
| Undo a mistake | Knowledge versions with one-click rollback; settings history with restore; full backup and restore of the company profile. |
| Move to a new company | Export the empty product, connect the new database, press Build. No code change. |

**Rule for the build team:** any admin task that needs a file edit or a technical term without explanation is a defect.

## App layout

The desktop app copies LM Studio's layout and feel. In LM Studio you load a model, then chat; here you load a company's knowledge, then chat. Branding and visuals are our own.

![App layout](diagrams/app_layout.png)

The layout maps to LM Studio like this:

| LM Studio | This app |
| --- | --- |
| Left icon rail (Chat, Developer, My Models, Discover) | Chat for everyone; Sources, Knowledge, Health and Settings for admins only |
| Chats list | Each user's own chats, last X kept |
| "Select a model to load" bar at the top | Knowledge selector: company profile, version and last refresh, with a green or red status |
| Chat area with input box | Chat with explanation, table, chart, Export Excel, "How I got this" and 1–5 rating; Attach button for user files |
| Right settings panel | Answer details: tables, query and documents used, and the user's access scope |

Dark and light themes, keyboard shortcuts for New chat and Send, and everything a user needs on one screen.

## Setup: connect and build (automatic)

The engine works on any database without code changes and **without an interview**. It discovers the structure itself, verifies what it learns against the data, and asks only optional questions about what neither the data nor the documents can settle. Full design: `docs/AUTO_RAG_ARCHITECTURE_v5.md` §3 and §8.

0. **Business profile (required).** Pick the industry and write a short business summary. The system reads the matching industry file and shows "What I know about your business" (the local model's knowledge, drafted into a starter industry file when none exists) **before** reading the database (`KNOWLEDGE_LAYER_SPEC.md` §0b).
0a. **Security (required).** Set who may see what (roles and their data scope). Until this is done, only admin accounts can chat (`roles.fail_closed`).
1. **Connect.** The admin fills in a connection form (server, database, read-only service account). The app builds the connection string, tests it and shows plain-English errors. Document folders and internal web sites are optional.
2. **Choose.** All readable tables are used by default; the admin can untick tables.
3. **Build** (one button, no further input). The Auto-Builder runs these steps:
   - **discover** the catalog, including view definitions;
   - **profile** every column;
   - **infer structure**: grain, joins with or without SQL keys, shared dimensions;
   - **infer meaning**: column roles and units, and rules that add up (offered = answered + abandoned), flows (opening + in − out = closing), stock levels and stored ratios;
   - **synthesize metrics** from generic templates;
   - **verify** each item with data checks and calibrated confidence;
   - run a **consistency check** with questions it writes for itself (reported with failures, never as accuracy), then **index** and **publish** a version through the deterministic publish gate.
4. **Build report.** Shows coverage, how many items are proven, accepted or labelled, the consistency rate (including failures; never presented as accuracy), the assumptions in use and the optional exception list. Chat opens as soon as the build passes its deterministic checks and roles are set (`auto_build.require_admin_before_chat` can hold it).
5. **Improve whenever (optional).** The exception list holds at most `auto_build.max_exception_questions`, ranked by impact. Examples: "Which queues does the IVR feed?", "Is service level measured within 20 or 30 seconds?" The admin can also correct any definition, and every change creates a new version.

**Setup checklist (configuration only).** These are all the human inputs. Everything else is automatic (D1, D27). Nothing here is an answer to a technical question about the data.

| # | Input | Required | Where (config key) |
| --- | --- | --- | --- |
| 1 | Business profile: industry and a short summary | Yes | `knowledge.business_profile` |
| 2 | Database connection with a read-only service account | Yes | `sources.sql_connections` |
| 3 | Users and roles (who may see what) | Yes for non-admin chat; until set, only admins chat | `auth.method`, `roles.definitions` |
| 4 | Model: model file, or the address of an in-house model server | Yes | `model.model_file`, `model.engine_type`, `model.endpoint_address` |
| 5 | Tables to leave out | No (all readable tables are used) | `sources.selected_tables`, `auto_build.excluded_tables` |
| 6 | Document folder to watch, folder access by role | No | `sources.documents_watch_folder`, `documents.folder_scopes` |
| 7 | Authoritative folder (documents there may set official definitions; write access limited to named admins) | No | `documents.authoritative_folder` |
| 8 | Folder of existing report queries | No | `auto_build.report_sql_folder` |
| 9 | Run window and build time cap (defaults are set) | No | `auto_build.run_window_start`, `auto_build.max_build_hours` |

The exception list and ratings are optional improvements; no screen waits for them.

**Benchmark questions** from the admin are welcome and become part of the benchmark set. The build also writes its own test questions, so it never depends on them.

**When the engine is unsure,** it never blocks. An item below the confidence threshold either produces numbers with its assumption shown (if `trust.allow_inferred_in_answers` is on) or, if confidence is low, the chat asks the user one clarifying question.

## Knowledge layer and refresh jobs

The knowledge layer is the company's notebook. The model stays generic; all company knowledge lives here and is rebuilt or refreshed without touching the model.

**What it holds**

| Part | Content | Source |
| --- | --- | --- |
| Data map | Table and column meanings, grain, links between tables, role filters | Automatic build (discovery, profiling, inference, verification) |
| Business rules | Metric definitions, identities, targets, thresholds, cause-and-effect links | Automatic build + rules extracted from documents + optional admin answers |
| Documents | SOPs, target sheets, Excel rules, split into searchable pieces | Watched folder + admin upload |
| Summaries (optional speed aid) | Daily and weekly summaries (`knowledge.summary_grains`) so common questions don't scan raw tables. **Never the source of an answer's number**: numbers always come from a live read-only query (`KNOWLEDGE_LAYER_SPEC.md` K4, no data copy) | Nightly refresh |
| Text index | Searchable index of interaction text (Arabic and English) | Nightly refresh |

**Numbers are never memorised.** For figures, the engine builds a SQL query from the verified metric catalog, runs it read-only, and answers from the result. Today's numbers are always live: the answer cache is cleared at every refresh and is never used for a question whose period includes today (`conversation.cache_answers_until_refresh`).

**Root cause.** For "why" questions the engine follows the cause-and-effect links: it measures how much volume, handle time and staffing each contributed (model-free for every channel; Erlang C for voice only), and reports the main contributing drivers with their numbers and corroborating evidence, never as a proven root cause. The diagnosis engine applies these WFM rules itself; the model only explains its ranked result.

**Refresh**

- Scheduled daily (for example 02:00), time set in config.
- "Refresh now" button for the admin.
- Scope: one table, several selected tables, or everything.
- Auto retry on failure; retry count and wait time in config.
- Shows progress and a status of running, succeeded or failed, with a log.
- Chat keeps working on the previous knowledge while a refresh runs, then switches over only when the new version is complete. A failed refresh never leaves a half-built layer.
- A failed refresh raises a red alert in the admin console.

**Documents:** the app watches a shared folder for new or changed files and re-indexes them. The admin can also upload files directly. Only the admin adds documents.

## What makes the RAG fully automatic

Automatic means **no human step is required** after the configuration-only setup: from the first Build, through every refresh, to chat. These components are required; without any one of them, a person would be needed.

| Component | What it does automatically |
| --- | --- |
| Catalog reader | Reads tables, columns, types, keys, row counts and view/procedure definitions on any SQL database (SQLAlchemy) |
| Profiler | Null share, distinct counts, ranges, patterns, units, language; sampled at scale |
| Structure inference | Grain, joins with and without SQL keys (inclusion dependencies, LLM adjudication), shared dimensions, time grain |
| Meaning inference | Column roles, units, sum identities, flows, stock levels, stored ratios, business names and descriptions. Synonyms are never generated by the model; they come only from evidence (D15, `KNOWLEDGE_LAYER_SPEC.md` §2 L3) |
| Metric synthesis | Totals, averages, rates from identities, ratios, period comparisons, generic decompositions |
| Verification and calibration | Data checks, two-path agreement, confidence calibrated so auto-accepted items are right ≥ 95% of the time |
| Consistency check | Writes and round-trips questions per metric (separate prompt and seed); reports agreement including failures; agreeing pairs become closed-period regression cases. Not an accuracy score |
| Exception list | Only what data and documents cannot settle, ranked by impact; optional |
| Retrieval layer | Knowledge cards, value index, verified examples and document chunks; hybrid search + rerank |
| Typed query + planner + SQL guard | Safe, dialect-correct SQL with a plan certificate; read-only, row limits, timeouts, role filters |
| Document pipeline | Parse, normalize (Arabic), chunk by structure, embed, index, cite, faithfulness check, rule extraction |
| Generic diagnosis | Volume vs rate and mix decompositions for any ratio metric; pack plugins add specialist models |
| Incremental refresh + drift | Watermark loads; schema drift re-runs inference for affected tables only; closed-period check |
| Knowledge versioning | Each build or refresh is a version; switch only if tests do not regress; rollback |
| Admin review list (ratings, D7) | Ratings are an admin signal only and never change knowledge by themselves. Answers rated 1-2 and refused questions go to the admin's list; an admin correction is versioned and becomes verified (admin) |
| Request queue, cache, health monitor, scheduler | Fair serving, answer reuse until refresh, plain alerts, timed jobs |

## Knowledge trust levels

Every item carries a trust level, its evidence and its history (`AUTO_RAG_ARCHITECTURE_v5.md` §7). The model alone can never raise a level.

| Level | How an item gets here | Used for numbers |
| --- | --- | --- |
| Verified (proof) | Full-table check, deterministic tests including fan-out, **and** semantic corroboration (declared key, view/report/query-history SQL, authoritative document, two-path agreement, or strong statistics plus LLM agreement) | Yes, without a label |
| Accepted (calibrated) | Above the calibrated threshold, no proof | Yes, always labelled (code-rendered) |
| Verified (admin) | Admin confirmed or corrected it | Yes |
| Inferred | Below the threshold, no failed check, a standard assumption exists | Yes, labelled, with the alternative value when it differs (`trust.allow_inferred_in_answers`, default on) |
| Low confidence | Weak or single signal | No; the chat asks one clarifying question or answers only the safe part |
| Conflicting | Two sources disagree (for example an SOP says 80/20, the data implies 90/15) | No, for affected answers; first in the exception list |
| Unknown | Nothing found | The system says it cannot answer and what is missing |

A schema change or a failed check lowers the level of affected items automatically. The exception list is ranked so the admin's few answers unlock the most.

## Knowledge Lifecycle Manager

The Knowledge Lifecycle Manager handles every kind of change, not only the nightly refresh. It works out what changed, what knowledge is affected, what needs re-validation and what goes to the optional exception list. It never overwrites an admin-owned definition; items the machine owns are re-proven automatically.

| Change | How it is detected | What happens |
| --- | --- | --- |
| New or changed rows | Time-column watermark per table | Incremental load |
| Deleted rows | Key comparison where keys exist; weekly full reconciliation otherwise | Summaries rebuilt for affected periods |
| Schema change | Snapshot comparison at every refresh | Inference re-runs for affected tables only; items that cannot be re-verified are demoted and listed |
| Document added, changed or removed | File hash | Re-index; chunks of removed files retired |
| Definition conflict | Document rules compared with the metric catalog | Item marked conflicting; admin alert |
| Admin edits the semantic layer | Change log | New knowledge version; impact list of affected KPIs, benchmark and saved questions |
| Any new version built | Always | The publish gate runs (`AUTO_RAG_ARCHITECTURE_v5.md` §3.8: deterministic checks, closed-period regression, company benchmarks where they exist); switch only if it passes, otherwise keep the previous version. The full evaluation suites (every category passes) apply to gate runs on the test databases only (D29) |
| Failure | Job status | Retry, keep last good version, alert |

A Knowledge Health page shows freshness per source, share of verified items, open conflicts and the latest evaluation results.

## Question execution

Every answer is retrieval-augmented and deterministic where it matters. The model understands, plans and explains; it never supplies a number from memory (`AUTO_RAG_ARCHITECTURE_v5.md` §4).

1. **Understand:** resolve follow-ups from conversation state; classify intent (number, list, trend, why, document, mixed, out of scope); JSON checked against a schema.
2. **Retrieve:** hybrid search over knowledge cards, the value index, verified examples and document chunks, with the role filter applied before ranking.
3. **Plan:** the model fills a typed query (metric, filters, group-by, time window, comparison) from the retrieved knowledge; grammar-constrained output.
4. **Compile:** the semantic query planner checks grain, joins and additivity and issues a plan certificate, or refuses; SQLGlot renders SQL for the source dialect. Generated-SQL fallback (`answer.generated_sql_fallback`) is off; if ever enabled it uses virtual CTE views carrying role filters, and is labelled.
5. **Execute:** read-only, role filters injected, timeout and row limit.
6. **Verify:** key numbers recomputed; validation rules; number-leak check; trust and assumption labels.
7. **Explain:** the model writes the explanation from results only. "How I got this" shows the definition, filters, freshness and assumptions, with document citations.
8. **Log:** plan, queries and knowledge version, for audit; the rating goes to the admin review list (signal only, D7).

Example: "What caused Prestige SLA to decline yesterday?" The value index resolves Prestige to a queue and the calendar resolves yesterday to 26 Nov 2026. The answer shows service level against target and the same weekday last week. The generic decomposition (with the contact-center pack's driver plugin when active) ranks staffing as the largest contributing driver. Absence records corroborate it (claim level L3), and the answer states that volume and handle time were normal. It does not call this a proven root cause.

## Analytical safety, plugins and company profile

A query can be valid SQL and still give a wrong number. These traps were measured on the POC data, and the semantic query planner must catch every one (evaluation category E16, zero failures):

| Trap | Wrong result | Correct result |
| --- | --- | --- |
| Joining queue statistics to agent attendance row by row (fan-out) | 17,880 calls offered, 336 absences | 1,192 offered, 7 absent (Prestige, 26 Nov) |
| Averaging half-hour service levels | 76.1% | 64.4% (ratio of sums) |
| Summing a closing backlog over days | 13,702 | 2,884 (last value) |
| Treating the interaction sample as complete | 38 contacts | Refused as a total; 1,192 offered |

| Topic | Rule | Detail |
| --- | --- | --- |
| Query planner | Facts are aggregated separately and joined on shared dimensions; additivity respected; no finer grain than the source; every number has a plan certificate | `docs/SEMANTIC_QUERY_PLANNER.md` |
| Diagnosis | Three separate questions: what raised load per agent (volume, handle time, planning gap, attendance gap: an exact split), whether the gap was in the plan or in attendance, and how much service level each driver cost (voice model estimate, ranking only when the model fits poorly; chat only with 4+ weeks of history). Claim levels; never "root cause" | `docs/DIAGNOSTIC_VALIDATION.md` |
| Plugins | Approved, hash-pinned, first-party code in a restricted worker process (cleared environment, no file, network or process access, time and memory limits); fault isolation, not a sandbox; third-party packs refused | `docs/PLUGIN_SECURITY_MODEL.md` |
| Company profile | Versioned record of mappings, relationships, glossary, trust, approvals, roles; stored with tamper detection (HMAC), exported with a digital signature (Ed25519), imported only from trusted installations (HMAC and Ed25519 are deferred beyond G4, D18, and built when the export feature is built); never contains credentials or data | `docs/COMPANY_PROFILE_SPEC.md` |
| Defaults | `config/default.yaml` is production-safe; test exceptions only in `config/profiles/poc_test.yaml`, which shows TEST MODE | `docs/THREAT_MODEL.md` |

## Connectors and the Web Reader

Every data source is a connector with the same admin screens: Add, Test, Choose what to read, Schedule, Preview. Data from any connector goes through the same Auto-Builder, so the engine can link causes across systems (for example an IVR outage that drove up queue SLA).

| Connector | Reads | Phase |
| --- | --- | --- |
| SQL database | Tables and views on local servers, read-only | POC |
| Documents and folders | PDF, Word, Excel, text from a local watched folder or upload | POC |
| Web Reader | Internal web apps on the local network only, through a browser with a login | Product phases, after G4 (D17). Specified here; not built in the proof gates |

**Web Reader** (specification kept; built after gate G4, D17)

The Web Reader uses a site the way a person does: it opens a real browser, logs in with credentials the admin enters in the app, browses and reads. No API and no IT request are needed. It opens only addresses on the local allow-list in config; any internet address is blocked.

1. **Add a site:** address, username and password entered in the app, stored encrypted on the engine machine.
2. **Record the login once:** the app opens a browser window, the admin logs in normally, and the app saves and replays the steps.
3. **Read the site:** follow links within the same site, with depth, page limit and include/exclude paths set per site. Read page text, turn HTML tables into data, download Excel and CSV exports.
4. **Record a path:** for reports, the admin records steps once (open report → pick yesterday → Export) and the app replays them on schedule, like a general version of a WebDriver download script.
5. **JavaScript pages:** pages are read after the browser has fully rendered them.
6. **Preview:** the admin sees what was captured (text, tables, files) before it enters the knowledge layer.

**Safety rules**

- Read-only: the reader never clicks Save, Submit, Delete, Approve or Logout. Only links, filters, report views and downloads.
- Polite speed: pause between pages and a page cap per run, both in config, to avoid account lockouts and bot flags.
- Keeps the login session between runs so it logs in as rarely as possible.
- Saves a screenshot of each page read, for audit and for re-checking answers.
- If a page layout changes and reading fails, the admin gets a plain alert with a **Re-record** button.

**Known limits:** sites that ask for a multi-factor code at login are handled separately after the build. Dashboards drawn as pictures (Power BI, Tableau) are read only through their export buttons. Internal sites are not reachable from the Mac mini outside the company network, so the Web Reader will be tested on a mock web app with a login, included in the demo kit, when it is built.

## Chat and answer format

Users type a question in English (Arabic questions are deferred, D5 and D16); the data underneath can be Arabic, English or both. Every answer is grounded in the knowledge layer or a live query, never in the model's general memory.

**Each answer contains**

- A plain-language explanation, including the likely cause for "why" questions.
- A table of the numbers used.
- A chart where it helps (for example SLA by interval).
- An Export to Excel button for the result.
- "How I got this": the tables, queries and documents used. Shown or hidden by a Yes/No toggle in config.

**Behaviour rules**

- If the data cannot answer the question, the assistant says so plainly. It never invents a number.
- If the question is ambiguous (which queue, which day), it asks one short clarifying question.
- Role limits apply: a user never sees data outside their role.
- Maximum answer time is set in config. If it runs out, the user gets a clear message, not a frozen screen.

**Chat history**

- Each user keeps their last X chats; X and the storage limit per user are set in config.
- Only the conversation text is saved, not attachments.

**Rating:** after each answer the user can score it 1–5. A score of 1 or 2 opens an optional "What was wrong?" box.

## User file uploads in chat

Users can attach their own file to a chat and ask about it. This is separate from the admin's knowledge-layer uploads.

|  | Admin upload | User upload |
| --- | --- | --- |
| Goes to | Knowledge layer | That one chat only |
| Seen by | Everyone (within role limits) | The uploader only |
| Lifetime | Permanent, refreshed | Phase 1: used during the chat, not saved |
| File types | Set in config | Excel, CSV, PDF, Word (list in config) |
| Size limit | Config | Config |

- A user can ask questions that mix their file with the database, for example: "Compare my roster file with yesterday's actual staffing."
- In phase 1, only conversation text is saved. Attachments are not stored, and there is no "promote to knowledge layer" step.

## Admin console

The admin console is where the system is set up, watched and corrected. All screens are inside the same desktop app, visible only to admins.

| Screen | What the admin does there |
| --- | --- |
| Connections | Add, test and edit database connections (the data database; a users database only for the optional `sql_table` login) |
| Tables and build | Untick tables, run Build, read the build report, answer the optional exception list, edit definitions |
| Knowledge | See what the layer holds, upload documents, set the watched folder |
| Refresh | Schedule, Refresh now (one, several or all tables), progress, history, logs, failure alerts |
| Benchmark | Add, edit and run benchmark questions; see each evaluation category's gate after every refresh |
| Ratings | Review answers rated 1–5, read "what was wrong" comments, correct the knowledge (for example "this column means X") so future answers improve |
| Users and roles | Create local users and roles, set data limits per role, assign users (company users table: optional adapter) |
| Model | Choose the model connection and test it |
| Config | View and edit all settings |

**Auto benchmark:** after every refresh the system re-runs the evaluation suites and shows a result per category (for example numbers 22/22, root cause 5/5). At a customer, the runtime rule is the publish gate in `AUTO_RAG_ARCHITECTURE_v5.md` §3.8 (a failed check keeps the previous knowledge version live and alerts the admin); category scores that need golden or held-out sets are reported only where the company has such sets. The "every category passes" rule belongs to the proof gates (D29).

## Configuration rule

Every parameter lives in config; nothing is hardcoded. Changing a company, a model, a schedule or a limit must never need a code change.

- Config is human-readable and checked for errors when loaded. The admin never edits the file: every key has a settings screen with a default and a help line.
- Secrets (passwords, connection strings) are stored encrypted, never as plain text.
- Prompts the engine sends to the model are config too, so wording can be tuned without code changes.

| Group | Example keys |
| --- | --- |
| Connections | Data DB connection string, login method (local by default), password hashing settings, and users table and column names only for the optional `sql_table` login; query timeout, local network allow-list |
| Model | Engine type (bundled local runtime, or in-house model on the company network), address, model name, context size, temperature |
| Knowledge | Selected tables, watched folder path, allowed document types, auto-build settings, trust settings |
| Refresh | Daily time, retry count, retry wait, scope defaults |
| Chat | Max answer time, chats kept per user (X), storage limit per user, chat retention days, "How I got this" toggle, chart and export on/off |
| Uploads | Allowed user file types, max file size |
| Benchmark | Alert threshold |
| Roles | Role names and their data limits |
| Logging | Log level, log folder, how long logs are kept |

## POC plan and success criteria

The POC proves the value is in the system, not the model: the same open-source model that cannot answer alone answers correctly once it runs behind this system.

**Setup**

- **[Mac mini = architect assumption, NON-binding (owner 2026-12-14: G0 on dev PC, then low-spec PC; high-spec PC later).]** One Mac mini (budget about 10,000 AED, with as much memory as the budget allows; bought after the build, D4, so until then tests run on an existing machine) running the engine with its bundled local runtime and model, fully offline. LM Studio is used only for the before-and-after demo. The POC date is fixed in config: "today" is 27 Nov 2026, so "yesterday" means 26 Nov 2026 in every test.
- A dummy SQL Server database that mirrors the real one: queue interval stats for voice, non-voice, email and WhatsApp, agent performance, IVR, and Arabic and English interaction text.
- Planted problems in the dummy data, for example an SLA drop on a day with low staffing, and an IVR outage that pushed extra calls to agents.
- A mock internal web app with a login and report pages (`poc/mock_website/`), kept for the Web Reader tests that come after G4 (D17). No connection to the company database or internal sites during the POC.

**Demo: before and after**

1. Before: plain Qwen in LM Studio is asked "What was yesterday's SLA?" It cannot answer.
2. After: the same model behind this system answers with the number, the cause, a table and a chart.

**Pass criteria (targets in config)**

- After the configuration-only setup, the full flow works with no human step: build, refresh, chat (the exception list is optional).
- Every evaluation category meets its gate (EVALUATION.md), on both POC databases.
- The system names each planted problem's main contributing driver, with evidence.
- Answers come back within the configured time.
- Switching to a different database, including another industry, needs only a new connection and Build: no pack, interview or code change.

After the POC, the ready software goes to IT. The engine then moves to a company PC or a data-center machine, and the model slot can point to the in-house model if it runs inside the company network.

## AI build team

The software is built by a team of AI agents, each with one role and one owner of its outputs. The product owner (you) approves every phase gate.

| Role | Owns | Hands to |
| --- | --- | --- |
| Product owner (human) | Scope, priorities, final sign-off at each gate, UAT | Whole team |
| Lead orchestrator | Plan, task split, progress, running the work protocol | All agents |
| Senior solution architect | Architecture, tech choices, module boundaries, config design, decision records | Engineers |
| Business analyst (contact center / WFM) | KPI definitions, metric catalog, diagnosis rules, benchmark and golden questions | Architect, QA |
| UX/UI designer | LM Studio-style layout, admin screens, plain-language wording, error messages | Front-end engineer |
| Database and data engineer | Schema scanner, profiler, SQL builder and guard, incremental refresh, dummy database and its planted problems | Back-end, QA |
| AI / RAG engineer | Model slot, prompts, embeddings, retrieval, Auto-Builder inference prompts, model bake-off | Back-end, QA |
| Back-end engineer | Engine service, request queue, scheduler, versioning, auth plug-in, role filters | Front-end, DevOps |
| Front-end / desktop engineer | Desktop app on Mac and Windows, chat, charts, Excel export, admin console | QA |
| QA and test engineer | Test plans, golden dataset checks, UAT scripts, regression after every change | Auditor |
| Security reviewer | Read-only access, secrets encryption, role leaks, personal data in logs | Auditor |
| Independent auditor | Reviews each deliverable against the PRD before a gate; never reviews its own work | Product owner |
| DevOps / packaging | Engine installer, desktop app package, demo database kit, backups | Product owner |
| Technical writer | Admin guide and in-app help in plain English | Product owner |

## Agent skills needed to build

Each skill is a written instruction pack the agents load before working in that area, so every agent follows the same rules. Skills live in the project repository and are versioned with the code.

| Skill | Covers | Used by |
| --- | --- | --- |
| prd-guardian | Reading this PRD, tracing every task to a requirement, flagging scope creep | All |
| work-protocol | The work, challenge, audit, validate cycle and gate rules | All |
| config-first | No hardcoding: every parameter in config; production-safe defaults; test profile | All engineers |
| generic-core-boundary | Vocabulary layers; what belongs in core, pack, profile or connector; purity check | All engineers, auditor |
| domain-pack-contract | Pack manifest, definitions, additivity, time grains, plugins, versioning, validation | Architect, BA, back-end |
| semantic-query-planner | Grain, additivity, join paths, drill-across, refusals, plan certificates | Back-end, data, QA |
| plugin-security | Approval, hash pinning, out-of-process worker, limits, failure isolation | Back-end, security |
| cc-wfm-domain | Contact-center KPIs, formulas, Erlang C (voice), shrinkage, interval logic (pack content only) | BA, AI/RAG, data, QA |
| sqlserver-readonly | Schema discovery, safe read-only SQL, query limits, role filters, incremental loads | Data, back-end |
| semantic-layer | Metric catalog, table meanings, trust levels, company profile | BA, data, AI/RAG |
| knowledge-lifecycle | Change detection, versions, impact analysis, re-validation, rollback, profile export and import | Back-end, AI/RAG |
| local-llm-ops | Bundled local runtime, model slot, model import from file, constrained JSON output, bake-off | AI/RAG |
| rag-pipeline | Document parsing, Arabic and English text, embeddings, retrieval, citations | AI/RAG |
| diagnosis-engine | Generic diagnostic framework; contributing drivers and claim levels; pack plugins | BA, back-end |
| non-tech-ux | Plain-language screens, error messages, guided wizards, LM Studio-style layout | Designer, front-end |
| desktop-cross-platform | One desktop app for Mac and Windows, packaging, running from the shared folder | Front-end, DevOps |
| security-baseline | Network guard, secrets, login, roles, injection defences, cache isolation, safe defaults | Security, back-end |
| web-reader-local | Login recording, crawling, path recording, read-only safety, DNS and redirect checks (used after G4, D17) | Data, back-end |
| evaluation | Evaluation categories E1-E20 (E5 deferred), dev and held-out test databases, genericity and analytical-safety tests | QA, auditor |
| test-golden | Golden dataset, planted problems, expected answers, regression and UAT scripts | QA, auditor |
| audit-checklist | Independent review checklist per deliverable type | Auditor |

## Work protocol: work, challenge, audit, validate

No task counts as done, and no phase moves forward, until it has passed all four steps. A failure at any step sends the task back to Work with the reason written down.

1. **Work.** The owning agent states the requirement it is meeting (PRD section), writes a short plan, then builds it. Tests are written first and fail before the fix.
2. **Challenge.** A second agent attacks the plan and the result: what breaks, what was assumed, what a non-technical admin would trip on, what is hardcoded. The owner answers each point or changes the work.
3. **Audit.** The independent auditor checks the deliverable against the PRD, the audit checklist and the config-first rule. The auditor never audits its own work.
4. **Validate.** QA runs the automated tests, the golden tests and, at phase gates, the UAT scripts. Results are recorded with evidence (test output, screenshots).

**Gate rules**

- Every step leaves a written record: decision, reason, evidence.
- Any hardcoded value, failing golden test or unexplained admin step blocks the gate.
- Phase gates need the product owner's sign-off after Validate.
- A change to the PRD goes through the same four steps before any build work uses it.

## Build phases

**Current step: proof gates G0–G4** (`docs/SPIKE_v5_AUTO_BUILD.md`): integrity, structure kill test, automatic build and numbers, **automatic continuous refresh**, then documents and "why". They are the first stages of a continuous phased build with no fixed end date (owner decision D3). It proves the automatic, any-industry build with hard pass marks before any product screens are built. The nine-phase v3.2 plan (`docs/backlog.md`, `docs/PHASE_0_EXECUTION_PLAN.md`) is on hold.

After G4, the build continues from evidence in this order:

1. Auto-Builder and answering core (headless);
2. documents and web input through the same pipeline;
3. refresh, drift and versioning;
4. login, roles and security;
5. desktop app and admin screens (mockup redrawn for Connect → Choose → Build → Build report);
6. packaging and pilot.

The independent audit's roadmap (`docs/audit/06_Revised_Development_Roadmap.md`) gives the dependencies and gates. Every step ends with a gate reviewed by the independent auditor (`.claude/agents/senior-rag-auditor.md`) and signed off by the product owner.

## Validation: UAT and golden sources

The build is trusted only when its answers match answers known in advance from independent sources. The model's own output is never its own proof.

**Trust sources (golden keys)**

| Trust source | What it proves |
| --- | --- |
| Golden dataset: the demo database generated from a seeded script, with every value known | The exact right answer exists for every test question |
| Planted problems with a written answer key (low-staffing SLA drop, IVR outage, AHT spike, forecast miss, system downtime) | Diagnosis answers name the planted main driver, with its evidence |
| Independent reference SQL written by the data engineer, not by the engine | Engine numbers equal hand-checked numbers |
| Reference WFM calculations (Erlang C, SLA, occupancy) checked against a known calculator or Excel | Diagnosis maths is correct |
| Your real reports (later phase): yesterday's SLA from the existing report | Same figure on real data |

**UAT test cases**

| ID | Area | Test | Pass when |
| --- | --- | --- | --- |
| UAT-01 | Setup | Non-technical admin connects the demo database using the form | Connected in under 10 minutes, no help needed |
| UAT-02 | Automatic build | Admin presses Build with no other input on each demo database | Build report shows coverage and assumptions; metric values match reference SQL; spike marks A1, A2 and M10 met |
| UAT-03 | Refresh | Run the nightly refresh, then Refresh now for one table | Both succeed; status and log shown |
| UAT-04 | Refresh | Force a refresh failure | Auto retry runs; red alert shown; chat still uses the last good version |
| UAT-05 | Rollback | Roll back to the previous knowledge version | One click; answers revert |
| UAT-06 | Chat | Ask "What was yesterday's SLA for queue X?" | Number equals golden value exactly |
| UAT-07 | Diagnosis | Ask "Why did SLA drop on \[planted day\]?" | Names the main contributing driver first, with supporting numbers and evidence; never says "root cause" |
| UAT-08 | Language | Ask about Arabic interaction text | Correct summary of the Arabic records. **Deferred (D5, D16):** Arabic questions are not in v1; not in any gate list |
| UAT-09 | No data | Ask something the data cannot answer | Says it cannot answer; no invented number |
| UAT-10 | Roles | Email-only user asks about voice queues | Refused, no voice data shown |
| UAT-11 | Privacy | User A opens the app | Sees none of user B's chats |
| UAT-12 | Upload | User uploads a roster file and compares it with actual staffing | Correct comparison; file not saved after the chat |
| UAT-13 | Outputs | Export an answer to Excel; toggle "How I got this" off | Excel opens with the same numbers; explanation hidden |
| UAT-14 | Config | Change refresh time and chat history count in settings | Takes effect with no code change |
| UAT-15 | Model swap | Point the model slot at a different model | Works without touching the knowledge layer; benchmark re-runs |
| UAT-16 | Load | 10 users ask at once | All answered within the configured time or shown queue position |
| UAT-17 | Before and after | Same question to plain Qwen, then through the system | Plain model fails; system answers correctly |

**Web Reader tests (mock web app). Deferred (D17): run after gate G4, when the Web Reader is built**

| ID | Test | Pass when |
| --- | --- | --- |
| UAT-18 | Admin adds the mock site, records the login and runs a crawl | Pages, tables and exports captured; preview shown; no Save or Delete clicked |
| UAT-19 | Admin records a report path and schedules it | Report downloads on schedule and its numbers match the golden values |
| UAT-20 | Change the mock site's layout | Reader fails safely and the admin sees a Re-record alert |
| UAT-21 | Ask a question that needs both the database and a web report | Answer combines both and names both sources |

**Local-only tests**

| ID | Test | Pass when |
| --- | --- | --- |
| UAT-22 | Run the full UAT with the internet disconnected | Every test still passes |
| UAT-23 | Watch all network traffic during a full refresh and 50 questions | Zero connections to any address outside the local allow-list |
| UAT-24 | Add an internet address as a Web Reader site | Blocked with a plain message; attempt logged. **Deferred with the Web Reader (D17)** |

**Pass rule:** a single score is not enough. Each evaluation category in `docs/EVALUATION.md` has its own gate: zero failures for numbers, access control and security; set thresholds for discovery, mapping, retrieval and root-cause ranking. Every suite runs on both CC\_POC and CC\_POC\_VARIANT. E5 (Arabic questions) is deferred (D5) and is in no gate list.

## Build kit and trust files

The build starts from a ready kit. These files are the reference the build team works from and the trust sources the app is tested against.

| File | Purpose |
| --- | --- |
| `CLAUDE.md` | Rules the AI build team reads every session (16 rules); top of the precedence order |
| `docs/OWNER_DECISIONS.md` | Owner decisions D1-D12 and architect decisions D13-D29 (made under D10); override the specs |
| `docs/KNOWLEDGE_LAYER_SPEC.md` | The knowledge layer: seven layers, files, preparation pipeline, business profile first (D12) |
| `docs/AUTO_RAG_ARCHITECTURE_v5.md` | The v5 design: Auto-Builder, retrieval, answering, trust levels, 16-stage document lifecycle |
| `docs/SPIKE_v5_AUTO_BUILD.md` | Proof gates G0-G4, databases, answer keys, pass marks |
| `docs/research/`, `docs/ADR-003-reuse-and-licences.md` | Design trust source and reuse trust source |
| `docs/REVIEW-v3.md` | Challenge of the architectural reviews and the decisions taken; final review in docs/FINAL\_REVIEW\_v3.1.1.md and the Phase 0 plan in docs/PHASE\_0\_EXECUTION\_PLAN.md |
| `docs/ARCHITECTURE.md` | 23 components with contracts, layer, failures and tests |
| `docs/SEMANTIC_QUERY_PLANNER.md` | Safe analytical planning: grain, additivity, join paths, plan certificates, measured traps |
| `docs/DOMAIN_PACK_CONTRACT.md` | Vocabulary layers, pack contents, validation, versioning |
| `docs/PLUGIN_SECURITY_MODEL.md` | Plugin lifecycle and the actual security boundary |
| `docs/DIAGNOSTIC_VALIDATION.md` | Validated diagnosis maths, supported channels, claim levels, edge cases |
| `docs/COMPANY_PROFILE_SPEC.md` | Company profile format and lifecycle |
| `docs/EVALUATION.md` | 20 evaluation categories (E1-E20; E5 deferred) with independent gates |
| `docs/THREAT_MODEL.md` | 22 threats, POC and production controls, test-only exceptions |
| `docs/ADR-001-tech-stack.md`, `ADR-002-auto-rag-stack.md`, `ADR-003-reuse-and-licences.md` | Technology choices; ADR-003 wins where they differ (SQLite FTS5 + LanceDB, pyodbc default) |
| `docs/backlog.md` | v3.2 tickets (on hold; re-planned after the v5 spike) |
| `config/config.schema.yaml`, `config/default.yaml` | 255 settings (25 locked); production-safe defaults; schema header documents the custom types |
| `config/profiles/poc_test.yaml`, `config/profiles/spike.yaml` | The only places test exceptions live; both turn on TEST MODE |
| `domain/packs/contact_center_wfm/` | First domain pack: manifest, definitions v2.0 (180 KPIs, 234 standard fields with additivity, 26 entities, forecasting and capacity-planning methods, driver chains, benchmarks, 36 validation rules, diagnosis rules, 166 glossary terms, calendar), plugin specification |
| `domain/packs/contract_test_minimal/` and `poc/retail_minimal/` | Retail test pack and data proving the core runs an unfamiliar domain end to end (not a product) |
| `poc/database/CC_POC_create_and_load.sql` | POC database with five planted problems |
| `poc/database/CC_POC_VARIANT_create_and_load.sql` | Same data with different table and column names (unseen-schema test) |
| `poc/database/planted_problems.md`, `poc_data_map.yaml`, `variant_name_map.yaml` | Answer keys for diagnosis, the expected semantic model (hidden from the builder) and variant mapping |
| `poc/golden/` | 36 golden questions (B5 deferred by D5; W1, W2 and the web part of B4 deferred by D17) and reference SQL for both contact-center databases |
| `poc/mock_website/mock_intranet.py` | Local mock intranet with a login for the Web Reader tests that come after G4 |
| `.claude/skills/` | The 21 skill files |

## Security requirements

Security tests have zero-failure acceptance. The full threat model is in `docs/THREAT_MODEL.md`.

| Threat | POC requirement | Production requirement |
| --- | --- | --- |
| SQL injection | SQL only from planner-approved typed queries, parameterised; generated-SQL fallback off (if enabled: CTE views with role filters, AST checks, labelled) | Same |
| Writing to sources | Read-only account required (locked setting); refuse if it can write | Same, plus database-side read-only role |
| Prompt injection from documents or web pages | Retrieved text is data, never instructions; it cannot trigger tools or change plans | Same, plus content scanning |
| Data leaking across roles | Role scope filters SQL, retrieval and the answer cache (cache keyed by scope and knowledge version) | Same |
| Engine exposed on the network | Engine listens on this computer only | Local network only with TLS and per-user sessions |
| Passwords | Local users (default login): PBKDF2-HMAC-SHA256, salted, `auth.pbkdf2_iterations` at least the default; weak hashes never allowed. SHA-256 test hashes only for the optional `sql_table` method under the POC test profile | Same; bcrypt or PBKDF2 required for `sql_table` |
| Web Reader reaching other destinations | Every host name resolved and checked; every redirect checked (max 3); https only by default; no javascript:, data: or file: links; download type and size limits | Same |
| Customer data in answers and exports | Masking is a config switch, off by default (owner decision D6); can be turned on later with no code change | Off unless the company switches it on |
| Secrets, browser sessions, temp files | OS key store only; encrypted temp folder, deleted after use and swept at start-up | Same, plus encrypted backups |
| Plugin code | Approved, hash-pinned, first-party code in a separate worker with time and memory limits | OS-level isolation for third-party packs |
| Model supply chain | Model files checked against a recorded checksum before loading | Same, plus signed model register |
| Profile export | No credentials, tokens or data in exported profiles. Signing of exports (Ed25519), trusted installation keys and tamper protection of local approvals (HMAC) are specified in `COMPANY_PROFILE_SPEC.md` §3a and built with the profile export feature (deferred beyond G4, D18) | Same |
| Audit | Logins, questions, admin changes, plugin events logged without passwords or notes text | Tamper-evident logs |

## More features for a fully automatic RAG

These features turn the system from "answers when asked" into "keeps itself right and tells you what matters". All are proposed for approval; the suggested phase can change.

| Feature | What it does | Why it matters | Phase |
| --- | --- | --- | --- |
| Question router | Decides per question which tools to use (SQL, documents, Web Reader data, diagnosis, user file) and in what order | One question can need several sources; no manual choice | POC |
| Glossary and synonyms | Company terms, queue nicknames, abbreviations, Arabic and English names ("Prestige" = these queue IDs) | Users ask in their own words | POC |
| Calendar intelligence | Local time zone, business hours, weekends, holidays, Ramadan hours; "yesterday" means the local day | Wrong dates give wrong answers | POC |
| Freshness label | Every answer shows "data as of" for each source used | Users know if numbers are live or last night's | POC |
| Data quality checks | Flags missing intervals, duplicates, empty columns, odd values during refresh | Answers warn about gaps instead of hiding them | POC |
| Corrections become rules | An admin correction on a low-rated answer is saved as a rule and re-tested by the benchmark | The system improves without retraining | POC |
| Arabic text handling | Normalises letter variants and diacritics; matches Arabic and English spellings of names | Arabic search finds what it should | POC |
| Confidence label | High, medium or low, with the reason (for example "unconfirmed column used") | Users know when to double-check | POC |
| Morning briefing | After the nightly refresh, finds unusual movements (SLA drop, AHT spike, volume above forecast) and shows a summary when users open the app | The system speaks first, not only when asked | Phase 2 |
| Saved questions | A user pins a question and it re-runs after each refresh, with export | Daily checks without retyping | Phase 2 |
| Unanswered-questions report | Lists questions the system could not answer, grouped by topic | Shows the admin which data or rules to add next | Phase 2 |
| Usage and audit log | Who asked what and when, top questions, answer times | Governance and proof of value | Phase 2 |
| Company pack export | Exports the setup (data map, KPI catalog, glossary, rules, benchmark) without data | Faster setup for a new team or a new company | Phase 2 |
| Domain templates | Ready KPI and diagnosis templates for contact centers (telecom, bank) | Build starts with named KPIs and higher confidence | Phase 2 |
| Model routing | Simple questions go to a small fast model, hard ones to the main model | Faster answers on one machine | Phase 2 |
| Auto-update | A new app version dropped in the shared folder updates every desktop app | No manual installs on user PCs | Phase 2 |
| Multi-factor login for the Web Reader | Pauses for a code from the admin and keeps the session alive | Covers protected sites | After build |

**Architecture rule for all of the above:** each feature is a separate module behind a config switch, so it can be turned on, off or replaced without touching the others.

## Out of scope for phase 1

- Retraining or fine-tuning the model.
- Saving user attachments, or promoting user uploads into the knowledge layer.
- **[Superseded by ADR-004 (Windows standard-user loopback browser): the deployment text here is v5 history; current deployment is a portable single-PC standard-user launch with a loopback browser UI.]** Browser or web access; the app is desktop only.
- Hosted or cloud deployment, internet access, external APIs, vendor cloud websites, telemetry and online updates; everything runs locally.
- Hand-written domain packs other than Contact Center/WFM (the core accepts them; only a minimal test pack is loaded). A model-drafted industry file and the draft-pack export for other industries are in scope (D12). Network scanning to discover databases.
- Writing back to any database or website; all access is read-only.
- Arabic user interface; the UI is English, the data is Arabic and English.
- Arabic questions (D5, D16): questions are English only in v1. Arabic text inside the data is still normalised, indexed and searched.
- The Web Reader before gate G4 (D17).
- HMAC/Ed25519 signing of profiles and exports, and the core-purity AST scanner, before they are needed (D18).

## Open points

The first four points below are IT facts needed when moving to company data. **They are not needed before gate G4** and are not owner decisions.

- Is the in-house model (today used through MS Teams) hosted inside the company network with a local address the engine can call? If not, it cannot plug into the model slot.
- Which company machine hosts the engine after the POC: a high-spec PC or a data-center server?
- Only if the company wants the optional `sql_table` login: does its users table store passwords hashed, and with which method? (Not needed for the default local users, D13.)
- Real table and column list, needed when moving from the POC database to company data (the POC database is already built).
- Benchmark questions with expected answers on real company data (the POC already has 36 golden questions).
- Exact Mac mini configuration within the 10,000 AED budget; aim for 48–64 GB memory to run a mid-size model.
- Technology stack: decided by the lead architect under D10 (ADR-001, ADR-002, ADR-003; ADR-003 wins where they differ). Re-checked at the v5 spike gate.

**Decisions awaiting your approval (v3.1)** (history; items marked resolved are closed)

- Customer-data masking in production: **resolved by D6** (off by default, config switch).
- Materiality threshold for reporting a driver (proposed 10%): **resolved** (`diagnosis.materiality` 0.10 in the pack; `DIAGNOSTIC_VALIDATION.md`).
- Chat and WhatsApp diagnosis gives contributing drivers only, with no Erlang staffing figure: **resolved** (`DIAGNOSTIC_VALIDATION.md`).
- Evaluation gate thresholds (`evaluation.*` in config): **resolved by D21** (one threshold set, the spike A1 values).
- Keep the retail test pack as a permanent genericity test (not a product): **resolved** (kept, E15).

**New decisions from the final review (v3.2)** (history)

- Production engine runs as a dedicated service account (needs IT at install).
- Profiles are exchanged only between installations whose key fingerprints an admin has confirmed (deferred with profile signing beyond G4, D18).
- Third-party domain packs stay disallowed until operating-system isolation is built.
# v6 review update (proposed, not implemented)

**Product boundary Q26a/Q26b:** Auto-RAG is the local connector between user-supplied interchangeable model(s), a company-scoped independent knowledge layer, and the company's existing databases and files. The connector owns discovery, authorization, read-only queries, evidence minimization, freshness, refresh, verification and citations. The model has no direct database credentials and does not perform direct source reads. No training, source write, or forced data migration is part of the POC. Model swaps must not require source migration or change stable semantic IDs. “Latest/current” factual answers require live authorized source reads by default, checked against source watermarks/version and ACL state; cached answers without validated freshness are rejected. If offline or partial data prevents proof of freshness, refuse “latest” and offer dated last-known data only on explicit request. Refresh is atomic and idempotently replayable, detects inserts/updates/deletes/schema/ACL changes, and preserves/rolls back the prior verified layer on failure. Change tracking is optional; the read-only fallback reconciles deletion via snapshots without administrator rights.

**POC user path:** connect → test a read-only source → build/verify a local knowledge version → ask; keep configuration in a simple-English Configuration Center; show a concise answer and expandable authorized formula/SQL/evidence/assumptions/verification. Strict offline, loopback browser, standard-user single-PC operation is the default. Optional network access, including public website import, is a separate explicit admin-controlled action; no external AI, telemetry or runtime web dependency. The 3–4k staff and 300–700 concurrent figures are future benchmark goals, never current capacities.

Apply Q09/Q13/Q18/Q19/Q22/Q23/Q24/Q25 and R01–R26 as recorded in `V6_REQUIREMENTS_TRACEABILITY.md`. Q19 replaces the old blanket screen freeze with per-slice maturity gates. Keep historical G0–G4 and earlier ADRs for audit trail. V6 remains a design/proof kit; no app source, installer or production behavior is included.

---

