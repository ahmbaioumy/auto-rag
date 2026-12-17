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


def authority_rank(name: str) -> int:
    """Contract ranks are one-based; smaller rank numbers have higher authority."""
    return ORDER.index(name) + 1


def load_fixture():
    d = yaml.safe_load((PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))
    return d["items"], d["rebuild_items"], d["asks"]


def _side(item: dict) -> dict:
    return {"item_id": item["item_id"], "source": item.get("source"), "effective_from": item["effective_from"], "effective_to": item["effective_to"], "authority": item["authority"]}


def resolve_items(subject_items: list[dict], rebuild_items: list[dict], scope: dict, as_of: str) -> dict:
    subject = subject_items[0]["subject"] if subject_items else (rebuild_items[0]["subject"] if rebuild_items else "")
    all_items = [x for x in subject_items + rebuild_items if x["subject"] == subject]
    invalid = [x for x in all_items if x["effective_to"] is not None and x["effective_to"] <= x["effective_from"]]
    valid = [x for x in all_items if x not in invalid]
    rejected_items = [{"item_id": x["item_id"], "message": "effective_to must be later than effective_from"} for x in invalid]
    # C5 build step 0: owner metadata determines admin protection, independent of subject/vector names.
    excluded = set()
    admins = [x for x in valid if x.get("owner") == "admin"]
    for admin in admins:
        for candidate in valid:
            overlap = (candidate["effective_to"] is None or admin["effective_from"] < candidate["effective_to"]) and (admin["effective_to"] is None or candidate["effective_from"] < admin["effective_to"])
            if candidate.get("owner") == "system" and candidate["item_id"] != admin["item_id"] and candidate["scope"] == admin["scope"] and overlap and candidate.get("formula") != admin.get("formula"):
                excluded.add(candidate["item_id"])
    covers = lambda x: all(scope.get(k) == v for k, v in x["scope"].items())
    active = lambda x: x["effective_from"] <= as_of and (x["effective_to"] is None or as_of < x["effective_to"])
    possible = [x for x in valid if covers(x) and active(x) and x["item_id"] not in excluded]
    traceable = [x for x in possible if x.get("traceable")]
    if not traceable:
        if possible:
            return {"status": "refused", "message_id": "MSG-KNW-03", **({"rejected_items": rejected_items} if rejected_items else {})}
        # C4 checks expiration only among scope-covering items.
        scope_items = [x for x in valid if covers(x) and x["item_id"] not in excluded]
        if scope_items:
            not_yet = [x for x in scope_items if as_of < x["effective_from"]]
            deciding = not_yet[0] if not_yet else scope_items[0]
            validity = "not_yet_effective" if not_yet else "expired"
            deciding_date = deciding["effective_from"] if not_yet else deciding["effective_to"]
            return {"status": "expired_or_not_yet_effective", "message_id": "MSG-KNW-02", "validity": validity, "deciding_date": deciding_date, **({"rejected_items": rejected_items} if rejected_items else {})}
        if rejected_items and not valid:
            return {"status": "rejected_at_build", "rejected_items": rejected_items}
        return {"status": "unknown", "message_id": "MSG-KNW-01", **({"rejected_items": rejected_items} if rejected_items else {})}
    best_rank = min(authority_rank(x["authority"]) for x in traceable)
    if any(not x.get("traceable") and authority_rank(x["authority"]) <= best_rank for x in possible):
        return {"status": "refused", "message_id": "MSG-KNW-03", **({"rejected_items": rejected_items} if rejected_items else {})}
    top = [x for x in traceable if authority_rank(x["authority"]) == best_rank]
    if top[0]["authority"] == "model_draft":
        return {"status": "refused", "message_id": "MSG-KNW-04", **({"rejected_items": rejected_items} if rejected_items else {})}
    # Scope A dominates B only when A is a strict superset; equal-cardinality incomparable scopes conflict.
    maximal = [x for x in top if not any(set(y["scope"].items()) > set(x["scope"].items()) for y in top)]
    if len({tuple(sorted(x["scope"].items())) for x in maximal}) > 1 or len({x["formula"] for x in maximal}) > 1:
        return {"status": "refused", "message_id": "MSG-KNW-05", "sides": [_side(x) for x in maximal], **({"rejected_items": rejected_items} if rejected_items else {})}
    if len(maximal) > 1:
        answer = {"status": "resolved", "winner_item_ids": sorted(x["item_id"] for x in maximal), "same_content": True}
    else:
        answer = {"status": "resolved", "winner_item_id": maximal[0]["item_id"], "also_item_ids": []}
    answer["ignored_item_ids"] = sorted(x["item_id"] for x in possible if not x.get("traceable") and authority_rank(x["authority"]) > best_rank)
    if excluded:
        answer["admin_conflict_item_ids"] = sorted(excluded)
    if rejected_items:
        answer["rejected_items"] = rejected_items
    return answer


