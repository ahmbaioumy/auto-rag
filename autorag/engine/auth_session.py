"""Local account passwords and signed session tokens using only the Python standard library (WO-G9-SEC S-A).

Replaces the itsdangerous token of ACCESS_CONTRACT 5.5 with HMAC-SHA256 + base64url + JSON (PM-approved
substitution, same semantics: {principal_id, session_generation, issued_at, last_seen_at}, idle and absolute limits).
All sizes live in the engine settings file, section `g9_security`; all limits are schema keys `auth.*`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from autorag.engine.config import ConfigService, EngineConfig

_CLAIM_KEYS = frozenset({"principal_id", "session_generation", "issued_at", "last_seen_at", "token_id"})
_SECTION = "g9_security"
MSG_VAULT = "MSG-ACC-04"
MSG_REVOKED = "MSG-ACC-02"
MSG_LOCKED = "MSG-ACC-03"
MSG_WEAK_METHOD = "MSG-SEC-02"
MSG_PASSWORD_RULE = "MSG-SEC-01"
MSG_ROLE_IN_USE = "MSG-SEC-03"
MSG_LAST_ADMIN = "MSG-SEC-04"
MSG_EXISTS = "MSG-SEC-07"
MSG_ROLLBACK = "MSG-SEC-08"
MSG_PASSWORD_CHANGE = "MSG-SEC-09"
MSG_STORE_VERSION = "MSG-SEC-11"
MSG_LEDGER_DAMAGED = "MSG-SEC-12"
MSG_NOT_SAVED = "MSG-SEC-13"


class AuthError(RuntimeError):
    """Access refusal carrying a catalogue message ID; the text never contains secrets, tokens or passwords."""

    def __init__(self, message_id: str, text: str) -> None:
        super().__init__(f"{message_id}: {text}")
        self.message_id = message_id


def _svc(config_service: ConfigService | None) -> ConfigService:
    return config_service or ConfigService()


def deny(config_service: ConfigService | None = None) -> AuthError:
    """Generic access-denied error (MSG-ACC-01)."""
    return AuthError("MSG-ACC-01", _svc(config_service).get_message("MSG-ACC-01"))


def refuse(config_service: ConfigService | None, message_id: str, **kwargs: Any) -> AuthError:
    """Refusal with the catalogue text for its own message id; missing text fails closed as a configuration error."""
    svc = _svc(config_service)
    text = svc.get_message(message_id, **kwargs)
    return AuthError(message_id, text)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def generate_signing_key(config_service: ConfigService | None = None) -> bytes:
    """Fresh random signing key; the caller must store it in the OS vault, never on disk."""
    return secrets.token_bytes(int(_svc(config_service).engine_setting(_SECTION, "signing_key_bytes")))


def load_signing_key(getter: Callable[[], bytes | None], config_service: ConfigService | None = None) -> bytes:
    """Read the signing key from the vault; any failure or short key fails closed with MSG-ACC-04 (no fallback)."""
    svc = _svc(config_service)
    failure = AuthError(MSG_VAULT, svc.get_message("MSG-ACC-04-DETAIL"))
    try:
        key = getter()
    except Exception as exc:
        raise failure from exc
    if not isinstance(key, bytes) or len(key) < int(svc.engine_setting(_SECTION, "signing_key_bytes")):
        raise failure
    return key


@dataclass(frozen=True)
class SessionClaims:
    principal_id: str
    session_generation: int
    issued_at: int
    last_seen_at: int
    token_id: str = ""  # random per issued token: two tokens of one user in the same second never share their claims


class SessionTokenCodec:
    """Issue and verify signed session tokens; authoritative generation is supplied by the caller (the user store)."""

    def __init__(
        self,
        key: bytes,
        cfg: EngineConfig,
        *,
        config_service: ConfigService | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._svc = _svc(config_service)
        if not isinstance(key, bytes) or len(key) < int(self._svc.engine_setting(_SECTION, "signing_key_bytes")):
            raise AuthError(MSG_VAULT, self._svc.get_message("MSG-ACC-04-DETAIL"))
        self._key = key
        self._sep = str(self._svc.engine_setting(_SECTION, "token_separator"))
        self._idle = timedelta(minutes=int(cfg.get("auth.session_idle_timeout_min"))).total_seconds()
        self._absolute = timedelta(hours=int(cfg.get("auth.session_absolute_timeout_hours"))).total_seconds()
        self._clock = clock

    def _mac(self, body: str) -> bytes:
        return hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest()

    def _sign(self, doc: dict[str, Any]) -> str:
        body = _b64e(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return body + self._sep + _b64e(self._mac(body))

    def derive(self, label: str) -> bytes:
        """Domain-separated 32-byte key derived from the vault signing key (ledger MAC and password-hash sealing)."""
        return hmac.new(self._key, b"derive\0" + label.encode("ascii"), hashlib.sha256).digest()

    def sign_payload_for_test(self, doc: dict[str, Any]) -> str:
        """Sign an arbitrary payload (tests only: proves the verifier enforces the exact claim shape)."""
        return self._sign(doc)

    def issue(self, principal_id: str, session_generation: int) -> str:
        now = int(self._clock())
        return self._sign(
            {
                "principal_id": principal_id,
                "session_generation": int(session_generation),
                "issued_at": now,
                "last_seen_at": now,
                "token_id": secrets.token_hex(int(self._svc.engine_setting(_SECTION, "session_token_id_bytes"))),
            }
        )

    def _parse(self, token: str) -> SessionClaims:
        if not isinstance(token, str):
            raise deny(self._svc)
        parts = token.split(self._sep)
        if len(parts) != 2:
            raise deny(self._svc)
        body, mac_text = parts
        try:
            got_mac = _b64d(mac_text)
            expected = self._mac(body)
        except (binascii.Error, ValueError, UnicodeEncodeError) as exc:
            raise deny(self._svc) from exc
        if not hmac.compare_digest(got_mac, expected):
            raise deny(self._svc)
        try:
            doc = json.loads(_b64d(body))
        except (binascii.Error, ValueError) as exc:
            raise deny(self._svc) from exc
        if not isinstance(doc, dict) or set(doc) != _CLAIM_KEYS:
            raise deny(self._svc)
        pid = doc["principal_id"]
        if not isinstance(pid, str) or not pid:
            raise deny(self._svc)
        if not all(_is_int(doc[k]) for k in ("session_generation", "issued_at", "last_seen_at")):
            raise deny(self._svc)
        if not isinstance(doc["token_id"], str) or not doc["token_id"]:
            raise deny(self._svc)
        return SessionClaims(pid, doc["session_generation"], doc["issued_at"], doc["last_seen_at"], doc["token_id"])

    def peek(self, token: str) -> SessionClaims:
        """Signature and shape check only (no expiry, no generation): used to find the principal to look up."""
        return self._parse(token)

    def verify(self, token: str, *, current_generation: int) -> SessionClaims:
        """Return claims, or raise MSG-ACC-01 (not valid) / MSG-ACC-02 (expired or revoked)."""
        claims = self._parse(token)
        now = self._clock()
        if claims.issued_at > now or claims.last_seen_at > now or claims.last_seen_at < claims.issued_at:
            raise deny(self._svc)
        revoked = AuthError(MSG_REVOKED, self._svc.get_message(MSG_REVOKED))
        if now - claims.issued_at > self._absolute or now - claims.last_seen_at > self._idle:
            raise revoked
        if claims.session_generation != int(current_generation):
            raise revoked
        return claims

    def touch(self, token: str, *, current_generation: int) -> str:
        """Re-issue with a fresh last_seen_at; issued_at (absolute limit) never moves."""
        claims = self.verify(token, current_generation=current_generation)
        return self._sign(
            {
                "principal_id": claims.principal_id,
                "session_generation": claims.session_generation,
                "issued_at": claims.issued_at,
                "last_seen_at": int(self._clock()),
                "token_id": claims.token_id,
            }
        )


def _check_policy(cfg: EngineConfig, svc: ConfigService) -> None:
    method_key = "auth.hashing"
    if str(cfg.get(method_key)) != str(svc.engine_setting(_SECTION, "hash_scheme")):
        raise AuthError(MSG_WEAK_METHOD, svc.get_message(MSG_WEAK_METHOD, config_key=method_key))
    if bool(cfg.get("auth.allow_weak_hashing")):
        weak_key = "auth.allow_weak_hashing"
        raise AuthError(MSG_WEAK_METHOD, svc.get_message(MSG_WEAK_METHOD, config_key=weak_key))


def _derive(password: str, salt: bytes, iterations: int, svc: ConfigService) -> bytes:
    return hashlib.pbkdf2_hmac(str(svc.engine_setting(_SECTION, "hash_digest")), password.encode("utf-8"), salt, iterations)


def check_new_password(password: str, cfg: EngineConfig, config_service: ConfigService | None = None) -> None:
    """Refuse a create/reset password shorter than auth.min_password_length (MSG-SEC-01)."""
    svc = _svc(config_service)
    key = "auth.min_password_length"
    if not isinstance(password, str) or len(password) < int(cfg.get(key)):
        raise AuthError(MSG_PASSWORD_RULE, svc.get_message(MSG_PASSWORD_RULE, config_key=key))


def hash_password(password: str, cfg: EngineConfig, *, config_service: ConfigService | None = None) -> str:
    """PBKDF2-HMAC-SHA256 with a per-user random salt; iterations and floors come from the auth.* settings."""
    svc = _svc(config_service)
    _check_policy(cfg, svc)
    check_new_password(password, cfg, svc)
    iterations = int(cfg.get("auth.pbkdf2_iterations"))
    salt = secrets.token_bytes(int(svc.engine_setting(_SECTION, "password_salt_bytes")))
    sep = str(svc.engine_setting(_SECTION, "hash_separator"))
    digest = _derive(password, salt, iterations, svc)
    return sep.join((str(svc.engine_setting(_SECTION, "hash_scheme")), str(iterations), salt.hex(), digest.hex()))


def verify_password(password: str, stored: str, cfg: EngineConfig, *, config_service: ConfigService | None = None) -> bool:
    """Constant-time verify; a stored hash weaker than the schema floor never verifies."""
    svc = _svc(config_service)
    sep = str(svc.engine_setting(_SECTION, "hash_separator"))
    try:
        scheme, iter_text, salt_hex, digest_hex = str(stored).split(sep)
        iterations = int(iter_text)
        salt = bytes.fromhex(salt_hex)
        want = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    if scheme != str(svc.engine_setting(_SECTION, "hash_scheme")):
        return False
    if iterations < int(svc.safety_floor("auth.pbkdf2_iterations")):
        return False
    return hmac.compare_digest(_derive(str(password), salt, iterations, svc), want)
