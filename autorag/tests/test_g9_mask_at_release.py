"""G9 mask-at-release: the connector hands the engine real typed rows; audit.release_rows masks by column class."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine.audit import AuditStore, release_rows
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sensitive import (
    RELEASE_AGGREGATE,
    RELEASE_CONTACT,
    RELEASE_PLAIN,
    RELEASE_SECRET,
    build_floor_policy,
)
from autorag.engine.sql_connector import ReadOnlySqlConnector

_TOKEN = "[hidden]"
_TOTAL = 1234567890
_OID = 2105058535
_PHONE_NUM = 5551234567
_PHONE_TXT = "5551234567"


class _Cfg:
    def __init__(self, base: Any, mask_on: bool) -> None:
        self._base, self._on = base, mask_on

    def get(self, key: str) -> Any:
        return self._on if key == "privacy.mask_customer_data" else self._base.get(key)


class TestConnectorGivesRealRows(unittest.TestCase):
    def test_total_and_object_id_arrive_unchanged_and_typed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "data.sqlite"
            c = sqlite3.connect(db)
            c.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, total INTEGER, phone TEXT)")
            c.execute("INSERT INTO items VALUES (?, ?, ?)", (_OID, _TOTAL, _PHONE_TXT))
            c.commit()
            c.close()
            svc = ConfigService()
            cfg = svc.load()
            audit = AuditStore(root / "audit.sqlite")
            guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite", last_block_path=root / "lb.json")
            conn = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=("items",), config_service=svc, audit_store=audit, egress_guard=guard)
            self.addCleanup(conn.close)
            self.assertTrue(conn.test_connection().ok)
            rows = conn.execute_query("SELECT id, total, phone FROM items")
            self.assertEqual(rows[0]["id"], _OID)
            self.assertEqual(rows[0]["total"], _TOTAL)
            self.assertIsInstance(rows[0]["total"], int)
            self.assertEqual(rows[0]["phone"], _PHONE_TXT)  # the engine sees it; release_rows hides it where shown


class TestReleaseRows(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.on = _Cfg(self.cfg, True)
        self.off = _Cfg(self.cfg, False)
        self.policy = build_floor_policy(self.svc)

    def _release(self, rows: list[dict[str, Any]], classes: dict[str, str], known: tuple[str, ...] = (), cfg: Any = None) -> list[dict[str, Any]]:
        return release_rows(rows, classes, known, config=cfg or self.on, config_service=self.svc)

    def test_total_from_non_sensitive_column_unchanged_and_aggregates_never_touched(self) -> None:
        rows = [{"total_amount": _TOTAL, "n": 987654321012, "day": date(2026, 1, 2), "price": Decimal("12345678901.50")}]
        classes = self.policy.classify_result(rows, aggregate_names=("n",))
        self.assertEqual(classes["total_amount"], RELEASE_PLAIN)
        self.assertEqual(classes["n"], RELEASE_AGGREGATE)
        self.assertEqual(self._release(rows, classes), rows)

    def test_phone_as_text_and_as_number_is_masked(self) -> None:
        rows = [{"phone": _PHONE_TXT, "customer_phone": _PHONE_NUM, "mobile_no": _PHONE_NUM, "contact": "+966 55 123 4567"}]
        classes = self.policy.classify_result(rows)
        out = self._release(rows, classes)[0]
        self.assertEqual(set(out.values()), {_TOKEN})
        self.assertEqual(self._release(rows, classes, cfg=self.off)[0]["phone"], _PHONE_TXT)  # setting off: contact data shown

    def test_secret_is_never_released_even_with_masking_off(self) -> None:
        rows = [{"password_hash": "$2b$12$" + "a" * 30, "api_token": 7, "pin": "1234", "digest": "a" * 64}]
        classes = self.policy.classify_result(rows)
        self.assertEqual(set(classes.values()), {RELEASE_SECRET})
        for cfg in (self.on, self.off):
            self.assertEqual(set(self._release(rows, classes, cfg=cfg)[0].values()), {_TOKEN})

    def test_unknown_class_is_masked_like_contact_data(self) -> None:
        rows = [{"mystery": "hello", "other": 5}]
        self.assertEqual(set(self._release(rows, {})[0].values()), {_TOKEN})
        self.assertEqual(set(self._release(rows, {"mystery": "no_such_class", "other": RELEASE_CONTACT})[0].values()), {_TOKEN})
        self.assertEqual(self._release(rows, {}, cfg=self.off), rows)  # only the setting can show contact data

    def test_a_listed_aggregate_is_not_masked_but_an_unlisted_one_fails_closed(self) -> None:
        rows = [{"s": _TOTAL}]
        self.assertEqual(self._release(rows, {"s": RELEASE_AGGREGATE}), rows)
        self.assertEqual(self._release(rows, {})[0]["s"], _TOKEN)

    def test_hidden_names_stay_hidden_in_values_and_keys_also_with_masking_off(self) -> None:
        rows = [{"note": "see Secret_Vault_Table now", "ref": 4242, "Secret_Vault_Table": "x"}]
        classes = {"note": RELEASE_PLAIN, "ref": RELEASE_PLAIN, "Secret_Vault_Table": RELEASE_PLAIN}
        for cfg in (self.on, self.off):
            out = self._release(rows, classes, ("Secret_Vault_Table", "4242"), cfg=cfg)[0]
            self.assertNotIn("Secret_Vault_Table", str(out))
            self.assertEqual(out["ref"], _TOKEN)

    def test_text_in_plain_column_keeps_the_pattern_masks(self) -> None:
        out = self._release([{"comment": "call 5551234567 or a@b.example now"}], {"comment": RELEASE_PLAIN})[0]["comment"]
        self.assertNotIn("5551234567", out)
        self.assertNotIn("a@b.example", out)
        self.assertIn("now", out)

    def test_audit_store_method_uses_registered_hidden_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditStore(Path(tmp) / "a.sqlite")
            audit.add_sensitive_values(["Hidden_Doc"])
            out = audit.release_rows([{"t": "see Hidden_Doc"}], {"t": RELEASE_PLAIN}, config=self.on, config_service=self.svc)
            self.assertNotIn("Hidden_Doc", str(out))


if __name__ == "__main__":
    unittest.main()
