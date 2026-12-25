"""Shared Windows Job Object assignment with kill-on-close for managed children."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Mapping


class _IoCounters(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64), ("ReadByteCount", ctypes.c_uint64),
                ("WriteByteCount", ctypes.c_uint64), ("OtherByteCount", ctypes.c_uint64)]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_size_t),
                ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimitInformation), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def assign_job_object(proc_handle: int, *, active_process_limit: int, kill_flag: int, active_flag: int,
                      info_class: int, errors: Mapping[str, str]) -> int:
    """Assign a native child to a Job Object; closing the returned handle kills every assigned process."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), errors["create"])
    info = _ExtendedLimitInformation()
    info.BasicLimitInformation.LimitFlags = int(kill_flag) | int(active_flag)
    info.BasicLimitInformation.ActiveProcessLimit = int(active_process_limit)
    if not kernel32.SetInformationJobObject(job, int(info_class), ctypes.byref(info), ctypes.sizeof(info)):
        error = OSError(ctypes.get_last_error(), errors["configure"])
        kernel32.CloseHandle(job)
        raise error
    if not kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(proc_handle)):
        error = OSError(ctypes.get_last_error(), errors["assign"])
        kernel32.CloseHandle(job)
        raise error
    return int(job)


def close_job_object(handle: int | None) -> None:
    if handle and hasattr(ctypes, "windll"):
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))
