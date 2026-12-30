"""Private columns are copied only as one-way codes: HMAC with the secret key of this installation.

The same value gives the same code in every table and database, so repeated deliveries, corrections, links and "how many
different" work, while the value itself is in no file. The key is made at the first Build and kept in the key store of the
app; it is never written beside the data. A small value set cannot be guessed from the codes without it."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import secrets
import unicodedata
from decimal import Context, Decimal
from typing import Any

from autorag.engine.config import ConfigService

# The declared type of a code column in the one table and in the published layer. It must contain "TEXT" (SQLite keeps
# the code as text); no code is ever a value.
CODE_SQL_TYPE = "PRIVATE_CODE_TEXT"
STORAGE = "code"
_EXACT = Context(prec=100)
_vault: Any = None


class KeyMissing(RuntimeError):
    """The key that made the codes is gone or another one: only a new Build brings the figures back."""


def use_vault(vault: Any) -> None:
    """The app's key store (the same one that holds its other keys). Tests give one in memory."""
    global _vault
    _vault = vault


def _store() -> Any:
    if _vault is not None:
        return _vault
    from autorag.engine.auth_store import KeyringVault

    return KeyringVault(str(ConfigService().engine_setting("g9_security", "keyring_service")))


def _slot() -> str:
    return str(ConfigService().engine_setting("copy_writer", "private_code_key_slot"))


def key(*, create: bool = False) -> bytes | None:
    store, slot = _store(), _slot()
    held = store.get(slot)
    if held is None:
        if not create:
            return None
        store.set(slot, secrets.token_hex(32))
        held = store.get(slot)
    return bytes.fromhex(held)


def fingerprint(secret: bytes) -> str:
    """Says which key made a copy; it says nothing about the key."""
    return hmac.new(secret, b"which-key", hashlib.sha256).hexdigest()[:16]


def normalised(value: Any) -> str:
    """One spelling for one value, whatever type a table gives it: a whole number 7, 7.0 and the text "7" are one."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        if not number.is_finite():
            return str(number)
        whole = number == number.to_integral_value()
        return format(number.quantize(Decimal(1), context=_EXACT) if whole else number.normalize(_EXACT), "f")
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return unicodedata.normalize("NFC", str(value)).strip()  # identifiers keep their leading zeros and their case


def code(secret: bytes, value: Any) -> str:
    digest = hmac.new(secret, normalised(value).encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
    # "~" keeps a code from ever looking like a number, a date or a known kind of secret
    return "~" + base64.b32encode(digest[:15]).decode("ascii").lower()