def resolve(subject: str, scope: dict, as_of: str) -> dict:
    items, rebuild, _ = load_fixture()
    return resolve_items([x for x in items if x["subject"] == subject], [x for x in rebuild if x["subject"] == subject], scope, as_of)


def _one(c: sqlite3.Connection, sql: str, args=()):
    return c.execute(sql, args).fetchone()[0]


def numeric_results(db_path: Path) -> dict:
    c = sqlite3.connect(db_path)
    try:
        # Every SQL below is independently authored reference SQL over the fixture tables.
        target_columns = {r[1] for r in c.execute("PRAGMA table_info(store_month_targets)")}
        target_rows = _one(c, "SELECT COUNT(*) FROM store_month_targets")
        unique_pairs = _one(c, "SELECT COUNT(*) FROM (SELECT store_id, month_key FROM store_month_targets GROUP BY store_id, month_key)")
        duplicate_pairs = _one(c, "SELECT COUNT(*) FROM (SELECT store_id, month_key FROM store_month_targets GROUP BY store_id, month_key HAVING COUNT(*) > 1)")
        target_grain_ok = target_columns == {"target_id", "store_id", "month_key", "target_amount"} and target_rows == unique_pairs
        fanout_trap = _one(c, "SELECT SUM(shipping_fee) FROM orders o JOIN order_lines l ON l.order_id=o.order_id")
        return {
            "KNW-DIV-001": _one(c, "SELECT CAST(fulfilled AS REAL)/NULLIF(requested,0) FROM daily_fulfilment WHERE fulfil_id=3"),
            "KNW-DIV-002": _one(c, "SELECT CAST(SUM(fulfilled) AS REAL)/NULLIF(SUM(requested),0) FROM daily_fulfilment WHERE store_id=4"),
            "CORE-METRIC-02-G3-01": _one(c, "SELECT COUNT(DISTINCT buyer_code) FROM orders"),
            "CORE-METRIC-02-G3-03": {"value": _one(c, "SELECT SUM(shipping_fee) FROM orders"), "accept_alt": "refused", "trap_value": fanout_trap},
            "CORE-METRIC-02-G3-04-values": [
                _one(c, "SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date >= '2026-02-01' AND sale_date < '2026-03-01'"),
                _one(c, "SELECT SUM(sales_amount-returns_amount) FROM daily_sales WHERE sale_date >= '2026-03-01' AND sale_date < '2026-04-01'"),
            ],
            "CORE-METRIC-02-G3-05": _one(c, "SELECT SUM(sales_amount) FROM daily_sales WHERE sale_date >= '2026-02-01' AND sale_date < '2026-03-01'"),
            "CORE-METRIC-02-G3-06": _one(c, "SELECT SUM(b.balance) FROM account_balances b JOIN (SELECT account_id, MAX(snapshot_date) AS d FROM account_balances WHERE period_key='2026-02' GROUP BY account_id) x ON b.account_id=x.account_id AND b.snapshot_date=x.d"),
            "CORE-METRIC-02-G3-07": _one(c, "SELECT CAST(SUM(fulfilled) AS REAL)/NULLIF(CAST(SUM(requested) AS REAL),0) FROM daily_fulfilment"),
            "CORE-METRIC-02-G3-09": _one(c, "SELECT SUM(core_amount) FROM core_metric_sales WHERE core_region='east' AND core_status='booked' AND core_day=29"),
            "CORE-METRIC-02-G3-02": {"status": "refused" if target_grain_ok else "unverified_grain", "message_id": "MSG-SEM-04" if target_grain_ok else None, "verified_grain": ["store_id", "month_key"], "row_count": target_rows, "unique_grain_count": unique_pairs, "duplicate_grain_groups": duplicate_pairs},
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
    resolved["KNW-PROV-001"] = provenance_result()
    # The contract asks for T-SQL rendering but SQL Server is explicitly out of scope; this records the exact required shape.
    resolved["KNW-DIV-003"] = {"required_expression": "CAST(agg(num) AS FLOAT) / NULLIF(CAST(agg(den) AS FLOAT), 0)", "dialect": "tsql"}
    numbers = numeric_results(db_path)
    numbers.pop("CORE-METRIC-02-G3-04-values")
    return {**resolved, **numbers}


def build_and_calculate(path: Path):
    return calculate(build_g3_sqlite(path))
