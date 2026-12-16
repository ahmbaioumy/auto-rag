"""WO-G2-DISC S5 proof: live read-only discovery on the dummy SQL Server stores (D9 a-g) plus the SQLite renamed run.

The proof reads the answer key; the engine never does. Pure comparison helpers (evaluate_coverage, evaluate_pairs,
evaluate_samples, leak_scan) are also used by the CI test over SQLite and over the captured golden catalog rows.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import keyring
import pytds
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.discovery import sqlserver_catalog_statements
from autorag.engine.discovery_report import discover_and_report
from autorag.engine.egress_guard import EgressGuard, LoopbackForwarder
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.sql_guard import SqlSafetyError
from autorag.engine.tds_tls import connect_tds_tls
from autorag.proofs.prove_g1_live_sql import (
    _collect_listener_evidence,
    _count_non_allowlisted_sockets,
    _count_secret_leaks,
    _read_audit_events,
    _resolve_path,
)
from autorag.testsupport.g2_fixture_driver import compare_g2_all_snapshots, run_g2_snapshot_all
from autorag.tests.fixtures.g2_discovery import G2_DB_NAME, G2Sqlite, build_g2_sqlite, sqlserver_rows_payload

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_FIXTURES = _REPO_ROOT / "autorag" / "tests" / "fixtures"
_PROOF_OVERRIDE_PATH = _REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"
_EVIDENCE_DIR = Path("PROJECT_HQ/WORK_ORDERS/g2_evidence")
_DEFAULT_OUT_PATH = _EVIDENCE_DIR / "proof_g2_discovery.json"
GOLDEN_PATH = _FIXTURES / "g2_sqlserver_catalog_golden.json"
_G1_DB_NAME = "AutoRAG_G1_Test"
_EVIDENCE_SCOPE = "live_sqlexpress_loopback_g2_discovery"
_VERIFIED, _INFERRED, _CORROBORATION, _AMBIGUOUS, _REJECTED = (
    "verified-proof",
    "inferred",
    "corroboration_needed",
    "ambiguous",
    "rejected",
)
_EXTERNAL_COMPARISON = (
    "The proof reads the answer key; the engine never does. Grep tests (cited at the commit that added them): "
    "autorag/tests/test_g2_discovery.py:994 test_engine_never_reads_the_answer_key; "
    "autorag/tests/test_g2_fixture_static.py:792 test_engine_never_reads_answer_key; "
    "autorag/tests/test_g2_report.py:699 test_modules_never_read_the_answer_key_or_fixtures; "
    "autorag/tests/test_g2_join_evidence.py:997 test_module_never_reads_the_answer_key_or_fixtures."
)
_ARABIC_INDIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_TO_ASCII = {**{ord(a): d for d, a in enumerate("٠١٢٣٤٥٦٧٨٩")},
             **{ord(a): d for d, a in enumerate("۰۱۲۳۴۵۶۷۸۹")}}
_TOPIC_MARKERS = (
    ("foreign_keys", "sys.foreign_keys"),
    ("indexes", "sys.index_columns"),
    ("definitions", "sys.sql_modules"),
    ("comments", "sys.extended_properties"),
    ("row_counts", "sys.partitions"),
    ("columns", "sys.types"),
    ("objects", "sys.schemas"),
)


def load_key(variant: str = "base") -> dict[str, Any]:
    name = "g2_answer_key.json" if variant == "base" else "g2_answer_key_renamed.json"
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------------------------------
# Pure comparison helpers (document = the generated report JSON)
# --------------------------------------------------------------------------------------------------
def _l(x: Any) -> str:
    return str(x).lower()


def _lt(xs: Any) -> tuple[str, ...]:
    return tuple(_l(x) for x in xs)


def _table(doc: dict[str, Any], schema: str, name: str) -> dict[str, Any] | None:
    for t in doc["structure"]["tables"]:
        if _l(t["schema_name"]) == _l(schema) and _l(t["name"]) == _l(name):
            return t
    return None


def _all_spots(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [*doc["structure"]["blind_spots"], *doc["relationships"]["blind_spots"]]


def _has_spot(spots: list[dict[str, Any]], reason: str, table: str | None = None, column: str | None = None) -> bool:
    return any(
        s["reason_id"] == reason
        and (table is None or _l(s.get("table") or "") == _l(table))
        and (column is None or _l(s.get("column") or "") == _l(column))
        for s in spots
    )


def evaluate_coverage(doc: dict[str, Any], key: dict[str, Any], kind: str, mask: Any = None) -> dict[str, Any]:
    """D9(a): every key object is discovered or covered by a blind spot of the right type; hidden tables are absent."""
    sm = key["schemas"][kind]
    st = doc["structure"]
    spots = _all_spots(doc)
    hidden = {_l(t) for t in (*key["excluded_tables"], key["users_table"])}
    missing: dict[str, list[str]] = {}
    covered: dict[str, int] = {}
    found: dict[str, int] = {}

    def miss(topic: str, ident: str) -> None:
        missing.setdefault(topic, []).append(ident)

    def hit(topic: str) -> None:
        found[topic] = found.get(topic, 0) + 1

    def cover(topic: str) -> None:
        covered[topic] = covered.get(topic, 0) + 1

    sens = {(_l(s["table"]), _l(s["column"])) for s in key["sensitive_set"]}
    def shown(text: str) -> set[str]:
        """Accepted comment forms: the masked form only when masking changes the text, else the raw text."""
        masked = mask(text).strip() if mask else text.strip()
        return {masked}

    hidden_present = [t["name"] for t in st["tables"] if _l(t["name"]) in hidden]
    commented = {(_l(c["table"]), _l(c["column"] or "")) for c in key["comments_sqlserver"]} if kind == "sqlserver" else set()
    for kt in key["tables"]:
        if _l(kt["name"]) in hidden:
            continue
        t = _table(doc, sm[kt["schema"]], kt["name"])
        if t is None:
            miss("tables", f"{kt['schema']}.{kt['name']}")
            continue
        hit("tables")
        cols = {_l(c["name"]): c for c in t["columns"]}
        for kc in kt["columns"]:
            c = cols.get(_l(kc["name"]))
            if c is None:
                miss("columns", f"{kt['name']}.{kc['name']}")
                continue
            hit("columns")
            if kind == "sqlserver" and kc.get("denied_for_ro_sqlserver"):
                if c["unreadable"] and _has_spot(spots, "column_not_readable", kt["name"], kc["name"]):
                    cover("denied_columns")
                else:
                    miss("denied_columns", f"{kt['name']}.{kc['name']}")
            if (_l(kt["name"]), _l(kc["name"])) in sens:
                if c["sensitive"]:
                    hit("sensitive_columns")
                else:
                    miss("sensitive_columns", f"{kt['name']}.{kc['name']}")
            if kind == "sqlserver" and (_l(kt["name"]), _l(kc["name"])) in commented:
                want = next(
                    x["text"] for x in key["comments_sqlserver"]
                    if _l(x["table"]) == _l(kt["name"]) and _l(x["column"] or "") == _l(kc["name"])
                )
                if (c.get("comment") or "").strip() in shown(want):
                    hit("comments")
                else:
                    miss("comments", f"{kt['name']}.{kc['name']}")
        want_pk = _lt(kt["primary_key"] or ())
        if want_pk:
            if _lt(t["primary_key"]) == want_pk:
                hit("primary_keys")
            else:
                miss("primary_keys", kt["name"])
        elif _has_spot(spots, "table_without_primary_key", kt["name"]):
            cover("primary_keys")
        else:
            miss("primary_keys", kt["name"])
        if kt["row_count"] == t["row_count"]:
            hit("row_counts")
        else:
            miss("row_counts", kt["name"])
        if kind == "sqlserver":
            tkey = (_l(kt["name"]), "")
            if tkey in commented:
                want = next(x["text"] for x in key["comments_sqlserver"] if _l(x["table"]) == _l(kt["name"]) and x["column"] is None)
                if (t.get("comment") or "").strip() in shown(want):
                    hit("comments")
                else:
                    miss("comments", kt["name"])
            elif _has_spot(spots, "missing_comment", kt["name"]):
                cover("comments")
            else:
                miss("comments", f"{kt['name']} (no comment, no blind spot)")
    fks = {(_l(f["schema_name"]), _l(f["table"]), _lt(f["columns"]), _l(f["ref_schema"]), _l(f["ref_table"]), _lt(f["ref_columns"])): f for f in st["foreign_keys"]}
    for kf in key["foreign_keys"]:
        sig = (_l(sm[kf["schema"]]), _l(kf["table"]), _lt(kf["columns"]), _l(sm[kf["ref_schema"]]), _l(kf["ref_table"]), _lt(kf["ref_columns"]))
        got = fks.get(sig)
        if got is None:
            miss("foreign_keys", f"{kf['table']}->{kf['ref_table']}")
            continue
        state = kf.get("sqlserver_state", "trusted") if kind == "sqlserver" else "trusted"
        flags_ok = (got["disabled"], got["not_trusted"]) == {"trusted": (False, False), "not_trusted": (False, True), "disabled": (True, True)}.get(state, (got["disabled"], got["not_trusted"]))
        if state == "disabled":
            flags_ok = bool(got["disabled"])
        if state == "not_trusted":
            flags_ok = bool(got["not_trusted"]) and not got["disabled"]
        hit("foreign_keys") if flags_ok else miss("foreign_key_state", f"{kf['table']}->{kf['ref_table']}")
    views = {(_l(v["schema_name"]), _l(v["name"])): v for v in st["views"]}
    for kv in key["views"]:
        v = views.get((_l(sm[kv["schema"]]), _l(kv["name"])))
        if v is None:
            miss("views", kv["name"])
            continue
        hit("views")
        readable = kv["definition_readable_sqlserver"] if kind == "sqlserver" else True
        if readable and v["definition"]:
            hit("view_definitions")
        elif not readable and not v["definition"] and _has_spot(spots, "view_definition_unreadable", kv["name"]):
            cover("view_definitions")
        else:
            miss("view_definitions", kv["name"])
    if kind == "sqlserver":
        procs = {(_l(p["schema_name"]), _l(p["name"])): p for p in st["procedures"]}
        for kp in key["procedures_sqlserver"]:
            p = procs.get((_l(sm[kp["schema"]]), _l(kp["name"])))
            if p is None:
                miss("procedures", kp["name"])
            elif kp["definition_readable_sqlserver"] and p["definition"]:
                hit("procedures")
            else:
                miss("procedures", kp["name"])
    reasons = {s["reason_id"] for s in spots}
    standing = "standing_visibility_limit" in reasons
    expected = key["expected_blind_spots"][kind]
    absent_types = [r for r in expected if r not in reasons]
    labels_missing = [
        lb for lb in key["expected_blind_spots"]["relationship_label_items"]
        if not any(s["reason_id"] == "relationship_label_items" and s.get("label") == lb for s in doc["relationships"]["blind_spots"])
    ]
    silent = sum(len(v) for v in missing.values())
    return {
        "found": found,
        "covered_by_blind_spot": covered,
        "missing": missing,
        "silent_miss_count": silent,
        "hidden_tables_present": hidden_present,
        "standing_visibility_item_present": standing,
        "expected_blind_spot_types_absent": absent_types,
        "relationship_label_items_absent": labels_missing,
        "passed": silent == 0 and not hidden_present and standing and not absent_types and not labels_missing,
    }


def _edge_sig(e: dict[str, Any]) -> tuple[Any, ...]:
    return (_l(e["from_schema"]), _l(e["from_table"]), _lt(e["from_cols"]), _l(e["to_schema"]), _l(e["to_table"]), _lt(e["to_cols"]))


def _pair_sig(p: dict[str, Any], sm: dict[str, str]) -> tuple[Any, ...]:
    f, t = p["from"], p["to"]
    return (_l(sm[f["schema"]]), _l(f["table"]), _lt(f["columns"]), _l(sm[t["schema"]]), _l(t["table"]), _lt(t["columns"]))


def pair_labels(doc: dict[str, Any], key: dict[str, Any], kind: str) -> dict[str, str | None]:
    sm = key["schemas"][kind]
    edges = {_edge_sig(e): e for e in doc["relationships"]["edges"]}
    return {p["id"]: (edges[s]["trust_level"] if (s := _pair_sig(p, sm)) in edges else None) for p in key["pairs"]}


def evaluate_pairs(doc: dict[str, Any], key: dict[str, Any], kind: str) -> dict[str, Any]:
    """D9(d): designed pairs carry exactly the key's label; every other candidate is never verified-proof; nothing accepted early."""
    sm = key["schemas"][kind]
    edges = doc["relationships"]["edges"]
    by_sig = {_edge_sig(e): e for e in edges}
    designed: dict[str, dict[str, Any]] = {}
    designed_sigs: set[tuple[Any, ...]] = set()
    for p in key["pairs"]:
        want = p.get("expected_label_sqlserver") if kind == "sqlserver" and p.get("expected_label_sqlserver") else p["expected_label"]
        sig = _pair_sig(p, sm)
        designed_sigs.add(sig)
        got = by_sig.get(sig)
        designed[p["id"]] = {"expected": want, "actual": got["trust_level"] if got else None, "ok": bool(got and got["trust_level"] == want)}
    rules = key["other_candidates"]
    other = [e for e in edges if _edge_sig(e) not in designed_sigs]
    other_bad = [e for e in other if e["trust_level"] in rules["must_not_be"] or e["trust_level"] not in rules["allowed_labels"] or e["accepted"]]
    accepted_not_verified = [e for e in edges if e["accepted"] and e["trust_level"] != _VERIFIED]
    label_counts: dict[str, int] = {}
    for e in edges:
        label_counts[e["trust_level"]] = label_counts.get(e["trust_level"], 0) + 1
    return {
        "designed_pairs": designed,
        "designed_wrong": sorted(i for i, d in designed.items() if not d["ok"]),
        "other_candidates": len(other),
        "other_candidates_bad": len(other_bad),
        "other_verified_proof": sum(1 for e in other if e["trust_level"] == _VERIFIED),
        "accepted_total": sum(1 for e in edges if e["accepted"]),
        "accepted_not_verified": len(accepted_not_verified),
        "accepted_other_candidates": sum(1 for e in other if e["accepted"]),
        "edge_label_counts": label_counts,
        "passed": all(d["ok"] for d in designed.values()) and not other_bad and not accepted_not_verified,
    }


