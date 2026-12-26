"""
Tiny retail-style dataset for the second-pack EXECUTION test (E15).
NOT a product and NOT POC scope: it only proves the generic core can run an
unfamiliar domain end to end (load pack, map, resolve metric, calculate,
attach evidence, compose answer, evaluate) with no domain-specific core code.

Outputs:
  poc/retail_minimal/RETAIL_MIN_create_and_load.sql   (SQL Server)
  poc/retail_minimal/retail_minimal.sqlite            (reference copy)
  poc/retail_minimal/golden_questions.csv
  poc/retail_minimal/data_map.yaml                    (expected mapping, answer key)
"""
import csv
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
OUT = KIT / "poc" / "retail_minimal"
OUT.mkdir(parents=True, exist_ok=True)
rng = random.Random(7)

stores = [("ST01", "Marina Mall"), ("ST02", "Deira City"), ("ST03", "Al Ain Centre")]
days = [date(2026, 11, 1) + timedelta(d) for d in range(14)]
rows = []
for sid, _ in stores:
    base = {"ST01": 42000, "ST02": 31000, "ST03": 18000}[sid]
    basket = {"ST01": 185.0, "ST02": 142.0, "ST03": 121.0}[sid]
    for d in days:
        txn = round(base / basket * rng.uniform(0.9, 1.1))
        amt = round(txn * basket * rng.uniform(0.95, 1.05), 2)
        rows.append((d.isoformat(), sid, amt, txn))

targets = [("ST01", 1300000.00), ("ST02", 900000.00), ("ST03", 520000.00)]   # full-month targets
sql = ["/* RETAIL_MIN - contract test data for the minimal second pack. Not a product. */",
       "IF DB_ID('RETAIL_MIN') IS NULL CREATE DATABASE RETAIL_MIN;", "GO", "USE RETAIL_MIN;", "GO",
       "IF OBJECT_ID('dbo.store_target_monthly','U') IS NOT NULL DROP TABLE dbo.store_target_monthly;",
       "IF OBJECT_ID('dbo.sales_daily','U') IS NOT NULL DROP TABLE dbo.sales_daily;",
       "IF OBJECT_ID('dbo.store','U') IS NOT NULL DROP TABLE dbo.store;", "GO",
       "CREATE TABLE dbo.store (store_id VARCHAR(10) NOT NULL PRIMARY KEY, store_name NVARCHAR(60) NOT NULL);",
       "CREATE TABLE dbo.sales_daily (sale_date DATE NOT NULL, store_id VARCHAR(10) NOT NULL, sales_amount DECIMAL(12,2) NOT NULL, txn_count INT NOT NULL);",
       "CREATE TABLE dbo.store_target_monthly (target_month CHAR(7) NOT NULL, store_id VARCHAR(10) NOT NULL, sales_target DECIMAL(12,2) NOT NULL);",
       "GO",
       "INSERT INTO dbo.store_target_monthly (target_month, store_id, sales_target) VALUES " + ", ".join(f"('2026-11', '{s}', {t})" for s, t in targets) + ";",
       "INSERT INTO dbo.store (store_id, store_name) VALUES " + ", ".join(f"('{s}', N'{n}')" for s, n in stores) + ";",
       "INSERT INTO dbo.sales_daily (sale_date, store_id, sales_amount, txn_count) VALUES\n" +
       ",\n".join(f"('{d}', '{s}', {a}, {t})" for d, s, a, t in rows) + ";", "GO",
       "IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'poc_reader')\n"
       "    CREATE LOGIN poc_reader WITH PASSWORD = 'PocReader#2026', CHECK_POLICY = OFF;\nGO\nUSE RETAIL_MIN;\nGO\n"
       "IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'poc_reader')\n"
       "    CREATE USER poc_reader FOR LOGIN poc_reader;\nALTER ROLE db_datareader ADD MEMBER poc_reader;\nGO"]
(OUT / "RETAIL_MIN_create_and_load.sql").write_text("\n".join(sql), encoding="utf-8")

