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


def entries(service_prefix: str = SERVICE_PREFIX) -> list[tuple[str, str]]:
    """(service, name) of every stored watermark secret whose service starts with `service_prefix`.

    Read with the same Windows credential API the keyring backend uses (vendored win32ctypes). The backend stores the
    SERVICE as the target name and the secret's name in the user-name field (a second name in the same service moves the
    first one to the target "<name>@<service>"), so both forms are matched."""
    from win32ctypes.pywin32 import pywintypes, win32cred

    try:
        found_all = win32cred.CredEnumerate(None, win32cred.CRED_ENUMERATE_ALL_CREDENTIALS)
    except pywintypes.error:  # nothing stored at all
        return []
    found: set[tuple[str, str]] = set()
    for credential in found_all:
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
