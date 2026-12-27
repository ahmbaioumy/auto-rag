"""Static rules for G5 (source scans) and the keyring helper's error handling."""

from __future__ import annotations

from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_THIS = Path(__file__).name


def _sources():
    for path in sorted(_ROOT.rglob("*.py")):
        if path.name == _THIS or "__pycache__" in path.parts:
            continue
        yield path


def test_no_enumerate_all_credentials_call_anywhere() -> None:
    """Enumerating ALL credentials copies every secret of the owner's Windows store into the process: never, tests or product."""
    banned = ("CRED_ENUMERATE_ALL" + "_CREDENTIALS", "CredEnumerate" + "(None")
    hits = [(p.relative_to(_ROOT).as_posix(), b) for p in _sources() for b in banned if b in p.read_text(encoding="utf-8")]
    assert hits == []


def _patched(monkeypatch: pytest.MonkeyPatch, result):
    from win32ctypes.pywin32 import win32cred

    calls: list[tuple] = []

    def fake(target_filter, flags=0):
        calls.append((target_filter, flags))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(win32cred, "CredEnumerate", fake)
    return calls


def test_keyring_helper_enumerates_with_filters_and_flags_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    from autorag.testsupport import mark_keyring

    calls = _patched(monkeypatch, [{"TargetName": mark_keyring.SERVICE_PREFIX + "abc123", "UserName": "watermark-" + "0" * 16}])
    assert mark_keyring.entries() == [(mark_keyring.SERVICE_PREFIX + "abc123", "watermark-" + "0" * 16)]
    assert calls == [(mark_keyring.SERVICE_PREFIX + "*", 0), ("watermark-*", 0)]


def test_keyring_helper_not_found_means_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from win32ctypes.pywin32 import pywintypes

    from autorag.testsupport import mark_keyring

    _patched(monkeypatch, pywintypes.error(1168, "CredEnumerate", "Element not found."))
    assert mark_keyring.entries() == []


def test_keyring_helper_any_other_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    from win32ctypes.pywin32 import pywintypes

    from autorag.testsupport import mark_keyring

    _patched(monkeypatch, pywintypes.error(5, "CredEnumerate", "Access is denied."))
    with pytest.raises(pywintypes.error):
        mark_keyring.entries()


def test_only_the_config_service_writes_the_user_settings_file() -> None:
    """Writers ruling: no production module except config.py names the user settings path or dumps YAML (all writers use save())."""
    offenders = []
    for path in (_ROOT).rglob("*.py"):
        rel = path.relative_to(_ROOT).parts
        if rel[0] in {"tests", "proofs", "testsupport", "__pycache__"} or path.name == "config.py":
            continue
        text = path.read_text(encoding="utf-8")
        if any(token in text for token in ("user_config_path", "yaml.safe_dump(", "yaml.dump(")):
            offenders.append(str(path.relative_to(_ROOT)))
    assert offenders == []