def evaluate_samples(doc: dict[str, Any], cfg: EngineConfig, svc: ConfigService, key: dict[str, Any] | None = None) -> dict[str, Any]:
    """D9(e): at most `sample_rows_shown` rows, no hidden column in a sample row, and every shown value already masked.

    With the answer key, every column on the key's sensitive list also counts as hidden (not only the engine's own flags).
    """
    limit = int(cfg.get("auto_build.sample_rows_shown"))
    mask_on = bool(cfg.get("privacy.mask_customer_data"))
    policy = build_policy(cfg, svc)
    over, hidden_in_sample, unmasked, rows_total = [], 0, 0, 0
    key_sens = {(_l(s["table"]), _l(s["column"])) for s in key["sensitive_set"]} if key else set()
    for t in doc["structure"]["tables"]:
        hidden = {_l(c["name"]) for c in t["columns"] if c["sensitive"] or c["unreadable"]}
        hidden |= {col for (tbl, col) in key_sens if tbl == _l(t["name"])}
        if len(t["samples"]) > limit:
            over.append(t["name"])
        for row in t["samples"]:
            rows_total += 1
            hidden_in_sample += sum(1 for k in row if _l(k) in hidden)
            if mask_on:
                unmasked += sum(1 for v in row.values() if isinstance(v, str) and policy.mask_text(v) != v)
    return {
        "sample_rows_shown_limit": limit,
        "masking_on": mask_on,
        "tables_over_limit": over,
        "sample_rows_total": rows_total,
        "hidden_columns_in_samples": hidden_in_sample,
        "values_needing_more_masking": unmasked,
        "passed": not over and hidden_in_sample == 0 and unmasked == 0 and rows_total > 0,
    }


