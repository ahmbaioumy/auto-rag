"""G9 fix round 2 (6): the object the real entry point releases is masked as ONE final object, parsed_json included."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path
from typing import Any

import sqlite3
from unittest.mock import patch

import httpx

from autorag.engine import audit as audit_mod
from autorag.engine.audit import AuditStore, mask_released
from autorag.engine.company_api_tls import PrincipalContext, send_company_api_request
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import ModelAdapterError
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests.test_g9_deadline import _Rig, _slot
from autorag.testsupport.g9_oracle import leaked_needles, load_canaries

_KEYS = {"intent", "confidence"}
_HIDDEN = ("hidden_table", "hidden_document", "short_customer_id")


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage() + " " + str(record.args))


def _model_reply(content: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}], "usage": {"total_tokens": 321}})


class TestAnswerBoundary(unittest.TestCase):
    def setUp(self) -> None:
        self.c = load_canaries()
        self.needles = [str(self.c[k]) for k in ("phone_plus", "email", "customer_id_numeric", "hidden_table", "hidden_document", "credential")]

    def _answer(self) -> dict[str, Any]:
        c = self.c
        return {
            "intent": f"Call {c['phone_plus']} or {c['email']}; ref {c['customer_id_numeric']}; see {c['hidden_table']}",
            "confidence": f"{c['hidden_document']} / {c['credential']}",
            str(c["email"]): "key canary",
            "nested": {str(c["phone_plus"]): [str(c["hidden_table"]), {"deep": str(c["customer_id_numeric"])}]},
        }

    def test_canaries_absent_from_the_real_entry_points_output_logs_and_audit(self) -> None:
        handler = _Capture()
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        old_level = logging.getLogger().level
        logging.getLogger().setLevel(logging.DEBUG)
        self.addCleanup(logging.getLogger().setLevel, old_level)
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: _model_reply(self._answer()), _slot())
            rig.audit.add_sensitive_values([str(self.c[k]) for k in _HIDDEN])
            result = rig.adapter.complete_json("question", _KEYS)  # the real entry point, no helper calls
            released = json.dumps(result, ensure_ascii=False)
            self.assertEqual(leaked_needles(released, self.needles), [])
            self.assertEqual(leaked_needles("\n".join(handler.lines), self.needles), [])
            self.assertEqual(leaked_needles(rig.audit.db_path.read_bytes(), self.needles), [])
            self.assertIn("intent", result["parsed"])  # structure survives, only the sensitive parts are masked

    def test_legitimate_numbers_and_text_are_unchanged(self) -> None:
        reply = {"intent": "Revenue was 1250 across 7 regions in 2024, up 3.5 percent", "confidence": "high", "count": 7}
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: _model_reply(reply), _slot())
            result = rig.adapter.complete_json("question", _KEYS)
        self.assertEqual(result["parsed"], reply)
        self.assertEqual(result["usage"], {"total_tokens": 321})
        self.assertEqual(result["attempts"], 1)

    def test_parsed_json_is_masked_in_the_same_object_that_carries_usage_and_slot_info(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: _model_reply(self._answer()), _slot())
            result = rig.adapter.complete_json("question", _KEYS)
        self.assertEqual(set(result), {"slot_name", "engine_type", "endpoint", "parsed", "usage", "attempts", "db_credentials_in_payload"})
        self.assertNotEqual(result["parsed"]["intent"], self._answer()["intent"])

    def test_adapter_without_an_audit_store_still_masks_patterns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: _model_reply({"intent": f"see {self.c['hidden_table']} and {self.c['email']}", "confidence": "x"}), _slot())
            rig.adapter.audit_store = None  # no audit store: pattern masking (email) still applies
            result = rig.adapter.complete_json("question", _KEYS)
        self.assertEqual(leaked_needles(json.dumps(result), [str(self.c["email"])]), [])

    def test_mask_released_keeps_ordinary_fields_whose_names_look_sensitive(self) -> None:
        out = mask_released({"message": "see 12 items", "note_text": "kept 3", "count": 12})
        self.assertEqual(out, {"message": "see 12 items", "note_text": "kept 3", "count": 12})

    def test_error_path_still_raises_a_scrubbed_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]}), _slot(retries=0))
            with self.assertRaises(ModelAdapterError):
                rig.adapter.complete_json("question", _KEYS)


class _OverrideCfg:
    """Minimal EngineConfig wrapper overriding privacy.mask_customer_data for OWN-17 tests."""

    def __init__(self, base: Any, mask_on: bool) -> None:
        self._base = base
        self._mask_on = mask_on

    def get(self, dotted_key: str) -> Any:
        if dotted_key == "privacy.mask_customer_data":
            return self._mask_on
        return self._base.get(dotted_key)


class _DummyHttpxClient:
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    def __enter__(self) -> _DummyHttpxClient:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        return self._response


class TestSharedMask(unittest.TestCase):
    """Row 13: SQL and company API share audit.mask_released, which honours privacy.mask_customer_data (default true)."""

    def setUp(self) -> None:
        self.c = load_canaries()

    def test_sql_and_company_api_call_the_same_mask_function(self) -> None:
        real_mask = audit_mod.mask_released
        call_count = 0

        def _spy(*args: Any, **kwargs: Any) -> Any:
            nonlocal call_count
            call_count += 1
            return real_mask(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_db = root / "data.sqlite"
            conn = sqlite3.connect(data_db)
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, email TEXT)")
            conn.execute("INSERT INTO items (id, email) VALUES (1, ?)", (str(self.c["email"]),))
            conn.commit()
            conn.close()

            svc = ConfigService()
            cfg = svc.load()
            audit = AuditStore(root / "audit.sqlite")
            guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite", last_block_path=root / "lb.json")
            connector = ReadOnlySqlConnector.for_sqlite(
                data_db, allowed_tables=("items",), config_service=svc, audit_store=audit, egress_guard=guard
            )
            self.addCleanup(connector.close)
            self.assertTrue(connector.test_connection().ok)

            with patch.object(audit_mod, "mask_released", side_effect=_spy):
                rows = connector.execute_query("SELECT id, email FROM items")
                self.assertEqual(call_count, 0)  # the connector hands the engine real rows; masking is at release
                self.assertEqual(rows[0]["email"], str(self.c["email"]))
                released = audit.release_rows(rows, {"id": "plain", "email": "plain"}, config=cfg, config_service=svc)
                self.assertEqual(call_count, 1)  # release_rows reuses the same shared mask function for text cells
                self.assertEqual(leaked_needles(json.dumps(released), [str(self.c["email"])]), [])
                as_contact = audit.release_rows(rows, {"id": "plain", "email": "contact_data"}, config=cfg, config_service=svc)
                self.assertEqual(leaked_needles(json.dumps(as_contact), [str(self.c["email"])]), [])

                fake_resp = httpx.Response(200, json={"ok": True})
                with (
                    patch("autorag.engine.company_api_tls.ensure_company_api_allowed", lambda *a, **k: None),
                    patch("autorag.engine.company_api_tls.validate_company_api_url", return_value=("api.local", 443)),
                    patch.object(guard, "check_http_target", return_value="127.0.0.1"),
                    patch("autorag.engine.company_api_tls.create_truststore_ssl_context", return_value=None),
                    patch("autorag.engine.company_api_tls.build_guarded_httpx_client", return_value=_DummyHttpxClient(fake_resp)),
                ):
                    send_company_api_request(
                        cfg=cfg,
                        guard=guard,
                        audit_store=audit,
                        principal=PrincipalContext(principal_id="u1", roles=("user",)),
                        allowed_roles={"user"},
                        url="https://api.local/v1/ask",
                        model_id="m1",
                        context_text="hello",
                        vault_get_secret=lambda _name: "dummy-key",
                        config_service=svc,
                    )
                self.assertEqual(call_count, 2)  # company API text: one more call of the same function

    def test_mask_off_setting_releases_unmasked(self) -> None:
        svc = ConfigService()
        cfg_off = _OverrideCfg(svc.load(), mask_on=False)
        sample = {
            "email": str(self.c["email"]),
            "phone": str(self.c["phone_plus"]),
            "nested": {str(self.c["email"]): str(self.c["customer_id_numeric"])},
        }
        out = audit_mod.mask_released(sample, [str(self.c["hidden_table"])], config=cfg_off, config_service=svc)
        self.assertEqual(out, sample)

    def test_mask_on_masks_nested_keys_and_numbers(self) -> None:
        svc = ConfigService()
        cfg_on = _OverrideCfg(svc.load(), mask_on=True)
        num = int(self.c["customer_id_numeric"])
        sample = {
            str(self.c["email"]): {
                "ref": num,
                str(self.c["phone_plus"]): f"see {self.c['hidden_table']}",
            }
        }
        out = audit_mod.mask_released(sample, [str(self.c["hidden_table"]), str(num)], config=cfg_on, config_service=svc)
        needles = [str(self.c["email"]), str(self.c["phone_plus"]), str(self.c["hidden_table"]), str(num)]
        self.assertEqual(leaked_needles(json.dumps(out), needles), [])
        # default when config is None also masks
        out_default = audit_mod.mask_released(sample, [str(self.c["hidden_table"]), str(num)])
        self.assertEqual(leaked_needles(json.dumps(out_default), needles), [])


if __name__ == "__main__":
    unittest.main()
