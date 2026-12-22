"""G9 S-A: PII canaries never reach audit.sqlite, logs, exception strings or answer text."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

from autorag.engine.audit import AuditStore, configure_audit_logger, scrub_text
from autorag.engine.auth_session import AuthError
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import LocalModelAdapter, ModelAdapterError, ModelSlotConfig
from autorag.engine.sensitive import build_floor_policy
from autorag.testsupport.g9_oracle import canary_needles, leaked_needles, load_canaries

_HIDDEN = ("hidden_table", "hidden_document", "short_customer_id")


def _details(c: dict[str, object]) -> dict[str, object]:
    return {
        "free_note": f"customer rang from {c['phone_plus']} about {c['hidden_table']}",
        "arbitrary_key": f"mail {c['email']}",
        "cid": c["customer_id_numeric"],
        "nested": {"deep": [f"cred {c['credential']}", c["short_customer_id"], c["hidden_document"]]},
    }


class TestCanaries(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.c = load_canaries()
        self.hidden = [str(self.c[k]) for k in _HIDDEN]

    def test_audit_sqlite_bytes_contain_no_canary(self) -> None:
        store = AuditStore(self.root / "audit.sqlite")
        store.add_sensitive_values(self.hidden)
        store.record_event(kind="probe_event", rule_id="G9-CANARY", pid=1, protocol="SQLITE",
                           remote_ip="127.0.0.1", remote_port=0, details=_details(self.c))
        self.assertTrue(store.verify_chain())
        raw = (self.root / "audit.sqlite").read_bytes()
        with closing(sqlite3.connect(store.db_path)) as conn:
            dump = json.dumps(conn.execute("SELECT details_json FROM audit_events").fetchall())
        self.assertEqual(leaked_needles(raw), [])
        self.assertEqual(leaked_needles(dump), [])

    def test_numeric_id_redacted_by_known_value_not_only_pattern(self) -> None:
        store = AuditStore(self.root / "audit.sqlite")
        store.add_sensitive_values(["4815"])
        store.record_event(kind="probe_event", rule_id="G9-CANARY", pid=1, protocol="SQLITE",
                           remote_ip="127.0.0.1", remote_port=0, details={"cid": 4815, "rows": 7})
        with closing(sqlite3.connect(store.db_path)) as conn:
            details = json.loads(conn.execute("SELECT details_json FROM audit_events").fetchone()[0])
        self.assertNotEqual(details["cid"], 4815)
        self.assertEqual(details["rows"], 7)

    def test_structlog_output_has_no_canary(self) -> None:
        lines: list[str] = []
        log = configure_audit_logger(sink=lines.append)
        log.info("probe", **_details(self.c))
        self.assertEqual(leaked_needles("\n".join(lines), [str(self.c[k]) for k in ("phone_plus", "email", "credential", "customer_id_numeric")]), [])

    def test_exception_text_from_model_failure_is_scrubbed(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        db = self.root / "audit2.sqlite"
        guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=db, last_block_path=self.root / "lb.json")
        store = AuditStore(db)
        store.add_sensitive_values(self.hidden)

        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"failed for {self.c['phone_plus']} {self.c['hidden_table']} {self.c['email']}", request=request)

        slot = ModelSlotConfig(slot_name="s", engine_type="bundled_llama_cpp", endpoint_url="http://127.0.0.1:18111",
                               model_id="m", ctx_size=1024, temperature=0.0, max_tokens=64, request_timeout_sec=2.0,
                               malformed_output_retries=0, pending_limit=2, max_concurrent_requests=1)
        adapter = LocalModelAdapter(slot, guard, audit_store=store, config_service=svc, transport=httpx.MockTransport(boom))
        with self.assertRaises(ModelAdapterError) as ctx:
            adapter.complete_json("q", {"intent"})
        self.assertEqual(leaked_needles(str(ctx.exception)), [])
        self.assertEqual(leaked_needles(db.read_bytes()), [])

    def test_auth_errors_and_audit_never_carry_passwords_or_tokens(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        store = AuthStore(self.root / "auth_acl.sqlite", cfg, config_service=svc,
                          audit_store=AuditStore(self.root / "audit3.sqlite"),
                          ledger_path=self.root / "ledger.jsonl")
        pw = "Canary-Password-Value-1"
        store.create_user("u1", pw, roles=("user",))
        with self.assertRaises(AuthError) as ctx:
            store.sign_in("u1", pw + "x")
        self.assertNotIn(pw, str(ctx.exception))
        self.assertEqual(leaked_needles((self.root / "audit3.sqlite").read_bytes(), [pw, pw + "x"]), [])
        self.assertEqual(leaked_needles((self.root / "auth_acl.sqlite").read_bytes(), [pw]), [])

    def test_answer_text_masked_by_floor_policy_and_known_hidden_names(self) -> None:
        svc = ConfigService()
        policy = build_floor_policy(svc)
        answer = (f"Call {self.c['phone_plus']} or {self.c['email']}; ref {self.c['customer_id_numeric']}; "
                  f"see {self.c['hidden_table']} and {self.c['hidden_document']}.")
        masked = policy.mask_known(policy.mask_text(answer), [self.c["hidden_table"], self.c["hidden_document"]])
        needles = [str(self.c[k]) for k in ("phone_plus", "email", "customer_id_numeric", "hidden_table", "hidden_document")]
        self.assertEqual(leaked_needles(masked, needles), [])

    def test_scrub_text_helper(self) -> None:
        out = scrub_text(f"x {self.c['phone_plus']} {self.c['email']} y", known=())
        self.assertEqual(leaked_needles(out, [str(self.c["phone_plus"]), str(self.c["email"])]), [])

    def _key_payload(self) -> dict[str, object]:
        c = self.c
        return {
            str(c["phone_plus"]): 1,
            f"mail {c['email']}": 2,
            str(c["hidden_table"]): 3,
            "nested": {str(c["hidden_document"]): [{str(c["short_customer_id"]): 4}], f"cid {c['customer_id_numeric']}": 5},
        }

    def test_canaries_used_as_dictionary_keys_never_reach_audit_sqlite(self) -> None:
        store = AuditStore(self.root / "audit_keys.sqlite")
        store.add_sensitive_values(self.hidden)
        store.record_event(kind="probe_event", rule_id="G9-CANARY", pid=1, protocol="SQLITE",
                           remote_ip="127.0.0.1", remote_port=0, details=self._key_payload())
        self.assertEqual(leaked_needles((self.root / "audit_keys.sqlite").read_bytes()), [])
        with closing(sqlite3.connect(store.db_path)) as conn:
            details = json.loads(conn.execute("SELECT details_json FROM audit_events").fetchone()[0])
        self.assertEqual(len(details), 4)  # masked keys that collide keep every value (none is dropped)
        self.assertEqual(sorted(v for v in details.values() if isinstance(v, int)), [1, 2, 3])

    def test_canaries_used_as_keys_never_reach_structlog_output(self) -> None:
        lines: list[str] = []
        log = configure_audit_logger(sink=lines.append, known_values=self.hidden)
        log.info("probe", payload=self._key_payload(), **{str(self.c["phone_plus"]): 9})
        log.info(f"event mentioning {self.c['hidden_table']} and {self.c['phone_plus']}")
        self.assertEqual(leaked_needles("\n".join(lines)), [])

    def test_structlog_masks_known_numeric_and_text_values(self) -> None:
        lines: list[str] = []
        log = configure_audit_logger(sink=lines.append, known_values=["4815"])
        log.info("probe", cid=4815, note="ticket 4815 closed", rows=7)
        joined = "\n".join(lines)
        self.assertNotIn("4815", joined)
        self.assertIn("7", joined)

    def test_all_canaries_nonempty_fixture(self) -> None:
        self.assertGreaterEqual(len(canary_needles(self.c)), 7)


if __name__ == "__main__":
    unittest.main()