def sensitive_values(key: dict[str, Any], payload: list[dict[str, Any]], min_len: int) -> tuple[set[str], int]:
    """Every fixture value of a sensitive column and of the users / excluded tables, incl. Arabic-Indic digit forms."""
    sens: dict[str, set[str]] = {}
    for s in key["sensitive_set"]:
        sens.setdefault(_l(s["table"]), set()).add(_l(s["column"]))
    hidden = {_l(t) for t in (*key["excluded_tables"], key["users_table"])}
    secret: set[str] = set()
    readable: set[str] = set()
    for t in payload:
        name = _l(t["table"])
        for row in t["rows"]:
            for col, v in zip(t["columns"], row):
                if v is None:
                    continue
                s = str(v)
                (secret if name in hidden or _l(col) in sens.get(name, ()) else readable).add(s)
    forms: set[str] = set()
    for s in secret:
        forms.update({s, s.translate(_ARABIC_INDIC), s.translate(_PERSIAN), s.translate(_TO_ASCII)})
    forms -= readable
    kept = {s for s in forms if len(s.strip()) >= min_len}
    return kept, len(forms) - len(kept)


def comment_sensitive_parts(key: dict[str, Any], mask: Any, min_len: int = 1) -> set[str]:
    """Words of the key's table/column comments that masking changes (e.g. an e-mail address): they must never be shown."""
    parts: set[str] = set()
    for c in key["comments_sqlserver"]:
        text = str(c["text"])
        if mask(text).strip() == text.strip():
            continue
        for word in text.split():
            w = word.strip(".,;:()[]\"'")
            if len(w) >= min_len and mask(w) != w:
                parts.add(w)
    return parts


