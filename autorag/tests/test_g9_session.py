"""G9 S-A: stdlib signed session tokens and local password hashing (ACCESS_CONTRACT 5.2 / 5.5)."""

from __future__ import annotations

import base64
import json
import unittest
from unittest.mock import patch

from autorag.engine.auth_session import (
    AuthError,
    SessionClaims,
    SessionTokenCodec,
    hash_password,
    load_signing_key,
    verify_password,
)
from autorag.engine.config import ConfigError, ConfigService

_KEY = b"k" * 32
_OTHER_KEY = b"o" * 32


class _Clock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


def _cfg():
    svc = ConfigService()
    return svc, svc.load()


def _codec(clock: _Clock, key: bytes = _KEY) -> SessionTokenCodec:
    svc, cfg = _cfg()
    return SessionTokenCodec(key, cfg, config_service=svc, clock=clock)


def _b64d(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class TestSessionToken(unittest.TestCase):
    def test_roundtrip_has_exact_keys(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 3)
        payload = json.loads(_b64d(token.split(".")[0]))
        self.assertEqual(
            sorted(payload), ["issued_at", "last_seen_at", "principal_id", "session_generation", "token_id"]
        )
        self.assertTrue(payload["token_id"])
        self.assertNotEqual(codec.issue("alice", 3), token)  # same user, same second: still two different tokens
        claims = codec.verify(token, current_generation=3)
        self.assertIsInstance(claims, SessionClaims)
        self.assertEqual((claims.principal_id, claims.session_generation), ("alice", 3))

    def test_tampered_payload_rejected(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        body, mac = token.split(".")
        evil = json.loads(_b64d(body))
        evil["principal_id"] = "admin"
        forged_body = base64.urlsafe_b64encode(json.dumps(evil, sort_keys=True).encode()).rstrip(b"=").decode()
        with self.assertRaises(AuthError) as ctx:
            codec.verify(forged_body + "." + mac, current_generation=1)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")

    def test_tampered_mac_and_malformed_rejected(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        body, mac = token.split(".")
        flipped = ("A" if mac[0] != "A" else "B") + mac[1:]
        for bad in (body + "." + flipped, body, "", "a.b.c", body + "." + mac + "x", "!!." + mac):
            with self.assertRaises(AuthError):
                codec.verify(bad, current_generation=1)

    def test_wrong_key_rejected(self) -> None:
        clock = _Clock()
        token = _codec(clock, _KEY).issue("alice", 1)
        with self.assertRaises(AuthError):
            _codec(clock, _OTHER_KEY).verify(token, current_generation=1)

    def test_extra_or_missing_keys_rejected(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        good = json.loads(_b64d(codec.issue("alice", 1).split(".")[0]))
        for mutate in (lambda d: d.update(extra=1), lambda d: d.pop("last_seen_at"), lambda d: d.update(session_generation="1"), lambda d: d.update(issued_at=True)):
            doc = dict(good)
            mutate(doc)
            token = codec.sign_payload_for_test(doc)
            with self.assertRaises(AuthError):
                codec.verify(token, current_generation=1)

    def test_idle_and_absolute_expiry_from_config(self) -> None:
        svc, cfg = _cfg()
        idle = float(cfg.get("auth.session_idle_timeout_min")) * 60
        absolute = float(cfg.get("auth.session_absolute_timeout_hours")) * 3600
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        clock.t += idle - 1
        codec.verify(token, current_generation=1)
        clock.t += 2
        with self.assertRaises(AuthError) as ctx:
            codec.verify(token, current_generation=1)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-02")
        # touching extends idle but never the absolute limit
        clock.t = 1_000_000.0
        token = codec.issue("alice", 1)
        issued = clock.t
        while clock.t - issued < absolute - idle:
            clock.t += idle - 1
            token = codec.touch(token, current_generation=1)
        clock.t = issued + absolute + 1
        with self.assertRaises(AuthError):
            codec.verify(token, current_generation=1)

    def test_generation_mismatch_means_revoked(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        with self.assertRaises(AuthError) as ctx:
            codec.verify(token, current_generation=2)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-02")

    def test_future_issued_at_rejected(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        clock.t -= 1000
        with self.assertRaises(AuthError):
            codec.verify(token, current_generation=1)

    def test_constant_time_compare_is_used(self) -> None:
        clock = _Clock()
        codec = _codec(clock)
        token = codec.issue("alice", 1)
        with patch("autorag.engine.auth_session.hmac.compare_digest", wraps=__import__("hmac").compare_digest) as spy:
            codec.verify(token, current_generation=1)
        self.assertTrue(spy.called)

    def test_short_signing_key_refused(self) -> None:
        svc, cfg = _cfg()
        with self.assertRaises(AuthError):
            SessionTokenCodec(b"short", cfg, config_service=svc)


class TestSigningKeyVault(unittest.TestCase):
    def test_vault_failure_fails_closed_msg_acc_04(self) -> None:
        def _boom() -> bytes | None:
            raise RuntimeError("vault down")

        with self.assertRaises(AuthError) as ctx:
            load_signing_key(_boom)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-04")

    def test_missing_key_no_plaintext_fallback(self) -> None:
        with self.assertRaises(AuthError) as ctx:
            load_signing_key(lambda: None)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-04")

    def test_key_returned_from_vault(self) -> None:
        self.assertEqual(load_signing_key(lambda: _KEY), _KEY)


class TestPasswordHash(unittest.TestCase):
    def test_hash_params_come_from_config(self) -> None:
        svc, cfg = _cfg()
        iters = int(cfg.get("auth.pbkdf2_iterations"))
        stored = hash_password("correct horse battery", cfg, config_service=svc)
        scheme, it, salt, digest = stored.split("$")
        self.assertEqual(scheme, "pbkdf2_sha256")
        self.assertEqual(int(it), iters)
        self.assertGreaterEqual(int(it), 600000)
        self.assertEqual(len(bytes.fromhex(salt)), 32)
        self.assertTrue(verify_password("correct horse battery", stored, cfg, config_service=svc))
        self.assertFalse(verify_password("wrong horse battery!", stored, cfg, config_service=svc))

    def test_salt_is_per_user_random(self) -> None:
        svc, cfg = _cfg()
        a = hash_password("correct horse battery", cfg, config_service=svc)
        b = hash_password("correct horse battery", cfg, config_service=svc)
        self.assertNotEqual(a.split("$")[2], b.split("$")[2])

    def test_short_password_rejected_naming_key(self) -> None:
        svc, cfg = _cfg()
        with self.assertRaises(AuthError) as ctx:
            hash_password("short8chr", cfg, config_service=svc)
        self.assertIn("auth.min_password_length", str(ctx.exception))

    def test_weak_settings_rejected(self) -> None:
        svc, cfg = _cfg()
        base = cfg.to_dict()
        for patch_auth in ({"hashing": "bcrypt"}, {"hashing": "sha256_salt_prefix"}, {"allow_weak_hashing": True}):
            weak = svc._validate_and_build({**base, "auth": {**base["auth"], **patch_auth}})
            with self.assertRaises(AuthError):
                hash_password("correct horse battery", weak, config_service=svc)
        with self.assertRaises(ConfigError):
            svc._validate_and_build({**base, "auth": {**base["auth"], "pbkdf2_iterations": 1000}})
        with self.assertRaises(ConfigError):
            svc._validate_and_build({**base, "auth": {**base["auth"], "min_password_length": 8}})
        with self.assertRaises(ConfigError):
            svc._validate_and_build({**base, "auth": {**base["auth"], "method": "sql_table"}})

    def test_weak_stored_hash_never_verifies(self) -> None:
        svc, cfg = _cfg()
        weak = "pbkdf2_sha256$1000$" + "00" * 32 + "$" + "11" * 32
        self.assertFalse(verify_password("anything at all!!", weak, cfg, config_service=svc))
        self.assertFalse(verify_password("anything at all!!", "garbage", cfg, config_service=svc))

    def test_verify_uses_compare_digest(self) -> None:
        svc, cfg = _cfg()
        stored = hash_password("correct horse battery", cfg, config_service=svc)
        with patch("autorag.engine.auth_session.hmac.compare_digest", wraps=__import__("hmac").compare_digest) as spy:
            verify_password("correct horse battery", stored, cfg, config_service=svc)
        self.assertTrue(spy.called)


if __name__ == "__main__":
    unittest.main()
