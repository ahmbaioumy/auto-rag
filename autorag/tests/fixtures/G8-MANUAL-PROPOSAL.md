# G8 manual and glossary proposal (UNTESTED)

## Sign in
Purpose: open your account. Enter your name and password, then select Sign in. If an error appears, read it and correct the field it names.

## Change password
Purpose: protect your account. Enter a new password twice. If the entries do not match or the password is rejected, follow the message and try again.

## First run
Purpose: prepare the app for first use. Follow each step in order. If a step fails, read the message and ask the administrator for help.

## Ask and answer
Purpose: get an answer supported by sources. Enter a question and select Ask. Read each source line. Open Why this answer for the explanation. A stale label means information may be old. If the app refuses, do not treat an answer as available. Cancel stops a running request. Helpful and Not helpful record a thumb.

## Status
Purpose: see app and refresh state. Check each source, then the engine and model. If a source is stale or a component is unavailable, ask the administrator.

## Users
Purpose: review accounts, roles, and account status. Check the table. Locked means sign-in is blocked. Must change password means the user needs to update it after sign-in.

## Settings groups
Read each setting description and help before changing it. Secret fields accept a new value; leave them empty to keep the saved value. Locked fields cannot be changed.

### app

Purpose: Language of the app screens.

Settings an administrator may change:
- App language: Language of the app screens.
- Time zone: Time zone for 'today', 'yesterday' and schedules.
- First day of week: First day of the week for weekly figures.
### network

Purpose: Company server names the app is allowed to reach, in addition to this computer. Keep the default for offline-only use, or add approved internal database, backup, or company AI servers. Internet addresses are always blocked.

Settings an administrator may change:
- Local engine port: Port desktop apps use to reach the engine.
- Client engine address: Address desktop apps use to reach the engine machine.
- Encrypt client-to-engine traffic: Encrypt traffic between desktop apps and the engine. Required before allowing network access.
### sources

Purpose: Databases to read. Each has server, database, username, password (encrypted) and a Test button.

Settings an administrator may change:
- Credential vault backend: Passwords are kept in the computer's protected store, never in files or profiles.
- SQL Server driver: How the app talks to SQL Server (pymssql is the zero-admin default; python-tds is gated by sources.python_tds_enabled).
- Max concurrent SQL queries: Most queries the app runs on a source at the same time, to protect the source system.
### documents

Purpose: Largest document the app will read.

Settings an administrator may change:
- Max document file size (MB): Largest document the app will read.
- Enable scanned PDF text recognition (OCR): Read scanned PDFs with the local text-recognition model. Slower.
- Stale document alert age (days): Warn when a document has not changed for this many days.
- Inherit access scope from folder: Documents inherit the access scope of the folder or site they came from.
### web_reader

Purpose: Control whether the Web Reader is used.

Settings an administrator may change:
- Default crawl link depth: How many links deep to follow from the start page.
- Default max pages per site: Most pages read per site per run.
- Pause between page fetches (sec): Wait between pages so the site does not lock the account.
### auto_build

Purpose: Use every readable table unless you untick it.

Settings an administrator may change:
- Include all readable tables by default: Use every readable table unless you untick it.
- Require admin build review before chat: Off = chat opens as soon as the automatic build passes its deterministic checks (and roles are set). On = chat also waits until an admin opens the build report.
- Minimum accepted knowledge precision: Target precision used to set the confidence threshold for 'accepted' knowledge. Accepted knowledge is always labelled; only proven knowledge is shown without a label.
### knowledge

Purpose: Folder holding domain packs.

Settings an administrator may change:
- Active domain pack: Industry pack that adds named KPIs and specialist calculations. Empty = chosen automatically: the pack that matches the industry in the business profile (knowledge.business_profile) is used when one is installed; otherwise no pack is used and the local model drafts an industry file. A pack name = use that pack. none = use no pack even if one matches (tests and comparison runs). Changing it re-runs the build.
- Deleted-rows full check frequency: How often tables without keys are fully compared to find deleted rows.
- Knowledge versions kept for rollback: How many past knowledge versions to keep for rollback.
### refresh

Purpose: How much a column's value pattern may shift (same name and type) before its proven knowledge is re-checked.

Settings an administrator may change:
- Update schedule: Run the update once a day at a set time, or every few hours between two times.
- Hours between updates: Used with the every few hours schedule.
- First update of the day: Used with the every few hours schedule.
- No update starts after: Used with the every few hours schedule. A time before the first one means the next morning.
- Update days: Days on which scheduled updates run.
- Semantic drift alert threshold: How much a column's value pattern may shift (same name and type) before its proven knowledge is re-checked.
- Default daily refresh time: Fallback start time used by any source that has no schedule of its own.
- Default SQL refresh schedule: Default schedule for SQL sources: a cron-like expression, or the word daily_time to use the fallback time above. Override per source in refresh.per_source_overrides.

