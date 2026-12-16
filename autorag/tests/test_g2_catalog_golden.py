"""WO-G2-DISC S5: the captured live SQL Server catalog rows, fed through the catalog parser, match the answer key.

The golden file holds object metadata only (no values; users, excluded and sensitive-column rows removed). Runs in CI
without a database. The comparison helpers are the same ones the live proof uses.
"""

from __future__ import annotations

import json
import re
import unittest
from typing import Any

from autorag.engine import discovery
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.proofs.prove_g2_discovery import GOLDEN_PATH, filter_golden, load_key, topic_of
from autorag.tests.test_g2_discovery import FakeTsql, _cfg

_SVC = ConfigService()


def _l(x: Any) -> str:
    return str(x).lower()


class _GoldenExecutor(FakeTsql):
    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        super().__init__(objects=[], defs={}, columns={}, data={})
        self.rows = rows

    def _execute(self, sql: str, params: Any, timeout: float, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        self.statements.append(sql)
        topic = topic_of(sql)
        assert topic is not None, "only catalog statements are expected"
        return self._page(sorted(self.rows.get(topic, []), key=lambda r: r["oid"]), sql, "oid")


def _parse(golden: dict[str, Any], page_rows: int | None = None) -> discovery._RawCatalog:
    key = load_key("base")
    cfg = _cfg(auto={"excluded_tables": key["excluded_tables"]}, auth={"users_table": key["users_table"]}, sql_server=True)
    guard = EgressGuard.from_config(cfg, config_service=_SVC)
    tables = [str(t) for t in _SVC.engine_setting("discovery_catalog", "sqlserver_tables")]
    fake = _GoldenExecutor(golden["rows"])

    def make(allowed: Any) -> ReadOnlySqlConnector:
        return ReadOnlySqlConnector(
            dialect="tsql", allowed_tables=list(allowed), config=cfg, egress_guard=guard, config_service=_SVC, executor=fake
        )

    catalog = make(tables)
    catalog.test_connection()
    scanner = discovery._Scanner(catalog, make, _SVC, cfg, None, page_rows)
    return scanner.read_sqlserver()


class GoldenCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.key = load_key("base")
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        cls.raw = _parse(cls.golden)
        cls.mask = build_policy(_cfg(auto={"excluded_tables": cls.key["excluded_tables"]}, auth={"users_table": cls.key["users_table"]}), _SVC).mask_text
        cls.sm = cls.key["schemas"]["sqlserver"]
        cls.hidden = {_l(t) for t in (*cls.key["excluded_tables"], cls.key["users_table"])}
        cls.sens = {(_l(s["table"]), _l(s["column"])) for s in cls.key["sensitive_set"]}

    def test_no_hidden_name_and_no_value_in_the_golden_text(self) -> None:
        text = GOLDEN_PATH.read_text(encoding="utf-8")
        names = self.key["names_must_be_absent_from_outputs"]
        for name in (*names["tables"], *names["columns"]):
            self.assertIsNone(re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text), name)
        self.assertEqual(self.golden, filter_golden(self.golden["rows"], self.key, self.mask))

    def test_objects_match_the_key(self) -> None:
        got = {(o.schema.lower(), o.name.lower(), o.kind) for o in self.raw.objects}
        want = {(_l(self.sm[t["schema"]]), _l(t["name"]), "table") for t in self.key["tables"] if _l(t["name"]) not in self.hidden}
        want |= {(_l(self.sm[v["schema"]]), _l(v["name"]), "view") for v in self.key["views"]}
        want |= {(_l(self.sm[p["schema"]]), _l(p["name"]), "procedure") for p in self.key["procedures_sqlserver"]}
        self.assertEqual(got, want)

    def test_columns_primary_keys_and_row_counts_match_the_key(self) -> None:
        objs = {(o.schema.lower(), o.name.lower()): o for o in self.raw.objects}
        for t in self.key["tables"]:
            if _l(t["name"]) in self.hidden:
                continue
            sk = (_l(self.sm[t["schema"]]), _l(t["name"]))
            cols = {c.name.lower() for c in next(v for k, v in self.raw.columns.items() if (k[0].lower(), k[1].lower()) == sk)}
            want = {_l(c["name"]) for c in t["columns"] if (_l(t["name"]), _l(c["name"])) not in self.sens}
            self.assertEqual(cols, want, t["name"])
            pk = next((v for k, v in self.raw.primary.items() if (k[0].lower(), k[1].lower()) == sk), ())
            self.assertEqual(tuple(_l(c) for c in pk), tuple(_l(c) for c in (t["primary_key"] or ())), t["name"])
            self.assertEqual(objs[sk].row_count, t["row_count"], t["name"])

    def test_foreign_keys_match_the_key_with_their_server_state(self) -> None:
        got = {
            (_l(f.schema_name), _l(f.table), tuple(map(_l, f.columns)), _l(f.ref_schema), _l(f.ref_table), tuple(map(_l, f.ref_columns))): (
                f.disabled,
                f.not_trusted,
            )
            for f in self.raw.fks
        }
        want = {}
        for f in self.key["foreign_keys"]:
            sig = (_l(self.sm[f["schema"]]), _l(f["table"]), tuple(map(_l, f["columns"])), _l(self.sm[f["ref_schema"]]), _l(f["ref_table"]), tuple(map(_l, f["ref_columns"])))
            state = f.get("sqlserver_state", "trusted")
            want[sig] = {"trusted": (False, False), "not_trusted": (False, True), "disabled": (True, True)}[state]
        self.assertEqual({k: v[1] for k, v in got.items()}, {k: v[1] for k, v in want.items()})
        self.assertEqual({k for k, v in got.items() if v[0]}, {k for k, v in want.items() if v[0]})

    def test_comments_and_definitions_match_the_key(self) -> None:
        objs = {(o.schema.lower(), o.name.lower()): o for o in self.raw.objects}
        for c in self.key["comments_sqlserver"]:
            if _l(c["table"]) in self.hidden or (_l(c["table"]), _l(c["column"] or "")) in self.sens:
                continue
            sk = (_l(self.sm[c["schema"]]), _l(c["table"]))
            if c["column"] is None:
                self.assertEqual((objs[sk].comment or "").strip(), self.mask(c["text"]).strip(), c["table"])
            else:
                got = next(v for k, v in self.raw.column_comments.items() if (k[0].lower(), k[1].lower(), k[2].lower()) == (*sk, _l(c["column"])))
                self.assertEqual(got.strip(), self.mask(c["text"]).strip())
        for v in self.key["views"]:
            o = objs[(_l(self.sm[v["schema"]]), _l(v["name"]))]
            self.assertEqual(o.definition is not None, bool(v["definition_readable_sqlserver"]), v["name"])
        for p in self.key["procedures_sqlserver"]:
            o = objs[(_l(self.sm[p["schema"]]), _l(p["name"]))]
            self.assertEqual(o.definition is not None, bool(p["definition_readable_sqlserver"]), p["name"])

    def test_small_pages_give_the_same_parse(self) -> None:
        small = _parse(self.golden, page_rows=7)
        self.assertEqual([(o.schema, o.name, o.row_count) for o in small.objects], [(o.schema, o.name, o.row_count) for o in self.raw.objects])
        self.assertEqual(len(small.fks), len(self.raw.fks))


if __name__ == "__main__":
    unittest.main()
