"""Absolute paths for native Windows tools (no PATH / current-directory lookup, ever).

Used by test/proof code so a planted sqlcmd.exe / powershell.exe cannot be started
by bare name. Registry access is read-only.
"""

from __future__ import annotations

import ctypes
import os
import uuid
from ctypes import wintypes

_SQL_KEY = r"SOFTWARE\Microsoft\Microsoft SQL Server"


def system_directory() -> str:
    """Windows system directory (e.g. C:\\Windows\\System32) from GetSystemDirectoryW."""
    buf = ctypes.create_unicode_buffer(520)
    n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, 520)
    if n <= 0 or n >= 520:
        raise RuntimeError("GetSystemDirectoryW failed.")
    return buf.value


def powershell_path() -> str:
    path = os.path.join(system_directory(), "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"powershell.exe not found at {path}")
    return path


def powershell_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for child Windows PowerShell 5.1: PSModulePath removed.

    A parent pwsh 7 (CI runner) exports its own PSModulePath; 5.1 then cannot autoload
    Microsoft.PowerShell.Security (Cert: drive, Get-PfxData). Dropping it lets 5.1 rebuild its default.
    """
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    if extra:
        env.update(extra)
    return env


def _known_folder(folder_guid: str) -> str | None:
    class _GUID(ctypes.Structure):
        _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

    u = uuid.UUID(folder_guid)
    guid = _GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    out = ctypes.c_wchar_p()
    func = ctypes.windll.shell32.SHGetKnownFolderPath
    func.argtypes = [ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    func.restype = ctypes.HRESULT
    try:
        func(ctypes.byref(guid), 0, None, ctypes.byref(out))
        return out.value
    except OSError:
        return None
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def _registry_dirs() -> list[str]:
    """Candidate sqlcmd directories from HKLM (read-only), newest SQL version first."""
    import winreg

    dirs: list[str] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _SQL_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except OSError:
        return dirs
    with root:
        versions: list[str] = []
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if name.isdigit():
                versions.append(name)
        for ver in sorted(versions, key=int, reverse=True):
            try:
                with winreg.OpenKey(root, ver + r"\Tools\ClientSetup", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                    for value in ("ODBCToolsPath", "Path"):
                        try:
                            val, _ = winreg.QueryValueEx(k, value)
                        except OSError:
                            continue
                        if isinstance(val, str) and os.path.isabs(val):
                            dirs.append(val)
            except OSError:
                continue
    return dirs


def sqlcmd_candidates() -> list[str]:
    cands = [os.path.join(d, "sqlcmd.exe") for d in _registry_dirs()]
    for guid in ("{905e63b6-c1bf-494e-b29c-65b732d3d21a}", "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}"):  # ProgramFiles, ProgramFilesX86
        pf = _known_folder(guid)
        if pf:
            cands.append(os.path.join(pf, "Microsoft SQL Server", "Client SDK", "ODBC", "170", "Tools", "Binn", "sqlcmd.exe"))
            cands.append(os.path.join(pf, "Microsoft SQL Server", "Client SDK", "ODBC", "180", "Tools", "Binn", "sqlcmd.exe"))
            for ver in ("160", "150", "140", "130", "120", "110", "100"):
                cands.append(os.path.join(pf, "Microsoft SQL Server", ver, "Tools", "Binn", "sqlcmd.exe"))
    return cands


def sqlcmd_path() -> str:
    for cand in sqlcmd_candidates():
        if os.path.isabs(cand) and os.path.isfile(cand):
            return os.path.normpath(cand)
    raise FileNotFoundError("sqlcmd.exe not found in the SQL Server registry tools path or Program Files; no PATH fallback.")
