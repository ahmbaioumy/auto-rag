"""WO-G6-DOCS S-B1 Step 0 part (e): zero-capability Windows AppContainer worker launcher.

Uses only Python stdlib + ctypes (no new dependencies, no admin rights / OWN-19):
- CreateAppContainerProfile / DeriveAppContainerSidFromAppContainerName / DeleteAppContainerProfile
- SECURITY_CAPABILITIES with CapabilityCount = 0
- PROC_THREAD_ATTRIBUTE_HANDLE_LIST inheriting ONLY the worker's pipe handles
- Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE and configurable ActiveProcessLimit
- Recorded icacls grants (RX runtime/model, R inputs, M own work folder), revoked on teardown
- FAIL CLOSED: raises DocRefusal('MSG-DOC-12') with zero fallback to an unconfined worker.
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from autorag.engine.config import ConfigService
from autorag.engine.doc_ingest import DocRefusal, refuse


_LOG = logging.getLogger(__name__)
_PENDING_CLEANUP_LOCK = threading.Lock()
_PENDING_CLEANUP_FAILURES: list[dict[str, Any]] = []
_LAST_LAUNCH_FAILURE: dict[str, Any] | None = None


def get_last_launch_failure() -> dict[str, Any] | None:
    """Return a copy of the most recent worker launch failure admin record (includes winerror)."""
    with _PENDING_CLEANUP_LOCK:
        return dict(_LAST_LAUNCH_FAILURE) if _LAST_LAUNCH_FAILURE is not None else None


def clear_last_launch_failure() -> None:
    """Clear the recorded most recent worker launch failure."""
    global _LAST_LAUNCH_FAILURE
    with _PENDING_CLEANUP_LOCK:
        _LAST_LAUNCH_FAILURE = None


def _record_launch_failure(
    *,
    error_type: str,
    winerror: int | None,
    detail: str,
    cleanup_issues: list[str],
) -> None:
    global _LAST_LAUNCH_FAILURE
    with _PENDING_CLEANUP_LOCK:
        _LAST_LAUNCH_FAILURE = {
            "error_type": error_type,
            "winerror": winerror,
            "detail": detail,
            "cleanup_issues": list(cleanup_issues),
        }


def get_pending_cleanup_failures() -> list[dict[str, Any]]:
    """Return copies of recorded ACL/profile cleanup failures pending retry."""
    with _PENDING_CLEANUP_LOCK:
        return [
            {k: v for k, v in item.items() if k != "grant"}
            for item in _PENDING_CLEANUP_FAILURES
        ]


def clear_pending_cleanup_failures() -> None:
    """Clear recorded cleanup failures once verified clean."""
    with _PENDING_CLEANUP_LOCK:
        _PENDING_CLEANUP_FAILURES.clear()


def _record_cleanup_failure(
    kind: str,
    target: str,
    detail: str,
    *,
    grant: AclGrant | None = None,
    profile_name: str | None = None,
) -> None:
    with _PENDING_CLEANUP_LOCK:
        entry: dict[str, Any] = {"kind": kind, "target": target, "detail": detail}
        if grant is not None:
            entry["grant"] = grant
        if profile_name is not None:
            entry["profile_name"] = profile_name
        _PENDING_CLEANUP_FAILURES.append(entry)


def _retry_pending_cleanups(
    *,
    icacls_exe: str,
    icacls_timeout: float,
) -> list[dict[str, Any]]:
    """Attempt to clean up all recorded leftover grants/profiles before a new launch.

    Returns the entries that still failed after retry (and keeps them recorded).
    """
    with _PENDING_CLEANUP_LOCK:
        snapshot = list(_PENDING_CLEANUP_FAILURES)
        _PENDING_CLEANUP_FAILURES.clear()

    still_failed: list[dict[str, Any]] = []
    for item in snapshot:
        kind = str(item.get("kind", ""))
        target = str(item.get("target", ""))
        grant: AclGrant | None = item.get("grant")
        profile_name: str | None = item.get("profile_name")
        try:
            if kind in ("revoke", "remaining_sid", "acl_check") and grant is not None:
                ok = _revoke_acl(grant, icacls_exe=icacls_exe, timeout_sec=icacls_timeout)
                rem = has_sid_in_acl(
                    grant.path, grant.sid_str, icacls_exe=icacls_exe, recursive=grant.is_dir
                )
                if not ok or rem:
                    still_failed.append({**item, "detail": f"retry_failed ok={ok} rem={rem}"})
            elif kind == "profile_delete" and profile_name:
                hr = _delete_profile(profile_name)
                if hr != 0:
                    still_failed.append({**item, "detail": f"retry_hresult={hr}"})
            else:
                still_failed.append(item)
        except Exception as exc:
            still_failed.append({**item, "detail": f"retry_exc={type(exc).__name__}: {exc}"})

    with _PENDING_CLEANUP_LOCK:
        _PENDING_CLEANUP_FAILURES.extend(still_failed)
    return [
        {k: v for k, v in item.items() if k != "grant"}
        for item in still_failed
    ]


def _revoke_grants_best_effort(
    grants: Sequence[AclGrant],
    sid_str: str,
    *,
    icacls_exe: str,
    icacls_timeout: float,
    check_remaining: bool,
) -> tuple[int, list[str], list[dict[str, str]]]:
    """Revoke every grant independently so one failure/timeout never skips the rest."""
    revoked = 0
    remaining: list[str] = []
    errors: list[dict[str, str]] = []
    for grant in reversed(grants):
        try:
            if _revoke_acl(grant, icacls_exe=icacls_exe, timeout_sec=icacls_timeout):
                revoked += 1
            else:
                msg = f"revoke_rc_nonzero:{grant.path}"
                errors.append({"kind": "revoke", "target": str(grant.path), "detail": msg})
                _record_cleanup_failure("revoke", str(grant.path), msg, grant=grant)
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            errors.append({"kind": "revoke", "target": str(grant.path), "detail": msg})
            _record_cleanup_failure("revoke", str(grant.path), msg, grant=grant)
        if check_remaining:
            try:
                if has_sid_in_acl(
                    grant.path, sid_str, icacls_exe=icacls_exe, recursive=grant.is_dir
                ):
                    remaining.append(str(grant.path))
                    _record_cleanup_failure("remaining_sid", str(grant.path), sid_str, grant=grant)
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"
                errors.append({"kind": "acl_check", "target": str(grant.path), "detail": msg})
                _record_cleanup_failure("acl_check", str(grant.path), msg, grant=grant)
    return revoked, remaining, errors


def _delete_profile_safe(profile_name: str) -> tuple[int, list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    try:
        hr = _delete_profile(profile_name)
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        errors.append({"kind": "profile_delete", "target": profile_name, "detail": msg})
        _record_cleanup_failure("profile_delete", profile_name, msg, profile_name=profile_name)
        return -1, errors
    if hr != 0:
        msg = f"hresult={hr}"
        errors.append({"kind": "profile_delete", "target": profile_name, "detail": msg})
        _record_cleanup_failure("profile_delete", profile_name, msg, profile_name=profile_name)
    return hr, errors


_ADMIN_DOC_WORKER_KEYS: frozenset[str] = frozenset(
    {
        "active_process_limit",
        "wait_poll_sec",
        "teardown_wait_sec",
        "pipe_buffer_bytes",
        "icacls_timeout_sec",
    }
)


def _setting(svc: ConfigService, key: str, *, cfg: Any | None = None) -> Any:
    if key in _ADMIN_DOC_WORKER_KEYS:
        loaded = cfg if cfg is not None else svc.load()
        return loaded.get(f"doc_worker.{key}")
    return svc.engine_setting("appcontainer_worker", key)


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.c_void_p),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    ]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", _STARTUPINFOW),
        ("lpAttributeList", ctypes.c_void_p),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


@dataclass(frozen=True)
class AclGrant:
    """Recorded NTFS ACE grant applied for an AppContainer SID."""

    path: Path
    sid_str: str
    rights: str
    is_dir: bool


def _build_security_capabilities(sid_ptr: int | ctypes.c_void_p) -> _SECURITY_CAPABILITIES:
    """Zero-capability SECURITY_CAPABILITIES structure."""
    return _SECURITY_CAPABILITIES(
        AppContainerSid=sid_ptr,
        Capabilities=None,
        CapabilityCount=0,
        Reserved=0,
    )


def _err(svc: ConfigService, key: str) -> str:
    return str(_setting(svc, "errors")[key])


def _sid_to_string(sid_ptr: ctypes.c_void_p, svc: ConfigService) -> str:
    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32
    str_ptr = wintypes.LPWSTR()
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(str_ptr)):
        raise OSError(ctypes.get_last_error(), _err(svc, "sid_to_string"))
    try:
        return str(str_ptr.value)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(str_ptr)


def _create_or_derive_profile(
    profile_name: str,
    display_name: str,
    description: str,
    already_exists_hr: int,
    svc: ConfigService,
) -> tuple[ctypes.c_void_p, str]:
    userenv = ctypes.windll.userenv
    sid_ptr = ctypes.c_void_p()
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    hr = int(
        userenv.CreateAppContainerProfile(
            profile_name, display_name, description, None, 0, ctypes.byref(sid_ptr)
        )
    )
    if hr == already_exists_hr:
        userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
        hr2 = int(userenv.DeriveAppContainerSidFromAppContainerName(profile_name, ctypes.byref(sid_ptr)))
        if hr2 != 0:
            raise OSError(hr2, _err(svc, "derive_sid"))
    elif hr != 0:
        raise OSError(hr, _err(svc, "create_profile"))
    return sid_ptr, _sid_to_string(sid_ptr, svc)


def _delete_profile(profile_name: str) -> int:
    userenv = ctypes.windll.userenv
    userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    userenv.DeleteAppContainerProfile.restype = ctypes.c_long
    return int(userenv.DeleteAppContainerProfile(profile_name))


def _free_sid(sid_ptr: ctypes.c_void_p | None) -> None:
    if sid_ptr:
        ctypes.windll.advapi32.FreeSid.argtypes = [ctypes.c_void_p]
        ctypes.windll.advapi32.FreeSid(sid_ptr)


def _grant_acl(
    path: Path,
    sid_str: str,
    *,
    dir_rights: str,
    file_rights: str,
    icacls_exe: str,
    timeout_sec: float,
    grant_err: str,
) -> AclGrant:
    is_dir = path.is_dir()
    rights = dir_rights if is_dir else file_rights
    cmd = [icacls_exe, str(path), "/grant", f"*{sid_str}:{rights}"]
    if is_dir:
        cmd.append("/T")
    cmd.append("/Q")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    if proc.returncode != 0:
        raise OSError(proc.returncode, (proc.stderr or proc.stdout).strip() or grant_err)
    return AclGrant(path=path, sid_str=sid_str, rights=rights, is_dir=is_dir)


def _revoke_acl(grant: AclGrant, *, icacls_exe: str, timeout_sec: float) -> bool:
    cmd = [icacls_exe, str(grant.path), "/remove", f"*{grant.sid_str}"]
    if grant.is_dir:
        cmd.append("/T")
    cmd.append("/Q")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    return proc.returncode == 0


def has_sid_in_acl(
    path: Path,
    sid_str: str,
    *,
    icacls_exe: str = "icacls",
    recursive: bool = False,
) -> bool:
    """Return True if ``sid_str`` appears in ``icacls <path>`` (or descendants when ``recursive=True``)."""
    if not path.exists():
        return False
    cmd = [icacls_exe, str(path)]
    if recursive and path.is_dir():
        cmd.append("/T")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return sid_str.lower() in (proc.stdout + proc.stderr).lower()


def _create_inheritable_pipe(buf_bytes: int, inherit_flag: int, pipe_err: str) -> tuple[int, int]:
    """Return (read_handle, write_handle); both initially inheritable."""
    kernel32 = ctypes.windll.kernel32
    sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
    h_read = wintypes.HANDLE()
    h_write = wintypes.HANDLE()
    ok = kernel32.CreatePipe(ctypes.byref(h_read), ctypes.byref(h_write), ctypes.byref(sa), buf_bytes)
    if not ok:
        raise OSError(ctypes.get_last_error(), pipe_err)
    return int(h_read.value), int(h_write.value)


def _set_non_inheritable(handle: int, inherit_flag: int, err_msg: str) -> None:
    kernel32 = ctypes.windll.kernel32
    if not kernel32.SetHandleInformation(wintypes.HANDLE(handle), inherit_flag, 0):
        raise OSError(ctypes.get_last_error(), err_msg)


def _close_handle(handle: int | None) -> None:
    if handle:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


def _assign_job(
    proc_handle: int,
    *,
    active_process_limit: int,
    kill_flag: int,
    active_flag: int,
    info_class: int,
    svc: ConfigService,
) -> int:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), _err(svc, "create_job"))
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = kill_flag | active_flag
    info.BasicLimitInformation.ActiveProcessLimit = active_process_limit
    ok = kernel32.SetInformationJobObject(
        job,
        info_class,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        _close_handle(int(job))
        raise OSError(ctypes.get_last_error(), _err(svc, "set_job_info"))
    if not kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(proc_handle)):
        _close_handle(int(job))
        raise OSError(ctypes.get_last_error(), _err(svc, "assign_job"))
    return int(job)


def _write_all(handle: int, data: bytes, err_msg: str) -> None:
    kernel32 = ctypes.windll.kernel32
    written = wintypes.DWORD(0)
    view = memoryview(data)
    offset = 0
    while offset < len(data):
        chunk = bytes(view[offset:])
        ok = kernel32.WriteFile(
            wintypes.HANDLE(handle), chunk, len(chunk), ctypes.byref(written), None
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), err_msg)
        offset += int(written.value)


def _read_available(handle: int, chunk_bytes: int) -> bytes:
    kernel32 = ctypes.windll.kernel32
    avail = wintypes.DWORD(0)
    if not kernel32.PeekNamedPipe(
        wintypes.HANDLE(handle), None, 0, None, ctypes.byref(avail), None
    ):
        return b""
    if avail.value == 0:
        return b""
    to_read = min(int(avail.value), chunk_bytes)
    buf = ctypes.create_string_buffer(to_read)
    read_n = wintypes.DWORD(0)
    if not kernel32.ReadFile(wintypes.HANDLE(handle), buf, to_read, ctypes.byref(read_n), None):
        return b""
    return buf.raw[: int(read_n.value)]


def _quote_cmd(exe: Path, args: Sequence[str]) -> str:
    return subprocess.list2cmdline([str(exe), *args])


def _build_child_env(
    env: dict[str, str] | None,
    *,
    svc: ConfigService | None = None,
) -> dict[str, str]:
    """Filter caller/current env through the configured allow-list and force PYTHONNOUSERSITE=1."""
    cfg = svc or ConfigService()
    allow = {str(name).upper() for name in _setting(cfg, "child_env_allowlist")}
    source = os.environ if env is None else env
    by_upper: dict[str, tuple[str, str]] = {}
    for key, value in source.items():
        uk = key.upper()
        if uk in allow and uk != "PYTHONNOUSERSITE":
            by_upper[uk] = (key, value)
    by_upper["PYTHONNOUSERSITE"] = ("PYTHONNOUSERSITE", "1")
    return {by_upper[uk][0]: by_upper[uk][1] for uk in sorted(by_upper)}


def _format_env_block(env: dict[str, str]) -> str:
    """Format an environment dict into a sorted, NUL-separated, double-NUL-terminated block."""
    if not env:
        return "\0\0"
    by_upper: dict[str, tuple[str, str]] = {}
    for key, value in env.items():
        by_upper[key.upper()] = (key, value)
    return "".join(f"{by_upper[uk][0]}={by_upper[uk][1]}\0" for uk in sorted(by_upper)) + "\0"


class AppContainerWorker:
    """Running zero-capability AppContainer worker connected over anonymous pipes."""

    def __init__(
        self,
        *,
        profile_name: str,
        sid_str: str,
        sid_ptr: ctypes.c_void_p | None,
        proc_handle: int,
        thread_handle: int,
        job_handle: int,
        pid: int,
        stdin_write: int,
        stdout_read: int,
        grants: list[AclGrant],
        svc: ConfigService,
    ) -> None:
        self.profile_name = profile_name
        self.sid_str = sid_str
        self._sid_ptr = sid_ptr
        self._proc_handle = proc_handle
        self._thread_handle = thread_handle
        self._job_handle = job_handle
        self.pid = pid
        self._stdin_write: int | None = stdin_write
        self._stdout_read: int | None = stdout_read
        self._read_buf = bytearray()
        self.grants = list(grants)
        self._svc = svc
        self._torn_down = False
        self._lock = threading.Lock()

    def write_line(self, text: str) -> None:
        if self._stdin_write is None:
            raise OSError(_err(self._svc, "stdin_closed"))
        payload = (text if text.endswith("\n") else text + "\n").encode("utf-8")
        _write_all(self._stdin_write, payload, _err(self._svc, "write_file"))

    def read_line(self, *, timeout_sec: float) -> str:
        if self._stdout_read is None:
            raise OSError(_err(self._svc, "stdout_closed"))
        chunk_bytes = int(_setting(self._svc, "win32_read_chunk_bytes"))
        sleep_sec = float(_setting(self._svc, "wait_poll_sec"))
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            nl = self._read_buf.find(b"\n")
            if nl >= 0:
                line = bytes(self._read_buf[:nl]).decode("utf-8", errors="replace").rstrip("\r")
                del self._read_buf[: nl + 1]
                return line
            chunk = _read_available(self._stdout_read, chunk_bytes)
            if chunk:
                self._read_buf.extend(chunk)
            else:
                time.sleep(sleep_sec)
        raise TimeoutError(_err(self._svc, "read_timeout"))

    def wait(self, *, timeout_sec: float) -> int:
        kernel32 = ctypes.windll.kernel32
        ms = int(timeout_sec * float(_setting(self._svc, "win32_generic_timeout_ms")))
        kernel32.WaitForSingleObject(wintypes.HANDLE(self._proc_handle), ms)
        code = wintypes.DWORD(0)
        kernel32.GetExitCodeProcess(wintypes.HANDLE(self._proc_handle), ctypes.byref(code))
        return int(code.value)

    def teardown(self) -> dict[str, Any]:
        with self._lock:
            if self._torn_down:
                return {"already_torn_down": True}

        kernel32 = ctypes.windll.kernel32
        still_active = int(_setting(self._svc, "win32_still_active"))
        term_code = int(_setting(self._svc, "win32_terminate_exit_code"))
        wait_ms = int(
            float(_setting(self._svc, "teardown_wait_sec"))
            * float(_setting(self._svc, "win32_generic_timeout_ms"))
        )
        code = wintypes.DWORD(0)
        if self._proc_handle:
            kernel32.GetExitCodeProcess(wintypes.HANDLE(self._proc_handle), ctypes.byref(code))
            if int(code.value) == still_active:
                kernel32.TerminateProcess(wintypes.HANDLE(self._proc_handle), term_code)
                kernel32.WaitForSingleObject(wintypes.HANDLE(self._proc_handle), wait_ms)
                kernel32.GetExitCodeProcess(wintypes.HANDLE(self._proc_handle), ctypes.byref(code))

        _close_handle(self._stdin_write)
        self._stdin_write = None
        _close_handle(self._stdout_read)
        self._stdout_read = None
        _close_handle(self._thread_handle)
        self._thread_handle = 0
        _close_handle(self._job_handle)
        self._job_handle = 0
        _close_handle(self._proc_handle)
        self._proc_handle = 0

        icacls_exe = str(_setting(self._svc, "icacls_exe"))
        icacls_timeout = float(_setting(self._svc, "icacls_timeout_sec"))
        revoked, remaining, cleanup_errors = _revoke_grants_best_effort(
            self.grants,
            self.sid_str,
            icacls_exe=icacls_exe,
            icacls_timeout=icacls_timeout,
            check_remaining=True,
        )

        hr, prof_errors = _delete_profile_safe(self.profile_name)
        cleanup_errors.extend(prof_errors)
        _free_sid(self._sid_ptr)
        self._sid_ptr = None

        clean = not remaining and not cleanup_errors and hr == 0
        with self._lock:
            if clean:
                self._torn_down = True

        return {
            "exit_code": int(code.value),
            "grants_total": len(self.grants),
            "grants_revoked": revoked,
            "remaining_acl_sids": remaining,
            "cleanup_errors": cleanup_errors,
            "relaunch_blocked": bool(get_pending_cleanup_failures()),
            "profile_name": self.profile_name,
            "sid_str": self.sid_str,
            "profile_delete_hresult": hr,
        }


def launch_worker(
    *,
    executable: Path,
    args: Sequence[str],
    runtime_dirs: Sequence[Path],
    model_dirs: Sequence[Path],
    input_dirs: Sequence[Path],
    work_dir: Path,
    env: dict[str, str] | None = None,
    active_process_limit: int | None = None,
    profile_name: str | None = None,
    svc: ConfigService | None = None,
) -> AppContainerWorker:
    """Launch a worker inside a zero-capability AppContainer with pipes and a Job Object.

    FAIL CLOSED: raises ``DocRefusal('MSG-DOC-12')`` on any failure; never falls back.
    """
    svc = svc or ConfigService()
    if os.name != "nt":
        refuse(svc, "MSG-DOC-12", reason=_err(svc, "unsupported_os"))
    cfg = svc.load()
    icacls_exe = str(_setting(svc, "icacls_exe"))
    icacls_timeout = float(_setting(svc, "icacls_timeout_sec", cfg=cfg))
    # Attempt to clean up any recorded leftovers before starting a new worker; block only if retry fails.
    if get_pending_cleanup_failures():
        still_pending = _retry_pending_cleanups(icacls_exe=icacls_exe, icacls_timeout=icacls_timeout)
        if still_pending:
            targets = ",".join(str(item["target"]) for item in still_pending)
            refuse(svc, "MSG-DOC-12", reason=f"pending_cleanup_failures:{targets}")

    prof = profile_name or f"{_setting(svc, 'profile_prefix')}{uuid.uuid4().hex}"
    display_name = str(_setting(svc, "display_name"))
    description = str(_setting(svc, "description"))
    log_launch_failed = str(_setting(svc, "log_launch_failed"))  # read before launching: logging a failure cannot fail
    already_exists_hr = int(_setting(svc, "win32_hresult_already_exists"))
    buf_bytes = int(_setting(svc, "pipe_buffer_bytes", cfg=cfg))
    inherit_flag = int(_setting(svc, "win32_handle_flag_inherit"))
    attr_count = int(_setting(svc, "win32_attribute_count"))
    proc_limit = (
        int(active_process_limit)
        if active_process_limit is not None
        else int(_setting(svc, "active_process_limit", cfg=cfg))
    )

    sid_ptr: ctypes.c_void_p | None = None
    sid_str = ""
    grants: list[AclGrant] = []
    stdin_r = stdin_w = stdout_r = stdout_w = 0
    proc_handle = thread_handle = job_handle = 0
    attr_buf = None
    attr_initialized = False
    profile_created = False

    def _cleanup_partial() -> list[str]:
        cleanup_issues: list[str] = []
        _close_handle(stdin_r)
        _close_handle(stdin_w)
        _close_handle(stdout_r)
        _close_handle(stdout_w)
        if proc_handle:
            ctypes.windll.kernel32.TerminateProcess(
                wintypes.HANDLE(proc_handle),
                int(_setting(svc, "win32_terminate_exit_code")),
            )
        _close_handle(thread_handle)
        _close_handle(job_handle)
        _close_handle(proc_handle)
        if attr_initialized and attr_buf is not None:
            ctypes.windll.kernel32.DeleteProcThreadAttributeList(attr_buf)
        _rev, rem, rev_errors = _revoke_grants_best_effort(
            grants,
            sid_str,
            icacls_exe=icacls_exe,
            icacls_timeout=icacls_timeout,
            check_remaining=False,
        )
        cleanup_issues.extend(rem)
        cleanup_issues.extend(e["target"] for e in rev_errors)
        if profile_created:
            _hr, prof_errors = _delete_profile_safe(prof)
            cleanup_issues.extend(e["target"] for e in prof_errors)
        _free_sid(sid_ptr)
        return cleanup_issues

    try:
        sid_ptr, sid_str = _create_or_derive_profile(
            prof, display_name, description, already_exists_hr, svc
        )
        profile_created = True

        dir_rx, file_rx = str(_setting(svc, "dir_grant_rx")), str(_setting(svc, "file_grant_rx"))
        dir_r, file_r = str(_setting(svc, "dir_grant_r")), str(_setting(svc, "file_grant_r"))
        dir_m, file_m = str(_setting(svc, "dir_grant_m")), str(_setting(svc, "file_grant_m"))
        grant_err = _err(svc, "icacls_grant")

        def _record_and_grant(target: Path, dir_rights: str, file_rights: str) -> None:
            # Record BEFORE calling icacls so a mid-tree /T failure is always rolled back.
            is_dir = target.is_dir()
            rights = dir_rights if is_dir else file_rights
            grants.append(AclGrant(path=target, sid_str=sid_str, rights=rights, is_dir=is_dir))
            _grant_acl(
                target,
                sid_str,
                dir_rights=dir_rights,
                file_rights=file_rights,
                icacls_exe=icacls_exe,
                timeout_sec=icacls_timeout,
                grant_err=grant_err,
            )

        for target in (*runtime_dirs, *model_dirs):
            _record_and_grant(Path(target), dir_rx, file_rx)
        for target in input_dirs:
            _record_and_grant(Path(target), dir_r, file_r)
        _record_and_grant(Path(work_dir), dir_m, file_m)

        pipe_err = _err(svc, "create_pipe")
        handle_err = _err(svc, "set_handle_info")
        stdin_r, stdin_w = _create_inheritable_pipe(buf_bytes, inherit_flag, pipe_err)
        stdout_r, stdout_w = _create_inheritable_pipe(buf_bytes, inherit_flag, pipe_err)
        _set_non_inheritable(stdin_w, inherit_flag, handle_err)
        _set_non_inheritable(stdout_r, inherit_flag, handle_err)

        kernel32 = ctypes.windll.kernel32
        attr_size = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList(None, attr_count, 0, ctypes.byref(attr_size))
        attr_buf = ctypes.create_string_buffer(attr_size.value)
        if not kernel32.InitializeProcThreadAttributeList(
            attr_buf, attr_count, 0, ctypes.byref(attr_size)
        ):
            raise OSError(ctypes.get_last_error(), _err(svc, "init_attr_list"))
        attr_initialized = True

        sec_caps = _build_security_capabilities(sid_ptr)
        if not kernel32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            int(_setting(svc, "win32_proc_thread_attr_security_capabilities")),
            ctypes.byref(sec_caps),
            ctypes.sizeof(sec_caps),
            None,
            None,
        ):
            raise OSError(ctypes.get_last_error(), _err(svc, "update_attr_sec_caps"))

        handle_arr = (wintypes.HANDLE * 2)(wintypes.HANDLE(stdin_r), wintypes.HANDLE(stdout_w))
        if not kernel32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            int(_setting(svc, "win32_proc_thread_attr_handle_list")),
            handle_arr,
            ctypes.sizeof(handle_arr),
            None,
            None,
        ):
            raise OSError(ctypes.get_last_error(), _err(svc, "update_attr_handles"))

        siex = _STARTUPINFOEXW()
        siex.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        siex.StartupInfo.dwFlags = int(_setting(svc, "win32_startf_usestdhandles"))
        siex.StartupInfo.hStdInput = wintypes.HANDLE(stdin_r)
        siex.StartupInfo.hStdOutput = wintypes.HANDLE(stdout_w)
        siex.StartupInfo.hStdError = wintypes.HANDLE(stdout_w)
        siex.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)

        pi = _PROCESS_INFORMATION()
        cmd_line = _quote_cmd(Path(executable), args)
        flags = (
            int(_setting(svc, "win32_ext_startupinfo_present"))
            | int(_setting(svc, "win32_create_suspended"))
            | int(_setting(svc, "win32_create_no_window"))
            | int(_setting(svc, "win32_create_unicode_env"))
        )
        child_env = _build_child_env(env, svc=svc)
        env_block = _format_env_block(child_env)
        env_buf = ctypes.create_unicode_buffer(env_block, len(env_block))

        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW),
            ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        kernel32.GetLastError.restype = wintypes.DWORD
        ok = kernel32.CreateProcessW(
            str(executable),
            ctypes.create_unicode_buffer(cmd_line),
            None,
            None,
            True,
            flags,
            env_buf,
            str(work_dir),
            ctypes.byref(siex),
            ctypes.byref(pi),
        )
        if not ok:
            winerr = int(kernel32.GetLastError())
            raise OSError(winerr, _err(svc, "create_process"), None, winerr)

        proc_handle = int(pi.hProcess)
        thread_handle = int(pi.hThread)
        pid = int(pi.dwProcessId)

        kernel32.DeleteProcThreadAttributeList(attr_buf)
        attr_initialized = False

        _close_handle(stdin_r)
        stdin_r = 0
        _close_handle(stdout_w)
        stdout_w = 0

        job_handle = _assign_job(
            proc_handle,
            active_process_limit=proc_limit,
            kill_flag=int(_setting(svc, "win32_job_limit_kill_on_close")),
            active_flag=int(_setting(svc, "win32_job_limit_active_process")),
            info_class=int(_setting(svc, "win32_job_ext_limit_info_class")),
            svc=svc,
        )

        if kernel32.ResumeThread(wintypes.HANDLE(thread_handle)) == int(_setting(svc, "win32_resume_failed")):
            raise OSError(ctypes.get_last_error(), _err(svc, "resume_thread"))

        return AppContainerWorker(
            profile_name=prof,
            sid_str=sid_str,
            sid_ptr=sid_ptr,
            proc_handle=proc_handle,
            thread_handle=thread_handle,
            job_handle=job_handle,
            pid=pid,
            stdin_write=stdin_w,
            stdout_read=stdout_r,
            grants=grants,
            svc=svc,
        )
    except DocRefusal:
        _cleanup_partial()
        raise
    except Exception as exc:
        issues = _cleanup_partial()
        raw_winerr = getattr(exc, "winerror", None)
        winerror = int(raw_winerr) if raw_winerr is not None else (
            int(exc.errno) if isinstance(exc, OSError) and exc.errno is not None else None
        )
        detail = f"{type(exc).__name__}: {exc}"
        if winerror is not None:
            detail = f"{detail} (winerror={winerror})"
        if issues:
            detail = f"{detail}; cleanup={','.join(issues)}"
        _record_launch_failure(
            error_type=type(exc).__name__,
            winerror=winerror,
            detail=detail,
            cleanup_issues=issues,
        )
        _LOG.error(log_launch_failed, winerror, detail)
        # Keep numeric winerror out of user-facing MSG-DOC-12 text.
        if winerror is not None and isinstance(exc, OSError) and exc.strerror:
            user_reason = str(exc.strerror)
        else:
            user_reason = f"{type(exc).__name__}: {exc}"
        if issues:
            user_reason = f"{user_reason}; cleanup={','.join(issues)}"
        refuse(svc, "MSG-DOC-12", reason=user_reason)


__all__ = [
    "AclGrant",
    "AppContainerWorker",
    "clear_last_launch_failure",
    "clear_pending_cleanup_failures",
    "get_last_launch_failure",
    "get_pending_cleanup_failures",
    "has_sid_in_acl",
    "launch_worker",
]
