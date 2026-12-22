"""Test helper: watermark secrets live in the OS vault; tests use a unique service name and delete every entry they made.

`isolated()` is the one helper. It sets the service name (environment variable named by the engine setting
refresh_capture.mark_secret_service_env, inherited by child processes), and on exit deletes every entry in that service.
`count(prefix)` counts the entries of all test services (Windows Credential Manager, read with the vendored win32ctypes API).
"""

from __future__ import annotations

import contextlib
import os
import re
import uuid
from collections.abc import Iterator

import keyring

from autorag.engine.config import get_engine_setting

SERVICE_PREFIX = "autorag-test-marks-"
_SERVICE_RE = re.compile(re.escape(SERVICE_PREFIX) + r"[0-9a-f]+")
_NAME_RE = re.compile(r"watermark-[0-9a-f]{16}")


def _env_name() -> str:
    return str(get_engine_setting("refresh_capture", "mark_secret_service_env"))


_NOT_FOUND = 1168  # ERROR_NOT_FOUND: the only error that means "nothing stored"
_FILTERS = (SERVICE_PREFIX + "*", "watermark-*")  # the service as target, and the moved "<name>@<service>" target


def _enumerate(win32cred, pywintypes, target_filter: str) -> list[dict]:
    """One FILTERED enumeration (Flags=0). Never "enumerate all": that would copy every secret of the owner's store."""
    try:
        return list(win32cred.CredEnumerate(target_filter, 0))
    except pywintypes.error as exc:
        if exc.winerror == _NOT_FOUND:
            return []
        raise


def entries(service_prefix: str = SERVICE_PREFIX) -> list[tuple[str, str]]:
    """(service, name) of every stored watermark secret whose service starts with `service_prefix`.

    Read with the same Windows credential API the keyring backend uses (vendored win32ctypes), with filtered calls only.
    The backend stores the SERVICE as the target name and the secret's name in the user-name field (a second name in the
    same service moves the first one to the target "<name>@<service>"), so both forms are matched."""
    from win32ctypes.pywin32 import pywintypes, win32cred

    found: set[tuple[str, str]] = set()
    for target_filter in _FILTERS:
        for credential in _enumerate(win32cred, pywintypes, target_filter):
            service = _SERVICE_RE.search(str(credential.get("TargetName", "")))
            name = str(credential.get("UserName", ""))
            if service and service.group(0).startswith(service_prefix) and _NAME_RE.fullmatch(name):
                found.add((service.group(0), name))
    return sorted(found)


def count(service_prefix: str = SERVICE_PREFIX) -> int:
    return len(entries(service_prefix))


def forget(service: str) -> None:
    """Delete every watermark secret of one test service (children have ended: the parent cleans up)."""
    for found_service, name in entries(service):
        if found_service == service:
            with contextlib.suppress(Exception):
                keyring.delete_password(found_service, name)


@contextlib.contextmanager
def isolated() -> Iterator[str]:
    """A unique test service for the block; every secret made inside it (by this process or a child) is deleted at the end."""
    service = SERVICE_PREFIX + uuid.uuid4().hex[:12]
    previous = os.environ.get(_env_name())
    os.environ[_env_name()] = service
    try:
        yield service
    finally:
        forget(service)
        if previous is None:
            os.environ.pop(_env_name(), None)
        else:
            os.environ[_env_name()] = previous
