"""Independent SQLite reference for the synthetic G3 fixture; no engine imports."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import yaml

from autorag.testsupport.g3_fixture import build_g3_sqlite

ROOT = Path(__file__).resolve().parents[1]
G3 = ROOT / "tests" / "fixtures" / "g3"
PACK = G3 / "neutral_pack"
ORDER = ("verified_admin", "installed_pack", "authoritative_document", "data_evidence", "model_draft")


def load_fixture():
    d = yaml.safe_load((PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))
    return d["items"], d["rebuild_items"], d["asks"]


def resolve(subject: str, scope: dict, as_of: str) -> dict:
    items, rebuild, _ = load_fixture()
    subject_items = [x for x in items if x["subject"] == subject]
    invalid = [x for x in subject_items if x["effective_to"] is not None and x["effective_to"] <= x["effective_from"]]
    valid = [x for x in subject_items if x not in invalid]
    # C5 build step 0: retain the admin item and exclude a differing overlapping system rebuild.
    excluded = set()
    for admin in valid:
        if admin.get("owner") != "admin":
            continue
        for candidate in rebuild:
            overlap = (candidate["effective_to"] is None or admin["effective_from"] < candidate["effective_to"]) and (admin["effective_to"] is None or candidate["effective_from"] < admin["effective_to"])
            if candidate["subject"] == subject and candidate["scope"] == admin["scope"] and overlap and candidate["formula"] != admin["formula"]:
                excluded.add(candidate["item_id"])
    covers = lambda x: all(scope.get(k) == v for k, v in x["scope"].items())
    active = lambda x: x["effective_from"] <= as_of and (x["effective_to"] is None or as_of < x["effective_to"])
    if invalid:
        return {"status": "rejected_at_build", "item_ids": sorted(x["item_id"] for x in invalid)}
    possible = [x for x in valid if covers(x) and active(x) and x["item_id"] not in excluded]
    traceable = [x for x in possible if x.get("traceable")]
    if not traceable:
        # C4 checks expiration only among scope-covering items.
        scope_items = [x for x in valid if covers(x)]
        if scope_items:
            return {"status": "expired_or_not_yet_effective", "message_id": "MSG-KNW-02"}
        return {"status": "unknown", "message_id": "MSG-KNW-01"}
    best_rank = min(ORDER.index(x["authority"]) for x in traceable)
    if any(not x.get("traceable") and ORDER.index(x["authority"]) <= best_rank for x in possible):
        return {"status": "refused", "message_id": "MSG-KNW-03"}
    top = [x for x in traceable if ORDER.index(x["authority"]) == best_rank]
    if top[0]["authority"] == "model_draft":
        return {"status": "refused", "message_id": "MSG-KNW-04"}
    # Scope A dominates B only when A is a strict superset; equal-cardinality incomparable scopes conflict.
    maximal = [x for x in top if not any(set(y["scope"].items()) > set(x["scope"].items()) for y in top)]
    if len({tuple(sorted(x["scope"].items())) for x in maximal}) > 1:
        return {"status": "refused", "message_id": "MSG-KNW-05"}
    if len({x["formula"] for x in maximal}) > 1:
        return {"status": "refused", "message_id": "MSG-KNW-05"}
    answer = {"status": "resolved", "winner_item_id": maximal[0]["item_id"], "also_item_ids": [x["item_id"] for x in maximal[1:]]}
    if subject == "adm_001" and excluded:
        answer["admin_conflict_item_ids"] = sorted(excluded)
    return answer


def _one(c: sqlite3.Connection, sql: str, args=()):
    return c.execute(sql, args).fetchone()[0]


def numeric_results(db_path: Path) -> dict:
    c = sqlite3.connect(db_path)
    try:
        # Every SQL below is independently authored reference SQL over the fixture tables.
        return {
            "KNW-DIV-001": _one(c, "SELECT CAST(fulfilled AS REAL)/NULLIF(requested,0) FROM daily_fulfilment WHERE fulfil_id=3"),
            "KNW-DIV-002": _one(c, "SELECT CAST(SUM(fulfilled) AS REAL)/NULLIF(SUM(requested),0) FROM daily_fulfilment WHERE store_id=4"),
            "CORE-METRIC-02-G3-01": _one(c, "SELECT COUNT(DISTINCT buyer_code) FROM orders"),
            "CORE-METRIC-02-G3-03": _one(c, "SELECT SUM(shipping_fee) FROM orders"),
            "CORE-METRIC-02-G3-04-values": [
                _one(c, "SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date >= '2026-02-01' AND sale_date < '2026-03-01'"),
                _one(c, "SELECT SUM(sales_amount-returns_amount) FROM daily_sales WHERE sale_date >= '2026-03-01' AND sale_date < '2026-04-01'"),
            ],
            "CORE-METRIC-02-G3-05": _one(c, "SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date >= '2026-02-01' AND sale_date < '2026-03-01'"),
            "CORE-METRIC-02-G3-06": _one(c, "SELECT SUM(b.balance) FROM account_balances b JOIN (SELECT account_id, MAX(snapshot_date) AS d FROM account_balances WHERE period_key='2026-02' GROUP BY account_id) x ON b.account_id=x.account_id AND b.snapshot_date=x.d"),
            "CORE-METRIC-02-G3-07": _one(c, "SELECT CAST(SUM(fulfilled) AS REAL)/NULLIF(CAST(SUM(requested) AS REAL),0) FROM daily_fulfilment"),
            "CORE-METRIC-02-G3-09": _one(c, "SELECT SUM(core_amount) FROM core_metric_sales WHERE core_region='east' AND core_status='booked' AND core_day=29"),
        }
    finally:
        c.close()


def provenance_result() -> dict:
    item = next(x for x in load_fixture()[0] if x["item_id"] == "iprov_a")
    return {"item_id": item["item_id"], "source_file": item["source"]["file"], "locator": item["source"]["locator"], "must_hash": ["source_file_bytes", "formula_ast"]}


def calculate(db_path: Path) -> dict:
    items, _, asks = load_fixture()
    vector_subject = {
        "KNW-CONF-001":"s1", "KNW-CONF-002":"conf_002", "KNW-CONF-003":"conf_003", "KNW-CONF-004":"conf_004", "KNW-CONF-005":"conf_005",
        "KNW-CONF-006":"conf_006", "KNW-CONF-007":"conf_007", "KNW-CONF-008":"s9", "KNW-CONF-009":"conf_009", "KNW-CONF-010":"conf_010",
        "KNW-CONF-011":"conf_011", "KNW-CONF-012":"conf_012", "KNW-CONF-013":"conf_013", "KNW-CONF-014":"conf_014", "KNW-CONF-015":"conf_015",
        "KNW-ADM-001":"adm_001", "CORE-METRIC-02-G3-08":"cm02_08",
    }
    resolved = {v: resolve(s, asks[s]["scope"], asks[s]["as_of"] if isinstance(asks[s]["as_of"], str) else asks[s]["as_of"][-1]) for v, s in vector_subject.items()}
    resolved["CORE-METRIC-02-G3-04"] = {"resolution": [resolve("cm02_04", {}, "2026-02-28"), resolve("cm02_04", {}, "2026-03-01")], "values": numeric_results(db_path)["CORE-METRIC-02-G3-04-values"]}
    resolved["CORE-METRIC-02-G3-02"] = {"status": "refused", "message_id": "MSG-SEM-04"}
    resolved["KNW-PROV-001"] = provenance_result()
    # The contract asks for T-SQL rendering but SQL Server is explicitly out of scope; this records the exact required shape.
    resolved["KNW-DIV-003"] = {"required_expression": "CAST(agg(num) AS FLOAT) / NULLIF(CAST(agg(den) AS FLOAT), 0)", "dialect": "tsql"}
    numbers = numeric_results(db_path)
    numbers.pop("CORE-METRIC-02-G3-04-values")
    return {**resolved, **numbers}


def build_and_calculate(path: Path):
    return calculate(build_g3_sqlite(path))