def evaluate_no_mutation(before: dict[str, Any], after: dict[str, Any], writes: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    """D9(f): every store on the instance (except tempdb) has the same row counts and checksums before and after, the store list
    is the same, the required stores were readable, and both write attempts were refused."""
    cmp = compare_g2_all_snapshots(before, after)
    readable = {s["name"]: s["readable"] for s in before["stores"]}
    required_ok = all(readable.get(n) is True for n in required)
    return {
        "all_databases_comparison": cmp,
        "required_stores_readable": required_ok,
        "write_attempts": writes,
        "passed": cmp["unchanged"] and required_ok and bool(writes["connector_write_refused"]) and bool(writes["server_write_refused"]),
    }


def _token_hit(value: str, body: str) -> bool:
    return value in body and re.search(r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])", body) is not None


def leak_scan(bodies: dict[str, str], values: set[str], key: dict[str, Any]) -> dict[str, Any]:
    """D9(c): count sensitive values and hidden names found in each output text (counts only, never the values)."""
    names = key["names_must_be_absent_from_outputs"]
    per_body: dict[str, dict[str, int]] = {}
    total = 0
    for where, body in bodies.items():
        v = sum(1 for x in values if _token_hit(x, body))
        n = sum(
            1 for name in (*names["tables"], *names["columns"])
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", body)
        )
        per_body[where] = {"sensitive_values": v, "hidden_names": n}
        total += v + n
    return {"per_output": per_body, "total": total}


# --------------------------------------------------------------------------------------------------
# Golden catalog rows (A9 b / B4 b)
# --------------------------------------------------------------------------------------------------
def topic_of(sql: str) -> str | None:
    low = sql.lower()
    return next((t for t, marker in _TOPIC_MARKERS if marker in low), None)


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    return v


