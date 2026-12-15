# WO-G2-DISC — PM Start Stamp

- PM: Opus (G2 manager), 2026-12-15. Top-PM approval under the owner delegation (verbatim): "i will not be available for the next 8hrs u must push and approve till i resume tomrrow i am delegating you instead of me till morning don't stop the work or delay it keep moving". Top PM: "v3 is the last plan-review round. If the challenger finds no BLOCKER, stamp v3 and start building."
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G2-DISC-plan-v3.md`, SHA-256 `bb6d10b02aa79c101ceeb6caa76c916918fa4bbdae8d14848ae1c0fc30f9dac0` (frozen; changes need a new version and a new stamp).
- Owner authority (verbatim): "yes plan G2"; "keep in your mind no real company data or server data those are dump if data requested u must creat a dump sample data and u can use my PC server as u want it doesn't contains anything all are dummy this is my personal PC".
- Tier: F (SQL/data, privacy masking, gate exit).
- Review: plan challenge round 1 FAIL (15 findings, all accepted → v2), round 2 FAIL (items 1, 2, 9 partly + N1 → v3), round 3 PASS (no blocker, no major). Challenger: main-account Claude Sonnet, read-only, under the emergency same-family rule. Every other-family seat was limited, blocked or broken per `quota.mjs` at 2026-12-15T20:07Z: agy Gemini until 12-21, agy Claude until 12-17, GPT weekly at 39%, OpenCode Go until 12-26, OpenCode free crashing with "no such column: project_id", claude-alt until 20:30Z. The plan author (Opus) is a different model. RUN REQUESTS RR1/RR2 were run by a Sonnet worker and passed.
- Must-fix in the build (round 3 minors, binding):
  - M1 (B1): the opaque-id exemption for PK/FK/join candidates is evaluated after the sensitivity pass, and the masker still covers such values whenever `privacy.mask_customer_data` is on.
  - M2 (B4): Tier-F auditors read the `SqliteCatalogReader` guard bypass as a focus item, and a test covers a table name containing a quote (PRAGMA argument quoting).
  - M3 (A10/B5): the key count is 8 new keys everywhere: docs ("N settings (M locked)"), check_kit and test_config.
- Approved to start: S1 (fixture: SQLite builder + answer key; SQL Server `AutoRAG_G2_Discovery` setup/teardown scripts and the setup run as the owner's normal Windows login, never elevated), then S2, S3 and S4 in order, each after its own audit PASS.
- Reserved (PM review first): S5 live proof run, S6 push (top-PM approval line), S7 docs, exit.
- Gate rules:
  - Product stays read-only toward sources.
  - Writes go only to the new dummy DB `AutoRAG_G2_Discovery` and only through the S1 setup script.
  - No company or non-synthetic source (OWNER-SQL-02 lock stays).
  - No password in chat, the repo, logs or briefs.
  - No new dependency.
  - No push before S6.
  - Any step that needs elevation is parked.

## PM rulings (S1 audit r1)
- R1 (M1): plan A8/D9(d) "two paths -> ambiguous" means competing paths over the same FK column set, per SEMANTIC_CONTRACT.md:185 and FIXTURES.md:124. Role-playing FKs on distinct column sets are verified-proof with a role_playing flag. The kit contract wins over the plan wording.
- R2 (M2): candidate_rules in both answer keys: the parent side is a declared PK/unique constraint OR a data-inferred unique column set (contract section 4:169); view columns are NOT candidate sources, view SQL joins are evidence only; label limits combine by taking the minimum. Every pair these rules generate is listed with its one exact label (item_link pairs included), so nothing a correct S3 produces is unlisted.
- R3 (m7): the second SQLite schema is test-only; there is no admin key. S2's reader enumerates schemas from PRAGMA database_list and test code does the ATTACH.