Typical problem and remedy: A closed app cannot run a schedule by itself. Use an explicit computer task or an always-on host. Missed runs show a stale state.

### model

Purpose: Chooses which local AI model server the app uses on this computer. Leave on the default user-supplied local server unless you are using the bundled model runner.

Settings an administrator may change:
- Local AI server URL: Address of another local model server. Must be on the allow-list.
- Model context window (tokens): How much text the model can read at once.
- Model response randomness (temperature): Lower = more consistent answers.
### conversation

Purpose: Longest wait for an answer before a clear message is shown.

Settings an administrator may change:
- Max wait time per answer (sec): Longest wait for an answer before a clear message is shown.
- Saved chats kept per user: Number of past chats each user keeps.
- Chat storage limit per user (MB): Storage limit for each user's chats.
### uploads

Purpose: File types users are allowed to attach in chat. Currently disabled and hidden until upload safety rules are added.

Settings an administrator may change:
- Max chat upload size (MB): Largest file a user can attach.
- Retain user chat uploads: Phase 1 keeps no attachments after the chat.
### auth

Purpose: Controls where user accounts and passwords are stored. Locked to app-managed local accounts with bulk spreadsheet import, first-login password change, and admin reset.

Settings an administrator may change:
- Password hashing algorithm: How passwords are stored. Local users are always stored with pbkdf2_sha256 (strong, salted, slow). For the sql_table method this names the method your users table already uses. sha256_salt_prefix is for POC test data only.
- Password scramble strength (iterations): How many times a password is scrambled before it is stored. Higher is safer and slightly slower at login. The default follows current industry guidance for PBKDF2-SHA256; do not lower it.
- Minimum password length: Shortest password the Users screen accepts for local users.
### roles