class _CatalogRecorder:
    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self._seen: dict[str, set[str]] = {}

    def add(self, sql: str, rows: list[dict[str, Any]]) -> None:
        topic = topic_of(sql)
        if topic is None:
            return
        for r in rows:
            clean = {k: _plain(v) for k, v in r.items()}
            sig = json.dumps(clean, sort_keys=True, ensure_ascii=False, default=str)
            if sig not in self._seen.setdefault(topic, set()):
                self._seen[topic].add(sig)
                self.rows.setdefault(topic, []).append(clean)


def filter_golden(rows: dict[str, list[dict[str, Any]]], key: dict[str, Any], mask: Any = None) -> dict[str, Any]:
    """Drop rows of the users / excluded tables and of sensitive columns; mask comment text; keep object metadata only."""
    hidden = {_l(t) for t in (*key["excluded_tables"], key["users_table"])}
    hidden_oids = {int(r["oid"]) for r in rows.get("objects", []) if _l(r["nm"]) in hidden}
    sens = {(_l(s["table"]), _l(s["column"])) for s in key["sensitive_set"]}
    by_oid = {int(r["oid"]): _l(r["nm"]) for r in rows.get("objects", [])}
    out: dict[str, list[dict[str, Any]]] = {}
    for topic, rs in rows.items():
        kept = []
        for r in rs:
            oid = int(r["oid"])
            if oid in hidden_oids or (topic == "foreign_keys" and int(r["roid"]) in hidden_oids):
                continue
            if topic == "columns" and (by_oid.get(oid, ""), _l(r["nm"])) in sens:
                continue
            if topic == "indexes" and (by_oid.get(oid, ""), _l(r["cn"])) in sens:
                continue
            if topic == "comments" and mask is not None and r.get("txt") is not None:
                r = {**r, "txt": mask(str(r["txt"]))}
            kept.append(r)
        out[topic] = kept
    return {
        "note": "WO-G2-DISC S5 golden SQL Server catalog rows: object metadata only, users/excluded tables and sensitive columns removed.",
        "rows": out,
    }


# --------------------------------------------------------------------------------------------------
# Live run
# --------------------------------------------------------------------------------------------------
def _settings(svc: ConfigService) -> dict[str, Any]:
    keys = ("host", "port", "expected_hostname", "database", "tls_cafile", "keyring_service", "username", "fixture_state_path")
    return {k: svc.engine_setting("live_sql_proof", k) for k in keys}


def _scan_cfg(base: EngineConfig, key: dict[str, Any] | None) -> EngineConfig:
    if key is None:
        return base
    c = key["config_for_tests"]
    auto = base.auto_build.model_copy(
        update={
            "excluded_tables": list(c["auto_build.excluded_tables"]),
            "max_candidate_pairs": int(c["auto_build.max_candidate_pairs"]),
            "max_discovery_queries": int(c["auto_build.max_discovery_queries"]),
        }
    )
    auth = base.auth.model_copy(update={"users_table": c["auth.users_table"]})
    return base.model_copy(update={"auto_build": auto, "auth": auth})


