# WO-G1-SQL — PM Start Stamp

- PM: Opus (top manager), 2026-12-15.
- Plan: PROJECT_HQ/WORK_ORDERS/WO-G1-SQL-plan.md v3, SHA-256 38b6c21cbc96d4ae71b2ea996f257769e3bdd5fecd71d897eae4804310bf481e (frozen; never edit — changes need a new version and a new stamp).
- Review: plan challenge round 1 FAIL → v2; round 2 FAIL → v3 with binding §6 amendments A1–A8. Challenger: claude-alt Claude Opus 5.5, read-only. All findings were accepted, so no disputed item remains.
- Owner authority (verbatim, 2026-12-15):
  - "you may test on my PC server for check as u will test as well for the data creation sampled"
  - "Yes, plan it"
  - "Use it, gently (Recommended)"
  - "Yes, close G1; network test later (Recommended)"
- Tier: F (data, security, credentials, engine code).
- Approved to start: S1 (engine E1 + D7 + A1–A6 + tests) and S2 (PKI, test-fixture setup script, SQL file).
- Reserved for later approval (PM line-by-line review first):
  - S3: the owner runs the setup script.
  - S4: the worker runs the SQL file against the owner's server, using exact PM-approved commands.
- Gate rules:
  - No push without the plan's S6.
  - No connection to the owner's SQL Server before S3.
  - No password in chat, the repo, logs or briefs.
  - Never touch the owner's 14 other databases.
