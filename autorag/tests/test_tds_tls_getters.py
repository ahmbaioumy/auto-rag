"""Getter + S5.a evaluation tests (would have caught the wrong-attribute / NULL encrypt_option bug)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from autorag.engine.tds_tls import (
    get_tds_tls_cipher,
    get_tds_tls_peer_not_after,
    get_tds_tls_protocol_version,
)
from autorag.proofs.prove_g1_live_sql import evaluate_s5a

_NOT_AFTER = datetime(2036, 12, 12, tzinfo=timezone.utc)


class _FakeTls:
    def get_protocol_version_name(self) -> str:
        return "TLSv1.2"

    def get_cipher_name(self) -> str:
        return "ECDHE-RSA-AES256-GCM-SHA384"

    def get_peer_certificate(self) -> object:
        return SimpleNamespace(to_cryptography=lambda: SimpleNamespace(not_valid_after_utc=_NOT_AFTER))


def _fake_conn(*, via_main_session: bool = False) -> SimpleNamespace:
    enc = SimpleNamespace(_tls_conn=_FakeTls())
    if via_main_session:
        sess = SimpleNamespace(_writer=SimpleNamespace(_transport=enc))
        return SimpleNamespace(_tds_socket=SimpleNamespace(sock=None, main_session=sess))
    return SimpleNamespace(_tds_socket=SimpleNamespace(sock=enc, main_session=None))


class TdsTlsGetterTests(unittest.TestCase):
    def test_getters_read_pytds_tds_socket(self) -> None:
        for via in (False, True):
            conn = _fake_conn(via_main_session=via)
            self.assertEqual(get_tds_tls_protocol_version(conn), "TLSv1.2")
            self.assertEqual(get_tds_tls_cipher(conn), "ECDHE-RSA-AES256-GCM-SHA384")
            self.assertEqual(get_tds_tls_peer_not_after(conn), _NOT_AFTER)

    def test_getters_none_without_tls(self) -> None:
        conn = SimpleNamespace(_tds_socket=SimpleNamespace(sock=SimpleNamespace(), main_session=None))
        self.assertIsNone(get_tds_tls_protocol_version(conn))
        self.assertIsNone(get_tds_tls_cipher(conn))
        self.assertIsNone(get_tds_tls_peer_not_after(conn))


class EvaluateS5aTests(unittest.TestCase):
    def _kw(self, **over: object) -> dict[str, object]:
        base: dict[str, object] = {
            "observed": {"encrypt_option": "TRUE", "net_transport": "TCP", "auth_scheme": "SQL"},
            "client_tls_version": "TLSv1.2",
            "client_cipher": "AES256-GCM",
            "not_after": datetime.now(timezone.utc) + timedelta(days=3650),
            "min_not_after": datetime.now(timezone.utc) + timedelta(days=365),
            "cleartext_login7_count": 0,
            "client_bytes_after_handshake": 100,
            "spid": 51,
        }
        base.update(over)
        return base

    def test_pass(self) -> None:
        self.assertTrue(evaluate_s5a(**self._kw())["passed"])  # type: ignore[arg-type]

    def test_null_encrypt_option_fails(self) -> None:
        obs = {"encrypt_option": None, "net_transport": "TCP", "auth_scheme": "SQL"}
        self.assertFalse(evaluate_s5a(**self._kw(observed=obs))["passed"])  # type: ignore[arg-type]

    def test_false_encrypt_option_fails(self) -> None:
        obs = {"encrypt_option": "FALSE", "net_transport": "TCP", "auth_scheme": "SQL"}
        self.assertFalse(evaluate_s5a(**self._kw(observed=obs))["passed"])  # type: ignore[arg-type]

    def test_missing_client_tls_fails(self) -> None:
        self.assertFalse(evaluate_s5a(**self._kw(client_tls_version=None))["passed"])  # type: ignore[arg-type]
        self.assertFalse(evaluate_s5a(**self._kw(not_after=None))["passed"])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
