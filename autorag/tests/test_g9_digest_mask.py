"""Only provenance-marked engine digests bypass number-pattern masking; ordinary external strings are masked."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from autorag.engine import audit as audit_mod
from autorag.engine.audit import AuditStore, EngineDigest, mask_released, redact_mapping
from autorag.engine.config import ConfigService

_DIGEST = "abcdef" + "123456789012" + "ab" * 23  # 64 lowercase hex characters; the 12-digit run matches digit_run
_PHONE = "+20 100 123 4567"
_MASK = str(ConfigService().engine_setting("discovery_catalog", "mask_token"))


class TestDigestMask(unittest.TestCase):
    def test_unmarked_digest_shaped_data_is_masked_regardless_of_key(self) -> None:
        self.assertEqual(len(_DIGEST), 64)
        for key in ("context_sha256", "manifest_sha256", "legacy_sha256"):
            self.assertIn(_MASK, redact_mapping({key: _DIGEST})[key])
            self.assertIn(_MASK, mask_released({key: _DIGEST})[key])

    def test_marked_engine_digest_survives_masking(self) -> None:
        marked = EngineDigest(_DIGEST)
        audited = redact_mapping({"detail": marked})["detail"]
        released = mask_released({"context_sha256": marked})["context_sha256"]
        self.assertEqual(audited, _DIGEST)
        self.assertEqual(released, _DIGEST)
        self.assertIs(type(audited), str)
        self.assertIs(type(released), str)

    def test_same_digest_in_a_free_text_field_is_masked_as_today(self) -> None:
        for key in ("detail", "reason", "sha256", "context_sha"):
            out = redact_mapping({key: _DIGEST})[key]
            self.assertNotEqual(out, _DIGEST, key)
            self.assertIn(_MASK, out, key)
            self.assertEqual(out, audit_mod.redact_string(_DIGEST), key)  # exactly today's masking
        self.assertIn(_MASK, mask_released({"detail": _DIGEST})["detail"])
        self.assertIn(_MASK, redact_mapping({"items": [_DIGEST]})["items"][0])  # a list item has no field name

    def test_digest_field_with_other_content_is_masked(self) -> None:
        for value in (_PHONE, "123456789012", _DIGEST.upper(), _DIGEST + "0", " " + _DIGEST, "x" + _DIGEST[1:]):
            out = redact_mapping({"context_sha256": value})["context_sha256"]
            self.assertEqual(out, audit_mod.redact_string(value), value)
        self.assertNotIn("4567", redact_mapping({"context_sha256": _PHONE})["context_sha256"])
        self.assertIn(_MASK, mask_released({"context_sha256": _PHONE})["context_sha256"])

    def test_known_value_that_is_only_part_of_marked_digest_leaves_it_whole(self) -> None:
        self.assertEqual(
            mask_released({"context_sha256": EngineDigest(_DIGEST)}, ["123456789012"])["context_sha256"], _DIGEST
        )
        self.assertEqual(mask_released({"context_sha256": EngineDigest(_DIGEST)}, [_DIGEST])["context_sha256"], _DIGEST)

    def test_audit_row_keeps_the_digest_and_the_hash_chain_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AuditStore(Path(tmp) / "audit.sqlite")
            for kind in ("company_api_call", "company_api_call_released"):
                store.record_event(
                    kind=kind,
                    rule_id="OWN-14",
                    pid=1,
                    protocol="HTTPS",
                    remote_ip="127.0.0.1",
                    remote_port=443,
                    details={"context_sha256": EngineDigest(_DIGEST), "detail": _DIGEST},
                )
            self.assertTrue(store.verify_chain())
            with closing(sqlite3.connect(store.db_path)) as conn:
                raw_rows = [r[0] for r in conn.execute("SELECT details_json FROM audit_events ORDER BY id")]
                rows = [json.loads(raw) for raw in raw_rows]
        self.assertEqual(raw_rows[0], raw_rows[1])  # marked digest serializes byte-for-byte like a plain string
        self.assertEqual([r["context_sha256"] for r in rows], [_DIGEST, _DIGEST])
        self.assertTrue(all(_MASK in r["detail"] for r in rows))


if __name__ == "__main__":
    unittest.main()
