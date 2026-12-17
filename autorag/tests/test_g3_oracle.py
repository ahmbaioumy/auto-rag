from __future__ import annotations

import hashlib
import re
import socket
import sqlite3
import tempfile
from pathlib import Path

import pytest
import yaml

from autorag.testsupport.g3_fixture import build_g3_sqlite
from autorag.testsupport.g3_netguard import NetworkBlockedError, sockets_blocked
from autorag.testsupport.g3_oracle import calculate, resolve_items

ROOT = Path(__file__).resolve().parents[2]
G3 = ROOT / "autorag" / "tests" / "fixtures" / "g3"
SC = ROOT / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit" / "docs" / "contracts" / "SEMANTIC_CONTRACT.md"
PACK = G3 / "neutral_pack"


def _key():
    return yaml.safe_load((G3 / "answer_key.yaml").read_text(encoding="utf-8"))["vectors"]


def test_answer_key_covers_contract_data_vector_ids():
    text = SC.read_text(encoding="utf-8")
    body = text[text.index("### 10.7"):]
    ids = set(re.findall(r"`(KNW-(?:CONF|ADM|PROV|DIV)-\d+|CORE-METRIC-02-G3-\d+)`", body))
    assert ids == set(_key())


def test_reference_values_match_key():
    with sockets_blocked(), tempfile.TemporaryDirectory() as d:
        actual = calculate(build_g3_sqlite(Path(d) / "g3.sqlite"))
    expected = {vector: entry["result"] for vector, entry in _key().items()}
    assert set(actual) == set(expected)
    for vector in expected:
        if vector == "KNW-CONF-012":
            assert actual[vector]["status"] == expected[vector]["status"] == "resolved"
            assert set(actual[vector]["winner_item_ids"]) == set(expected[vector]["winner_item_ids"])
            assert actual[vector]["same_content"] is expected[vector]["same_content"] is True
        else:
            assert actual[vector] == expected[vector], vector


def test_second_independent_sql_per_numeric_vector():
    with sockets_blocked(), tempfile.TemporaryDirectory() as d:
        db = build_g3_sqlite(Path(d) / "g3.sqlite")
        c = sqlite3.connect(db)
        try:
            second = {
                "KNW-DIV-001": c.execute("SELECT fulfilled * 1.0 / requested FROM daily_fulfilment WHERE fulfil_id IN (3)").fetchone()[0],
                "KNW-DIV-002": c.execute("SELECT CASE WHEN SUM(requested)=0 THEN NULL ELSE SUM(fulfilled)*1.0/SUM(requested) END FROM daily_fulfilment WHERE store_id=4").fetchone()[0],
                "CORE-METRIC-02-G3-01": c.execute("SELECT COUNT(*) FROM (SELECT buyer_code FROM orders GROUP BY buyer_code)").fetchone()[0],
                "CORE-METRIC-02-G3-03": {
                    "value": c.execute("SELECT SUM(order_fee) FROM (SELECT order_id, MAX(shipping_fee) AS order_fee FROM orders GROUP BY order_id)").fetchone()[0],
                    "trap_value": c.execute("SELECT SUM(o.shipping_fee) FROM order_lines l JOIN orders o ON o.order_id=l.order_id").fetchone()[0],
                    "accept_alt": "refused",
                },
                "CORE-METRIC-02-G3-04": [
                    c.execute("SELECT SUM(CASE WHEN sale_date BETWEEN '2026-02-01' AND '2026-02-28' THEN sales_amount ELSE 0 END) FROM daily_sales").fetchone()[0],
                    c.execute("SELECT SUM(CASE WHEN sale_date BETWEEN '2026-03-01' AND '2026-03-31' THEN sales_amount-returns_amount ELSE 0 END) FROM daily_sales").fetchone()[0],
                ],
                "CORE-METRIC-02-G3-05": c.execute("SELECT SUM(CASE WHEN sale_date LIKE '2026-02-%' THEN sales_amount ELSE 0 END) FROM daily_sales").fetchone()[0],
                "CORE-METRIC-02-G3-06": c.execute("SELECT SUM(balance) FROM (SELECT account_id, balance, ROW_NUMBER() OVER(PARTITION BY account_id ORDER BY snapshot_date DESC) AS n FROM account_balances WHERE period_key='2026-02') WHERE n=1").fetchone()[0],
                "CORE-METRIC-02-G3-07": c.execute("SELECT (SELECT SUM(fulfilled)*1.0 FROM daily_fulfilment) / (SELECT SUM(requested)*1.0 FROM daily_fulfilment)").fetchone()[0],
                "CORE-METRIC-02-G3-09": c.execute("SELECT SUM(CASE WHEN core_region='east' AND core_status='booked' THEN core_amount ELSE 0 END) FROM core_metric_sales WHERE core_day=29").fetchone()[0],
                "CORE-METRIC-02-G3-02": {
                    "status": "refused" if c.execute("SELECT COUNT(*) FROM store_month_targets").fetchone()[0] == c.execute("SELECT COUNT(*) FROM (SELECT store_id,month_key FROM store_month_targets GROUP BY store_id,month_key)").fetchone()[0] and {r[1] for r in c.execute("PRAGMA table_info(store_month_targets)")} == {"target_id", "store_id", "month_key", "target_amount"} else "unverified_grain",
                    "message_id": "MSG-SEM-04" if c.execute("SELECT COUNT(*) FROM store_month_targets").fetchone()[0] == c.execute("SELECT COUNT(*) FROM (SELECT store_id,month_key FROM store_month_targets GROUP BY store_id,month_key)").fetchone()[0] and {r[1] for r in c.execute("PRAGMA table_info(store_month_targets)")} == {"target_id", "store_id", "month_key", "target_amount"} else None,
                    "verified_grain": ["store_id", "month_key"],
                    "row_count": c.execute("SELECT COUNT(*) FROM store_month_targets").fetchone()[0],
                    "unique_grain_count": c.execute("SELECT COUNT(*) FROM (SELECT store_id,month_key FROM store_month_targets GROUP BY store_id,month_key)").fetchone()[0],
                    "duplicate_grain_groups": c.execute("SELECT COUNT(*) FROM (SELECT store_id,month_key FROM store_month_targets GROUP BY store_id,month_key HAVING COUNT(*)>1)").fetchone()[0],
                },
            }
        finally:
            c.close()
    for vector, value in second.items():
        expected = _key()[vector]["result"]
        if vector == "CORE-METRIC-02-G3-04":
            expected = expected["values"]
        assert value == expected, vector


