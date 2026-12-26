---
name: sqlserver-readonly
description: Use for any SQL Server connection, schema scan, query building or refresh loading.
---

# SQL Server, read-only

**Companion installed skills:** `python-testing-patterns`, `property-based-testing`.  
Other dialects go through SQLAlchemy Core (ADR-002; SQLite opened with `mode=ro`).

## Driver & zero-admin packaging (D-REUSE-01)
1. **Zero-admin driver check:** use `pymssql 2.4.8` (bundled FreeTDS, no admin) as default; use `pyodbc 5.5.0` only when IT pre-installed MS ODBC Driver 17/18. Never require admin installs or policy changes on standard-user POC PCs.

## Read-only enforcement & AST guard
2. **`HAS_PERMS_BY_NAME` check:** connect with a read-only account and refuse to run if write permissions exist.
3. **SQLGlot AST denylist tests:** parse expanded CTEs/views with `sqlglot`; test and reject multi-statement queries, DML, DDL, `EXEC`/`xp_cmdshell`, and `INTO`. Parameterized queries only.
4. **NVARCHAR & Arabic cases:** use `NVARCHAR` and `N''` handling; include Arabic-in-data and Arabic/transliterated identifier test cases.

## Schema scan & live vs watermark contract
5. **Schema scan:** `INFORMATION_SCHEMA.TABLES/COLUMNS`, row counts via `sys.partitions`, date ranges via `MIN/MAX`, fill rate via sampled `COUNT`.
6. **Live-read vs watermark contract (Q26a/Q26b):** app connector owns credentials (never the model); incremental loads use mapped time column + stored high-water mark; "latest" answers use an authorized live read or revalidate source + ACL watermarks (fail closed if unknown). Compare POC queries against `poc/golden/reference_sql.sql`.