Purpose: Each role: name, data it can see (ALL, FROM_USER = the list on each user's own record, or a fixed list of values of the scoping dimension), admin rights.

Settings an administrator may change:
- Access scoping dimension: Which dimension limits data access (for example a team, branch or queue). Chosen from the dimensions the build found.
### benchmark

Purpose: Alert when any category score drops by this many points.

Settings an administrator may change:
- Benchmark score drop alert (points): Alert when any category score drops by this many points.
### evaluation

Purpose: Lowest F1 score of the automatically built semantic model on each held-out database the builder never saw. Wrong additivity on held-out databases must be zero regardless.

Settings an administrator may change:
- Min Arabic retrieval recall@5 (%): E5 (Arabic questions). DEFERRED by owner decision D5: v1 accepts English questions only, so this is not a gate. The key stays so the gate can be switched on when Arabic questions are built.
- Min answer faithfulness (%): Share of document-based sentences that must be supported by the cited passage.
- Planted root causes ranked first: E8: planted causes that must be ranked first (out of 5).
### trust

Purpose: Let inferred knowledge produce numbers, always with its assumption shown in the answer. Off = only verified knowledge gives numbers (more refusals).

Settings an administrator may change:
- Allow labelled inferred knowledge in answers: Let inferred knowledge produce numbers, always with its assumption shown in the answer. Off = only verified knowledge gives numbers (more refusals).
- Min confidence for inferred knowledge: Below this, an item is low confidence: it never produces numbers and the app asks a clarifying question instead.
- Demote affected knowledge on schema change: Lower affected items to unverified when source columns change.
### planner

Purpose: Share of expected time buckets that must exist before a total is given without a warning.

Settings an administrator may change:
- Min time-bucket coverage (%): Share of expected time buckets that must exist before a total is given without a warning.
- Default versioned-data rule: Which version of versioned data (for example forecast snapshots) is used.
### answer

Purpose: Controls whether the AI may write a custom read-only query when a question does not match a standard report. Keep off unless specifically enabled for controlled evaluation.

Settings an administrator may change:
- SQL self-correction retry rounds: Times the app may fix and retry a query that failed to run.
- Model samples for confidence check: Extra model runs used only to judge confidence, never to pick the answer.
- Max model calls per question: Most model calls one question may use, to keep answers fast.
### retrieval

Purpose: Largest document piece. Documents are split at headings and paragraphs first.

Settings an administrator may change:
- Keyword search top-K candidates: Candidates taken from keyword search.
- Max document chunk size (tokens): Largest document piece in model tokens (capped by the installed embedding model limit).
- Document chunk overlap (tokens): Text repeated between neighbouring pieces so meaning is not cut. Must be smaller than the piece size.
- Max parent passage size (words): Largest parent passage kept for context, counted in words. Never crosses a section or sheet border.
### privacy

Purpose: Hides customer names, phone numbers, emails, and IDs in answers, exports, and evidence panels. Keep on by default; turning it off shows a privacy warning.

Settings an administrator may change:
- Log customer note text (troubleshooting): Never log notes text unless switched on for troubleshooting.
- Shortest hidden value checked before release: Values shorter than this are not checked. Hidden values shorter than this many letters or digits are not searched for in answer text (short or numeric codes would block ordinary answers). Their fields are still removed, and each skip is recorded as "not release-checked".
### temp_files

Purpose: Where the engine keeps temporary files (uploads in chat, downloads, parsing).

Settings an administrator may change:
- Encrypt temporary files: Encrypt temporary files.
- Delete leftover temp files older than (hours): At start-up, delete leftover temporary files older than this.
### plugins

Purpose: Always on. Pack calculations run in a separate worker process.

Settings an administrator may change:
- Plugin crash limit before auto-disable: Crashes within ten minutes before a plugin is switched off.
### logging

Purpose: How much detail goes in the logs.

Settings an administrator may change:
- Log detail level: How much detail goes in the logs.
- Log retention (days): Logs older than this are deleted.
### backup

Purpose: Where backups of setup and knowledge go.

Settings an administrator may change:
- Daily backup time: When the daily backup runs.
- Number of backups retained: Number of backups kept.
### features

Purpose: Choose sources per question automatically.

Settings an administrator may change:
- Enable automatic question router: Choose sources per question automatically.
- Enable morning briefing (Phase 2): Phase 2: summary of unusual movements after each refresh.
- Enable saved questions (Phase 2): Phase 2: pin questions to re-run after each refresh.
### diagnosis

Purpose: Smallest relative driver impact reported as meaningful rather than within normal range.

Settings an administrator may change:
- Minimum meaningful driver change: Smallest relative driver impact reported as material rather than within normal range.
### verifier

Purpose: Longest time allowed to verify answer numbers against live query results before failing closed safely.

Settings an administrator may change:
- Answer verification timeout (ms): Longest time allowed to check answer numbers before failing closed safely.
- Answer decimal rounding tolerance: Maximum rounding difference allowed for verified decimal/currency answers.
- Answer percent rounding tolerance: Maximum fractional difference allowed after canonical percent normalization.
### discovery

Purpose: Folder where each structure scan saves its result file. Earlier results are kept so you can go back to them.

Settings an administrator may change: Not decided yet.
### refresh_capture

Purpose: Limits how much the app reads from a data source in one refresh, so that a very large table cannot be read without end. A refresh that reaches a limit is reported as incomplete and nothing is published from it. Keep the recommended values unless a refresh reports that it is incomplete.

Settings an administrator may change:
- Max pages per source capture: Maximum number of paginated source pages fetched during a single refresh capture before failing closed as incomplete.
- Max records per source capture: Maximum number of records fetched during a single refresh capture before failing closed as incomplete.
- Default SQL capture page size: Default number of rows requested per keyset SQL page during refresh capture (clamped below sources.max_rows_per_query minus lookahead_rows so completion is never decided on a capped query).
- SQL capture lookahead rows: Number of extra lookahead rows requested beyond the page size to detect whether more rows exist without relying on a capped query result.

### doc_worker

Purpose: Settings of the separate helper program that reads documents.

Settings an administrator may change:
- Worker wait poll interval (seconds): Lower values respond faster; higher values reduce idle CPU polling.
- Worker teardown wait (seconds): Used after TerminateProcess before revoking temporary ACL grants and deleting the profile.
- Worker pipe buffer size (bytes): Larger buffers help when workers return large JSON payloads.
- Worker ACL command timeout (seconds): Raise only if the runtime or model directory contains very many files on slow storage.

## Glossary

- **Allowed values:** Choices accepted for a setting.
- **Default:** The value used when no other value is set.
- **Level:** Whether a setting is basic or advanced.
- **Recommended:** The value suggested for normal use.
- **Answer source:** A document or record shown to support an answer.
- **CSRF token:** A hidden form value used to check that an action came from this app.
- **Engine:** The part of the app that handles requests and data.
- **Model:** The language model used to prepare answers.
- **Refresh health:** The state of updating information from a source.
- **Role:** The actions an account is allowed to take.
- **Scope:** The data an account is allowed to use.
- **Stale:** Older than the allowed age.
- **Temporary password:** A short-lived sign-in password that the user must replace.
- **Thumb:** A helpful or not-helpful rating.