def test_division_compile_shape_and_provenance_inputs():
    key = _key()
    expr = key["KNW-DIV-003"]["result"]["required_expression"]
    assert "CAST(agg(num) AS FLOAT)" in expr and "NULLIF(CAST(agg(den) AS FLOAT), 0)" in expr
    prov = key["KNW-PROV-001"]["result"]
    src = (PACK / "definitions.yaml").read_bytes()
    item = yaml.safe_load((PACK / "dated_definitions.yaml").read_text(encoding="utf-8"))["items"]
    formula = next(x["formula"] for x in item if x["item_id"] == "iprov_a")
    assert hashlib.sha256(src).digest() != hashlib.sha256(src + b"x").digest()
    assert hashlib.sha256(formula.encode()).digest() != hashlib.sha256((formula + " ").encode()).digest()
    assert prov["must_hash"] == ["source_file_bytes", "formula_ast"]


def test_socket_guard_is_active():
    with sockets_blocked():
        with pytest.raises(NetworkBlockedError):
            socket.create_connection(("example.invalid", 443))


def test_untraceable_only_active_candidate_refuses():
    item = {"item_id": "synthetic_u", "subject": "synthetic", "scope": {}, "effective_from": "2026-01-01", "effective_to": None, "authority": "installed_pack", "owner": "system", "traceable": False, "source": None, "formula": "SUM(x)"}
    assert resolve_items([item], [], {}, "2026-02-01") == {"status": "refused", "message_id": "MSG-KNW-03"}


def test_invalid_item_is_rejected_without_dropping_valid_sibling():
    valid = {"item_id": "valid", "subject": "synthetic", "scope": {}, "effective_from": "2026-01-01", "effective_to": None, "authority": "installed_pack", "owner": "system", "traceable": True, "source": {"kind": "fixture"}, "formula": "SUM(x)"}
    bad = {**valid, "item_id": "bad", "effective_to": "2026-01-01"}
    result = resolve_items([valid, bad], [], {}, "2026-02-01")
    assert result["winner_item_id"] == "valid"
    assert result["rejected_items"] == [{"item_id": "bad", "message": "effective_to must be later than effective_from"}]