db = OUT / "retail_minimal.sqlite"
if db.exists():
    db.unlink()
con = sqlite3.connect(db)
con.execute("CREATE TABLE store (store_id, store_name)")
con.execute("CREATE TABLE sales_daily (sale_date, store_id, sales_amount, txn_count)")
con.executemany("INSERT INTO store VALUES (?,?)", stores)
con.executemany("INSERT INTO sales_daily VALUES (?,?,?,?)", rows)
con.execute("CREATE TABLE store_target_monthly (target_month, store_id, sales_target)")
con.executemany("INSERT INTO store_target_monthly VALUES ('2026-11',?,?)", targets)
con.commit()

Q = [
    ("R1", "number", "What was the average basket value at Marina Mall on 5 Nov 2026?",
     "SELECT ROUND(SUM(sales_amount) / SUM(txn_count), 2) FROM sales_daily WHERE store_id = 'ST01' AND sale_date = '2026-11-05'",
     "AED {v} (ratio of sums; evidence: sales_daily row for ST01 on 2026-11-05)"),
    ("R2", "number", "What was the average basket for all stores from 1 to 7 Nov 2026?",
     "SELECT ROUND(SUM(sales_amount) / SUM(txn_count), 2) FROM sales_daily WHERE sale_date BETWEEN '2026-11-01' AND '2026-11-07'",
     "AED {v} (ratio of sums across stores and days, never an average of store averages)"),
    ("R3", "analysis", "Which store had the highest average basket in the first two weeks of November 2026?",
     "SELECT s.store_name FROM sales_daily d JOIN store s ON s.store_id = d.store_id GROUP BY s.store_name ORDER BY SUM(d.sales_amount) / SUM(d.txn_count) DESC",
     "{v}"),
    ("R5", "grain", "Did Marina Mall meet its November 2026 sales target?",
     "SELECT ROUND(SUM(sales_amount), 2), (SELECT sales_target FROM store_target_monthly WHERE store_id = 'ST01' AND target_month = '2026-11') FROM sales_daily WHERE store_id = 'ST01'",
     "Partial period: sales to date {v}, covering 1-14 Nov only (14 of 30 days); the planner must label it partial and must NOT say the target was missed (rule R18)"),
    ("R4", "unsupported", "What was the refund rate at Deira City last week?", None,
     "Refuses: no refund data or KPI in this pack. Gives no number."),
]
out = []
for qid, kind, q, s, exp in Q:
    row = con.execute(s).fetchone() if s else None
    v = (row[0] if len(row) == 1 else f"AED {row[0]:,.2f} against a full-month target of AED {row[1]:,.2f}") if row else None
    out.append({"id": qid, "type": kind, "question": q, "expected_answer": exp.format(v=v), "reference_sql": s or ""})
with open(OUT / "golden_questions.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)

(OUT / "data_map.yaml").write_text("""# Expected mapping (answer key) for RETAIL_MIN with pack contract_test_minimal; scored by the harness, not an approval file
domain_pack: contract_test_minimal
facts:
  - {table: sales_daily, grain: [Store, day], time_column: sale_date, completeness: complete, coverage: "2026-11-01 to 2026-11-14"}
  - {table: store_target_monthly, grain: [Store, month], time_column: target_month, completeness: complete}
dimensions:
  - {table: store, entity: Store, key: store_id, label: store_name}
mappings:
  sales_daily.sales_amount: sales_amount
  sales_daily.txn_count: transactions
  store_target_monthly.sales_target: sales_target
relationships:
  - {from: sales_daily.store_id, to: store.store_id, cardinality: many_to_one}
  - {from: store_target_monthly.store_id, to: store.store_id, cardinality: many_to_one}
glossary:
  - {term: Marina Mall, refers_to: {dimension: Store, member: ST01}}
  - {term: Deira City, refers_to: {dimension: Store, member: ST02}}
""", encoding="utf-8")
for o in out:
    print(o["id"], "|", o["expected_answer"])
