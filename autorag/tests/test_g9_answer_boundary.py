"""G9 fix round 2 (6): the object the real entry point releases is masked as ONE final object, parsed_json included."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path
from typing import Any

import httpx

from autorag.engine.audit import mask_released
from autorag.engine.model_adapter import ModelAdapterError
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


if __name__ == "__main__":
    unittest.main()
