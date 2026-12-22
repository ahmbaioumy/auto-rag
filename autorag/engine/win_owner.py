"""Owner identity and owner-only file permissions from the Windows process token (WO-G9-SEC, ACCESS_CONTRACT 5.1).

The owner SID always comes from the running process token (standard user, no admin right), never from a caller.
`restrict_to_owner` replaces the file's DACL with one allow entry for that SID and no inheritance;
`read_acl` reads it back so tests and audits can prove it. Other platforms use the numeric user id and file mode.
"""

from __future__ import annotations

import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path
from typing import Any

from autorag.engine.config import ConfigService

_SECTION = "g9_security"
_IS_WINDOWS = os.name == "nt"
_WIN_KEY = "win32"


def _w(svc: ConfigService | None = None) -> dict[str, int]:
    return dict((svc or ConfigService()).engine_setting(_SECTION, _WIN_KEY))


def _sid_to_string(advapi: Any, kernel: Any, sid: Any, cfg: dict[str, int]) -> str:
    out = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error())
    try:
        return str(out.value)
    finally:
        kernel.LocalFree(out)


def _apis() -> tuple[Any, Any]:
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.GetLengthSid.argtypes = [ctypes.c_void_p]
    advapi.GetLengthSid.restype = wintypes.DWORD
    advapi.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    advapi.AddAccessAllowedAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    advapi.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
    ]
    advapi.SetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)
    ]
    return advapi, kernel


def _token_sid_buffer(advapi: Any, kernel: Any, cfg: dict[str, int]) -> Any:
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), cfg["token_query"], ctypes.byref(token)):
        raise OSError(ctypes.get_last_error())
    try:
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, cfg["token_user_class"], None, 0, ctypes.byref(needed))
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, cfg["token_user_class"], buf, needed, ctypes.byref(needed)):
            raise OSError(ctypes.get_last_error())
        return buf
    finally:
        kernel.CloseHandle(token)


def current_owner_sid(config_service: ConfigService | None = None) -> str:
    """SID string of the running user, read from the process token (or the numeric user id off Windows)."""
    if not _IS_WINDOWS:
        return str(os.getuid())  # type: ignore[attr-defined]
    cfg = _w(config_service)
    advapi, kernel = _apis()
    buf = _token_sid_buffer(advapi, kernel, cfg)
    sid_ptr = ctypes.c_void_p.from_buffer(buf).value
    return _sid_to_string(advapi, kernel, sid_ptr, cfg)


def path_owner_sid(path: Path, config_service: ConfigService | None = None) -> str:
    """SID string of a file or folder owner via OWNER_SECURITY_INFORMATION (or numeric uid off Windows)."""
    if not _IS_WINDOWS:
        return str(os.stat(path).st_uid)
    cfg = _w(config_service)
    advapi, kernel = _apis()
    owner_sid = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi.GetNamedSecurityInfoW(
        str(path),
        cfg["se_file_object"],
        cfg["owner_security_information"],
        ctypes.byref(owner_sid),
        None,
        None,
        None,
        ctypes.byref(sd),
    )
    if rc != 0:
        raise OSError(rc, str(path))
    try:
        return _sid_to_string(advapi, kernel, owner_sid.value, cfg)
    finally:
        kernel.LocalFree(sd)


def restrict_to_owner(path: Path, config_service: ConfigService | None = None) -> None:
    """Replace the file DACL with a single allow entry for the owner SID and stop inheritance."""
    if not _IS_WINDOWS:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        return
    cfg = _w(config_service)
    advapi, kernel = _apis()
    buf = _token_sid_buffer(advapi, kernel, cfg)
    sid_ptr = ctypes.c_void_p.from_buffer(buf).value
    sid_len = int(advapi.GetLengthSid(sid_ptr))
    dword = cfg["dword_bytes"]
    size = cfg["acl_header_bytes"] + cfg["ace_header_bytes"] + sid_len
    size += -size % dword
    acl = ctypes.create_string_buffer(size)
    if not advapi.InitializeAcl(acl, size, cfg["acl_revision"]):
        raise OSError(ctypes.get_last_error())
    if not advapi.AddAccessAllowedAce(acl, cfg["acl_revision"], cfg["file_all_access"], sid_ptr):
        raise OSError(ctypes.get_last_error())
    flags = cfg["dacl_information"] | cfg["protected_dacl_information"]
    rc = advapi.SetNamedSecurityInfoW(str(path), cfg["se_file_object"], flags, None, None, acl, None)
    if rc != 0:
        raise OSError(rc, str(path))


def read_acl(path: Path, config_service: ConfigService | None = None) -> dict[str, Any]:
    """Read back the DACL: allowed SIDs, entry count and whether inheritance is blocked."""
    if not _IS_WINDOWS:
        mode = os.stat(path).st_mode
        return {
            "sids": [str(os.getuid())],
            "entries": 1,
            "protected": not (mode & (stat.S_IRWXG | stat.S_IRWXO)),
            "aces": [{"sid": str(os.getuid()), "ace_type": None, "access_mask": None}],
        }  # type: ignore[attr-defined]
    cfg = _w(config_service)
    advapi, kernel = _apis()
    dacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi.GetNamedSecurityInfoW(
        str(path), cfg["se_file_object"], cfg["dacl_information"], None, None, ctypes.byref(dacl), None, ctypes.byref(sd)
    )
    if rc != 0:
        raise OSError(rc, str(path))
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        advapi.GetSecurityDescriptorControl(sd, ctypes.byref(control), ctypes.byref(revision))
        info = (wintypes.DWORD * 3)()
        advapi.GetAclInformation(dacl, info, ctypes.sizeof(info), cfg["acl_size_information_class"])
        sids: list[str] = []
        aces: list[dict[str, Any]] = []
        for index in range(int(info[0])):
            ace = ctypes.c_void_p()
            advapi.GetAce(dacl, index, ctypes.byref(ace))
            ace_type = int(ctypes.c_ubyte.from_address(ace.value).value)
            access_mask = int(wintypes.DWORD.from_address(ace.value + cfg["ace_mask_offset"]).value)
            sid_ptr = ace.value + cfg["ace_sid_offset"]
            sid = _sid_to_string(advapi, kernel, sid_ptr, cfg)
            sids.append(sid)
            aces.append({"sid": sid, "ace_type": ace_type, "access_mask": access_mask})
        return {
            "sids": sids,
            "entries": int(info[0]),
            "protected": bool(control.value & cfg["sd_dacl_protected_flag"]),
            "aces": aces,
        }
    finally:
        kernel.LocalFree(sd)