def _sqlite_connector(g2: G2Sqlite, allowed: list[str], cfg: EngineConfig, svc: ConfigService, store: AuditStore) -> ReadOnlySqlConnector:
    main_uri = f"{g2.main_path.resolve().as_uri()}?mode=ro"
    ext_uri = f"{g2.ext_path.resolve().as_uri()}?mode=ro"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(main_uri, uri=True)
        conn.execute("ATTACH DATABASE ? AS " + '"' + g2.ext_alias + '"', (ext_uri,))
        return conn

    engine = create_engine("sqlite://", creator=_connect, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _ro(dbapi_conn: Any, record: Any) -> None:
        record.info["sqlite_uri_mode_ro"] = True
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        cur.close()

    return ReadOnlySqlConnector(
        engine=engine,
        dialect="sqlite",
        allowed_tables=allowed,
        config=cfg,
        egress_guard=EgressGuard.from_config(cfg, config_service=svc),
        config_service=svc,
        audit_store=store,
    )


def _load_doc(files: Any) -> dict[str, Any]:
    return json.loads(Path(files.json_path).read_text(encoding="utf-8"))


def _run_sqlite(variant: str, tmp: Path, cfg_base: EngineConfig, svc: ConfigService, store: AuditStore) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    key = load_key(variant)
    cfg = _scan_cfg(cfg_base, key)
    g2 = build_g2_sqlite(tmp / f"g2_{variant}.db", variant)
    t0 = time.perf_counter()
    files = discover_and_report(
        _sqlite_connector(g2, [], cfg, svc, store),
        data_connector_factory=lambda allowed: _sqlite_connector(g2, list(allowed), cfg, svc, store),
        output_dir=tmp / f"out_sqlite_{variant}",
        config_service=svc,
        config=cfg,
        audit_store=store,
    )
    return _load_doc(files), files, {"wall_seconds": round(time.perf_counter() - t0, 3), "queries": files.counts["queries"]}


def run_proof(out_path: Path = _DEFAULT_OUT_PATH, *, config_service: ConfigService | None = None) -> dict[str, Any]:
    logging.getLogger("pytds").setLevel(logging.WARNING)
    svc = config_service or ConfigService(proof_override_path=_PROOF_OVERRIDE_PATH)
    base_cfg = svc.load()
    st = _settings(svc)
    state_path = _resolve_path(str(st["fixture_state_path"]))
    try:
        password = keyring.get_password(str(st["keyring_service"]), str(st["username"]))
    except Exception:
        password = None
    out_path = _resolve_path(out_path)
    if not state_path.is_file() or not password:
        res = {"status": "LIVE_SQL_NOT_CONFIGURED", "evidence_scope": _EVIDENCE_SCOPE, "timestamp_utc": datetime.now(timezone.utc).isoformat()}
        _write_json(out_path, res)
        return res

    host, port = str(st["host"]), int(st["port"])
    hostname, ca_path, username = str(st["expected_hostname"]), _resolve_path(str(st["tls_cafile"])), str(st["username"])
    key = load_key("base")
    evidence_dir = out_path.parent
    evidence_dir.mkdir(parents=True, exist_ok=True)

    buf_out, buf_err, log_buf = io.StringIO(), io.StringIO(), io.StringIO()
    handler = logging.StreamHandler(log_buf)
    root = logging.getLogger()
    root.addHandler(handler)
    old_root_level = root.level
    root.setLevel(logging.DEBUG)  # capture debug logs too, so the "logs" leak scan sees everything the engine logs
    try:
        before = run_g2_snapshot_all()
        _write_json(evidence_dir / "all_databases_before_snapshot.json", before)
        with tempfile.TemporaryDirectory() as tmp_s:
            tmp = Path(tmp_s)
            audit_db = tmp / "g2_proof_audit.sqlite"
            store = AuditStore(audit_db)
            guard = EgressGuard.from_config(base_cfg, config_service=svc, audit_db_path=audit_db, last_block_path=tmp / "last_block.json")
            guard.allow_loopback_port(port)
            counters = {"queries": 0}
            recorder = _CatalogRecorder()
            catalog_tables = [str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables")]

            def connector(database: str, allowed: list[str], *, record: bool = False) -> ReadOnlySqlConnector:
                conn = ReadOnlySqlConnector.for_sql_server(
                    host=host, port=port, database=database, username=username, password=password, tls_cafile=ca_path,
                    expected_hostname=hostname, allowed_tables=list(allowed), config_service=svc, audit_store=store, egress_guard=guard,
                )
                orig = conn.execute_query

                def counted(sql: str, params: Any = None) -> list[dict[str, Any]]:
                    counters["queries"] += 1
                    rows = orig(sql, params)
                    if record:
                        recorder.add(sql, rows)
                    return rows

                conn.execute_query = counted  # type: ignore[method-assign]
                return conn

            def live_scan(database: str, key_for_cfg: dict[str, Any] | None, record: bool, name: str) -> tuple[dict[str, Any], Any, dict[str, Any], EngineConfig]:
                cfg = _scan_cfg(base_cfg, key_for_cfg)
                counters["queries"] = 0
                t0 = time.perf_counter()
                files = discover_and_report(
                    connector(database, catalog_tables, record=record),
                    data_connector_factory=lambda allowed: connector(database, list(allowed)),
                    output_dir=tmp / f"out_{name}",
                    config_service=svc,
                    config=cfg,
                    audit_store=store,
                )
                budget = {"wall_seconds": round(time.perf_counter() - t0, 3), "queries": counters["queries"], "engine_counted_queries": files.counts["queries"]}
                return _load_doc(files), files, budget, cfg

            with redirect_stdout(buf_out), redirect_stderr(buf_err), guard.socket_guard.intercept_sockets():
                base_doc, base_files, base_budget, g2_cfg = live_scan(G2_DB_NAME, key, True, "g2_live")
                g1_doc, g1_files, g1_budget, g1_cfg = live_scan(_G1_DB_NAME, None, False, "g1_db")
                sqlite_base_doc, _bf, sqlite_base_budget = _run_sqlite("base", tmp, base_cfg, svc, store)
                sqlite_ren_doc, _rf, sqlite_ren_budget = _run_sqlite("renamed", tmp, base_cfg, svc, store)

                writes = _write_attempts(connector, host, port, hostname, ca_path, username, password, svc, guard, key)
            after = run_g2_snapshot_all()
            _write_json(evidence_dir / "all_databases_after_snapshot.json", after)

            # ---- D9 checks ------------------------------------------------------------------------
            key_ren = load_key("renamed")
            mask = build_policy(g2_cfg, svc).mask_text
            cov = evaluate_coverage(base_doc, key, "sqlserver", mask)
            cov_sqlite = evaluate_coverage(sqlite_base_doc, key, "sqlite")
            d9a = {**cov, "sqlite_variant": cov_sqlite, "external_comparison": _EXTERNAL_COMPARISON, "passed": cov["passed"] and cov_sqlite["passed"]}
            labels_base = pair_labels(sqlite_base_doc, key, "sqlite")
            labels_ren = pair_labels(sqlite_ren_doc, key_ren, "sqlite")
            ren_eval = evaluate_pairs(sqlite_ren_doc, key_ren, "sqlite")
            cov_ren = evaluate_coverage(sqlite_ren_doc, key_ren, "sqlite")
            d9b = {
                "renamed_labels_equal_base_labels": labels_base == labels_ren,
                "labels_differ_for": sorted(i for i in labels_base if labels_base[i] != labels_ren.get(i)),
                "renamed_pairs": {i: ren_eval["designed_pairs"][i]["ok"] for i in ren_eval["designed_pairs"]},
                "renamed_pairs_wrong": ren_eval["designed_wrong"],
                "renamed_coverage_passed": cov_ren["passed"],
                "renamed_silent_miss_count": cov_ren["silent_miss_count"],
                "passed": labels_base == labels_ren and ren_eval["passed"] and cov_ren["passed"],
            }
            d9d = evaluate_pairs(base_doc, key, "sqlserver")
            d9e = evaluate_samples(base_doc, g2_cfg, svc, key)
            min_len = int(svc.engine_setting("discovery_catalog", "mask_known_value_min_length"))
            values, skipped_short = sensitive_values(key, sqlserver_rows_payload(), min_len)
            comment_parts = comment_sensitive_parts(key, mask)
            values = values | comment_parts
            audit_dump = json.dumps(_audit_rows(audit_db), ensure_ascii=False)
            bodies = {
                "report_html": Path(base_files.html_path).read_text(encoding="utf-8"),
                "report_json": Path(base_files.json_path).read_text(encoding="utf-8"),
                "g1_report_html": Path(g1_files.html_path).read_text(encoding="utf-8"),
                "g1_report_json": Path(g1_files.json_path).read_text(encoding="utf-8"),
                "audit_db": audit_dump,
                "logs": log_buf.getvalue(),
                "stdout": buf_out.getvalue(),
                "stderr": buf_err.getvalue(),
            }
            leak = leak_scan(bodies, values, key)
            golden = filter_golden(recorder.rows, key, mask)
            golden_text = json.dumps(golden, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
            golden_leak = leak_scan({"golden_catalog_rows": golden_text}, values, key)
            secret_leaks = _count_secret_leaks(
                password, captured_output=buf_out.getvalue() + buf_err.getvalue(), captured_logs=log_buf.getvalue(), audit_db_path=audit_db,
                payload={"report_json": bodies["report_json"], "html": bodies["report_html"]},
            )
            d9c = {
                "fixture_sensitive_values_scanned": len(values),
                "comment_sensitive_parts_scanned": len(comment_parts),
                "values_skipped_below_min_length": skipped_short,
                "sensitive_value_and_hidden_name_hits": leak,
                "golden_rows_hits": golden_leak["total"],
                "secret_leak_count": secret_leaks,
                "leak_count": leak["total"] + golden_leak["total"] + secret_leaks,
                "passed": leak["total"] == 0 and golden_leak["total"] == 0 and secret_leaks == 0,
            }
            d9f = evaluate_no_mutation(before, after, writes, required=(G2_DB_NAME, _G1_DB_NAME))
            listener = _collect_listener_evidence(host, port)
            non_allow = _count_non_allowlisted_sockets(audit_db)
            d9g = {"non_allowlisted_sockets": non_allow, "listener": listener, "audit_events": len(_read_audit_events(audit_db)),
                   "audit_chain_valid": store.verify_chain(), "passed": non_allow == 0 and bool(listener.get("loopback_only"))}
            g1_cov = {
                "declared_foreign_keys": len(g1_doc["structure"]["foreign_keys"]),
                "edge_label_counts": _label_counts(g1_doc),
                "edges_accepted": sum(1 for e in g1_doc["relationships"]["edges"] if e["accepted"]),
                "tables": len(g1_doc["structure"]["tables"]),
            }
            g1_cov["passed"] = (
                g1_cov["declared_foreign_keys"] == 0
                and g1_cov["edges_accepted"] == 0
                and set(g1_cov["edge_label_counts"]) <= {_CORROBORATION, _REJECTED}
                and _CORROBORATION in g1_cov["edge_label_counts"]
            )
            payload: dict[str, Any] = {
                "status": "FAIL",
                "evidence_scope": _EVIDENCE_SCOPE,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "database": G2_DB_NAME,
                "d9a_coverage": d9a,
                "d9b_renamed_unseen": d9b,
                "d9c_sensitive_values": d9c,
                "d9d_pair_labels": d9d,
                "d9e_samples": d9e,
                "d9f_no_mutation": d9f,
                "d9g_offline": d9g,
                "g1_database_scan": g1_cov,
                "budget": {"g2_live": base_budget, "g1_live": g1_budget, "sqlite_base": sqlite_base_budget, "sqlite_renamed": sqlite_ren_budget},
                "report_counts": {"g2_live": base_files.counts, "g1_live": g1_files.counts},
                "golden_catalog_rows": {t: len(r) for t, r in golden["rows"].items()},
            }
            sections = ("d9a_coverage", "d9b_renamed_unseen", "d9c_sensitive_values", "d9d_pair_labels", "d9e_samples", "d9f_no_mutation", "d9g_offline", "g1_database_scan")
            payload["status"] = "PASS" if all(payload[s]["passed"] for s in sections) and golden_leak["total"] == 0 else "FAIL"
            if payload["status"] == "PASS":
                GOLDEN_PATH.write_text(golden_text, encoding="utf-8")
            shutil.copyfile(base_files.html_path, evidence_dir / "g2_live_discovery_report.html")
            shutil.copyfile(base_files.json_path, evidence_dir / "g2_live_discovery_snapshot.json")
            shutil.copyfile(g1_files.html_path, evidence_dir / "g1_db_discovery_report.html")
            shutil.copyfile(g1_files.json_path, evidence_dir / "g1_db_discovery_snapshot.json")
            _write_json(out_path, payload)
            return payload
    finally:
        root.removeHandler(handler)
        root.setLevel(old_root_level)


def _label_counts(doc: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for e in doc["relationships"]["edges"]:
        counts[e["trust_level"]] = counts.get(e["trust_level"], 0) + 1
    return counts


def _audit_rows(audit_db: Path) -> list[Any]:
    with closing(sqlite3.connect(audit_db)) as conn:
        return [list(r) for r in conn.execute("SELECT * FROM audit_events").fetchall()]


def _write_attempts(connector: Any, host: str, port: int, hostname: str, ca_path: Path, username: str, password: str,
                    svc: ConfigService, guard: EgressGuard, key: dict[str, Any]) -> dict[str, Any]:
    """One write through the connector (refused by the guard) and one on a raw read-only session (refused by the server)."""
    probe = "dbo.dim_zone"
    conn = connector(G2_DB_NAME, [probe])
    conn.test_connection()
    connector_class, connector_number, other_error = None, None, None
    try:
        conn.execute_query(f"INSERT INTO {probe} (zone_id, zone_name) VALUES (999999, 'x')")
    except SqlSafetyError as exc:  # only the guard's own refusal counts
        connector_class, connector_number = type(exc).__name__, getattr(exc, "number", None)
    except Exception as exc:  # any other error is a failure of the check, recorded by class only
        other_error = type(exc).__name__
    server_errors: dict[str, dict[str, Any]] = {}
    with LoopbackForwarder(host, port, config_service=svc, egress_guard=guard) as fwd:
        guard.allow_loopback_port(fwd.listen_port)
        raw = connect_tds_tls(
            forwarder_host=fwd.listen_host, forwarder_port=fwd.listen_port, server_hostname=hostname, cafile=ca_path,
            user=username, password=password, database=G2_DB_NAME, config_service=svc, egress_guard=guard,
        )
        try:
            cur = raw.cursor()
            for label, sql in (
                ("insert", f"BEGIN TRAN; INSERT INTO {probe} (zone_id, zone_name) VALUES (999999, N'x');"),
                ("update", f"UPDATE {probe} SET zone_name = N'x' WHERE zone_id = 1;"),
                ("denied_column_select", "SELECT internal_flag FROM dbo.fact_events"),
            ):
                try:
                    cur.execute(sql)
                    try:
                        cur.fetchall()
                    except Exception:
                        pass
                    server_errors[label] = {"refused": False}
                except pytds.tds_base.Error as exc:
                    no = getattr(exc, "msg_no", None) or getattr(exc, "number", None)
                    server_errors[label] = {"refused": True, "error_class": type(exc).__name__, "error_number": int(no) if no is not None else None}
                finally:
                    try:
                        cur.execute("IF @@TRANCOUNT > 0 ROLLBACK;")
                    except Exception:
                        pass
            cur.execute(f"SELECT COUNT(*) FROM {probe}")
            rows_after = int(cur.fetchall()[0][0])
            cur.close()
        finally:
            raw.close()
    return {
        "connector_write_refused": connector_class is not None,
        "connector_error_class": connector_class,
        "connector_error_number": connector_number,
        "connector_other_error_class": other_error,
        "server_write_refused": server_errors["insert"]["refused"] and server_errors["update"]["refused"],
        "server_errors": server_errors,
        "probe_table_rows_after": rows_after,
    }


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="WO-G2-DISC S5 live discovery proof.")
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT_PATH)
    args = parser.parse_args()
    result = run_proof(out_path=args.out)
    print(json.dumps({"status": result["status"], "evidence_scope": result.get("evidence_scope")}))
    return 0 if result["status"] in ("PASS", "LIVE_SQL_NOT_CONFIGURED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
