# G4 Builder Tests

| category | builder test name |
|---|---|
| G4 mixed SQL metric plus FTS text, identical ACL scope | BUILDER-MIX-SAME-ACL |
| ACL row predicate ALLOW EXCEPT DENY and NULL-safe CASE | BUILDER-ACL-NULL |
| Cache principal, role, knowledge version, epoch, watermark key | BUILDER-CACHE-IDENTITY |
| Authorization before retrieval/query and cache access | BUILDER-ACL-PREQUERY |
| Authorization recheck before release; changed epoch refusal and no cache write | BUILDER-ACL-PRERELEASE |
| Read-only local SQL Server T-SQL execution and CI skip policy | BUILDER-LIVE-TSQL-SKIP |
| SQL plan certificate agrees with AST and execution semantics | BUILDER-PLAN-CERT |
| month_key month/year and half-open period boundaries | BUILDER-MONTH-KEY-BOUNDARIES |
| ACL row/column/cache/pre-query/pre-release traces | BUILDER-CACHE-IDENTITY |
| ACL row/column/cache/pre-query/pre-release traces | BUILDER-ACL-PREQUERY |
| ACL row/column/cache/pre-query/pre-release traces | BUILDER-ACL-PRERELEASE |
| Unicode names-as-data and leak scan | BUILDER-UNICODE-LEAK-SCAN |
| T-SQL N literals, AVG cast, integer overflow, dates, reserved words | BUILDER-TSQL-RESERVED-DATES |
| Unknown/latest fail-closed and freshness boundaries | BUILDER-LATEST-FRESHNESS-VECTORS |
| Offline, loopback, no egress and per-process enforcement | BUILDER-OFFLINE-LOOPBACK |
| Customer masking default ON | BUILDER-MASK-DEFAULT-ON |
| G5-owned typed refresh contract consumed by G4 | BUILDER-G5-TYPED-CONTRACT |
| Reuse confirmation and no new dependencies | BUILDER-REUSE-CONFIRMATION |
| S-B end-to-end routes, values, refusals, masking and evidence | BUILDER-G4-PROOF |
| G4 evidence revision, hashes, counts, review dispositions | BUILDER-G4-EVIDENCE |
| No G4 crash harness; no HTTP startup, no kit build without check | BUILDER-NO-CRASH-NO-HTTP |
| OWN-10 literal scan and manual draft; G8 settings UI | BUILDER-MANUAL-GLOSSARY |
| OWN-10 literal scan and manual draft; G8 settings UI | BUILDER-G8-SETTINGS-UI |
| No company data, no internet, synthetic fixtures | BUILDER-SYNTHETIC-OFFLINE |
