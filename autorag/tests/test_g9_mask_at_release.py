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
from autorag.proofs.prove_g1_vertical_slice import release_vertical_slice_rows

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
        classes = self.policy.classify_result(
            rows, aggregate_origins={"n": {"function": "COUNT", "source_classes": {"store_id": RELEASE_PLAIN}}}
        )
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

    def test_government_ids_and_card_numbers_are_secret_with_masking_off(self) -> None:
        self.assertEqual(RELEASE_CONTACT, "contact_data")
        rows = [{"ssn": "123-45-6789", "card_number": 4111111111111111, "card_count": 4}]
        classes = self.policy.classify_result(rows)
        self.assertEqual(classes, {"ssn": RELEASE_SECRET, "card_number": RELEASE_SECRET, "card_count": RELEASE_CONTACT})
        out = self._release(rows, classes, cfg=self.off)[0]
        self.assertEqual(out["ssn"], _TOKEN)
        self.assertEqual(out["card_number"], _TOKEN)
        self.assertEqual(out["card_count"], 4)

    def test_secret_name_phrase_matches_snake_camel_spaced_and_embedded_forms(self) -> None:
        rows = [{"card_number": 4111111111111111, "cardNumber": 4111111111111111,
                 "CARD NUMBER": 4111111111111111, "customer_card_number_1": 4111111111111111, "card_count": 4}]
        classes = self.policy.classify_result(rows)
        for name in ("card_number", "cardNumber", "CARD NUMBER", "customer_card_number_1"):
            self.assertEqual(classes[name], RELEASE_SECRET)
        out = self._release(rows, classes, cfg=self.off)[0]
        for name in ("card_number", "cardNumber", "CARD NUMBER", "customer_card_number_1"):
            self.assertEqual(out[name], _TOKEN)
        self.assertEqual(out["card_count"], 4)

    def test_one_secret_cell_is_hidden_even_when_rare_in_its_column(self) -> None:
        digest = "a" * 64
        rows = [{"value": digest}, {"value": "ordinary"}, {"value": "another"}, {"value": "third"}]
        classes = self.policy.classify_result(rows)
        released = self._release(rows, classes)
        self.assertEqual(released[0]["value"], _TOKEN)
        self.assertEqual([r["value"] for r in released[1:]], ["ordinary", "another", "third"])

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

    def test_aggregate_4242_old_hidden_new_exact_with_count_origin(self) -> None:
        rows = [{"registered": 4242}]
        classes = self.policy.classify_result(
            rows,
            aggregate_origins={"registered": {"function": "COUNT", "source_classes": {"customer_id": RELEASE_CONTACT}}},
        )
        self.assertEqual(classes["registered"], RELEASE_AGGREGATE)
        self.assertEqual(self._release(rows, classes, ("4242",)), rows)

    def test_count_5_and_count_distinct_42_stay_exact_when_registered(self) -> None:
        rows = [{"count_value": 5, "distinct_value": 42}]
        classes = self.policy.classify_result(
            rows,
            aggregate_origins={
                "count_value": {"function": "COUNT", "source_classes": {"id": RELEASE_SECRET}},
                "distinct_value": {"function": "COUNT DISTINCT", "source_classes": {"id": RELEASE_SECRET}},
            },
        )
        self.assertEqual(self._release(rows, classes, ("5", "42")), rows)

    def test_sum_32_digit_decimal_stays_exact_when_source_is_plain(self) -> None:
        large = Decimal("12345678901234567890123456789012")
        rows = [{"sum_amount": large}]
        classes = self.policy.classify_result(
            rows, aggregate_origins={"sum_amount": {"function": "SUM", "source_classes": {"amount": RELEASE_PLAIN}}}
        )
        self.assertEqual(classes["sum_amount"], RELEASE_AGGREGATE)
        self.assertEqual(self._release(rows, classes), rows)

    def test_max_phone_and_sum_secret_keep_strictest_source_class(self) -> None:
        rows = [{"max_phone": _PHONE_TXT, "sum_secret": 90, "avg_amount": Decimal("12.5"), "unknown_secret": 42}]
        classes = self.policy.classify_result(
            rows,
            aggregate_origins={
                "max_phone": {"function": "MAX", "source_classes": {"phone": RELEASE_CONTACT}},
                "sum_secret": {"function": "SUM", "source_classes": {"password_hash": RELEASE_SECRET}},
                "avg_amount": {"function": "AVG", "source_classes": {"amount": RELEASE_PLAIN}},
                "unknown_secret": {"function": "MEDIAN", "source_classes": {"password_hash": RELEASE_SECRET}},
            },
        )
        self.assertEqual(classes, {"max_phone": RELEASE_CONTACT, "sum_secret": RELEASE_SECRET,
                                   "avg_amount": RELEASE_AGGREGATE, "unknown_secret": RELEASE_SECRET})
        self.assertEqual(self._release(rows, classes), [{"max_phone": _TOKEN, "sum_secret": _TOKEN,
                                                         "avg_amount": rows[0]["avg_amount"], "unknown_secret": _TOKEN}])

    def test_r4_unknown_or_missing_origin_is_hidden_and_totals_follow_origin(self) -> None:
        card = 4111111111111111
        rows = [{"mx_mixed": card, "mx_empty": 7, "mx_nofunc": 8, "sum_plain": 1234567890, "cnt_secret": 5, "card_number": 99}]
        classes = self.policy.classify_result(
            rows,
            aggregate_origins={
                "mx_mixed": {"function": "MAX", "source_classes": {"card_number": RELEASE_SECRET, "other": "unknown"}},
                "mx_empty": {"function": "MAX", "source_classes": {}},
                "mx_nofunc": {"source_classes": {"x": RELEASE_PLAIN}},
                "sum_plain": {"function": "SUM", "source_classes": {"amount": RELEASE_PLAIN}},
                "cnt_secret": {"function": "COUNT", "source_classes": {"card_number": RELEASE_SECRET}},
                "card_number": {"function": "MAX", "source_classes": {"amount": RELEASE_PLAIN}},
            },
        )
        for name in ("mx_mixed", "mx_empty", "mx_nofunc", "card_number"):
            self.assertEqual(classes[name], RELEASE_SECRET, name)
        self.assertEqual(classes["sum_plain"], RELEASE_AGGREGATE)
        self.assertEqual(classes["cnt_secret"], RELEASE_AGGREGATE)
        for cfg in (self.on, self.off):
            out = self._release(rows, classes, cfg=cfg)[0]
            for name in ("mx_mixed", "mx_empty", "mx_nofunc", "card_number"):
                self.assertEqual(out[name], _TOKEN, name)
            self.assertEqual(out["sum_plain"], 1234567890)
            self.assertEqual(out["cnt_secret"], 5)

    def test_r4_unknown_source_class_alone_is_hidden_with_masking_off(self) -> None:
        rows = [{"v": "5551234567"}]
        classes = self.policy.classify_result(rows, aggregate_origins={"v": {"function": "MAX", "source_classes": {"c": "weird"}}})
        self.assertEqual(classes["v"], RELEASE_SECRET)
        self.assertEqual(self._release(rows, classes, cfg=self.off)[0]["v"], _TOKEN)

    def test_aggregate_without_origin_gets_ordinary_class_and_known_value_masking(self) -> None:
        rows = [{"count": 5}]
        classes = self.policy.classify_result(rows)
        self.assertNotEqual(classes["count"], RELEASE_AGGREGATE)
        self.assertEqual(self._release(rows, classes, ("5",)), [{"count": _TOKEN}])

    def test_card_pattern_masks_text_but_not_a_typed_aggregate_integer(self) -> None:
        card_digits = "4111111111111111"
        rows = [{"amount": int(card_digits), "text_code": card_digits}]
        out = self._release(rows, {"amount": RELEASE_AGGREGATE, "text_code": RELEASE_AGGREGATE})
        self.assertEqual(out, [{"amount": int(card_digits), "text_code": _TOKEN}])

    def test_typed_plain_numbers_skip_hash_and_card_patterns_but_honor_known_values(self) -> None:
        rows = [{"cardish": 4111111111111111, "hexish": Decimal("12345678901234567890123456789012"), "known": 4242}]
        out = self._release(rows, {name: RELEASE_PLAIN for name in rows[0]}, ("4242",))
        self.assertEqual(out, [{"cardish": 4111111111111111, "hexish": rows[0]["hexish"], "known": _TOKEN}])

    def test_secret_value_patterns_hide_hex_and_base64_like_identifiers(self) -> None:
        values = {
            "uuid": "550e8400-e29b-41d4-a716-446655440000",
            "hex_row_key": "550e8400e29b41d4a716446655440000",
            "product_code": "Prod2026ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijk",
            "long_word": "SupercalifragilisticexpialidociousIntercontinental",
        }
        out = self._release([values], {name: RELEASE_PLAIN for name in values})[0]
        self.assertEqual(out["uuid"], values["uuid"])
        self.assertEqual(out["hex_row_key"], _TOKEN)
        self.assertEqual(out["product_code"], _TOKEN)
        self.assertEqual(out["long_word"], values["long_word"])

    def test_literal_uuid_sentinel_is_safe_without_uuid_placeholder_processing(self) -> None:
        literal = "\ue0000\ue001"
        self.assertEqual(self._release([{"text": literal}], {"text": RELEASE_PLAIN})[0]["text"], literal)

    def test_vertical_slice_rows_are_released_before_report_fields_are_built(self) -> None:
        rows = [{"region": "person@example.com", "total_revenue": _TOTAL}]
        out = release_vertical_slice_rows(rows, self.on, self.svc)
        self.assertEqual(out, [{"region": _TOKEN, "total_revenue": _TOTAL}])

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
