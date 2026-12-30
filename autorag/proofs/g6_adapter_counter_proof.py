"""WO-G6-DOCS S-B1 Step 0 part (g): adapter counter proof (GetIfEntry2 + transport stats).

Reads the physical adapter's outgoing counters (OutUcastPkts, OutOctets, OutNUcastPkts)
and secondary transport counters (GetUdpStatisticsEx, GetIcmpStatisticsEx, GetTcpStatisticsEx)
before and after sending ~2,000 dummy packets to:
  1. 203.0.113.1 (TEST-NET-3, no real host; routed via default gateway)
  2. an unused address in the local subnet (e.g. 172.22.254.253; notes ARP behavior)
Runs background noise baseline, OUTSIDE positive control, and INSIDE zero-cap AppContainer
(3 runs each). Standard user only (OWN-19).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import socket
import struct
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from autorag.engine import appcontainer_worker as acw
from autorag.engine.config import ConfigService

_MAX_IF_DESCR = 256
_MAX_PHYS_ADDR = 32
_IF_TYPE_LOOPBACK = 24
_AF_INET = 2
_DEFAULT_PACKET_COUNT = 2000
_DEFAULT_PAYLOAD_BYTES = 64
_DEFAULT_RUNS = 3


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wintypes.DWORD),
        ("InterfaceGuid", _GUID),
        ("Alias", wintypes.WCHAR * (_MAX_IF_DESCR + 1)),
        ("Description", wintypes.WCHAR * (_MAX_IF_DESCR + 1)),
        ("PhysicalAddressLength", wintypes.DWORD),
        ("PhysicalAddress", ctypes.c_ubyte * _MAX_PHYS_ADDR),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * _MAX_PHYS_ADDR),
        ("Mtu", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TunnelType", ctypes.c_int),
        ("MediaType", ctypes.c_int),
        ("PhysicalMediumType", ctypes.c_int),
        ("AccessType", ctypes.c_int),
        ("DirectionType", ctypes.c_int),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_int),
        ("AdminStatus", ctypes.c_int),
        ("MediaConnectState", ctypes.c_int),
        ("NetworkGuid", _GUID),
        ("ConnectionType", ctypes.c_int),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64),
        ("InUcastPkts", ctypes.c_uint64),
        ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64),
        ("InErrors", ctypes.c_uint64),
        ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64),
        ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64),
        ("OutOctets", ctypes.c_uint64),
        ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64),
        ("OutDiscards", ctypes.c_uint64),
        ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64),
        ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64),
        ("OutQLen", ctypes.c_uint64),
    ]


class _MIB_UDPSTATS(ctypes.Structure):
    _fields_ = [
        ("dwInDatagrams", wintypes.DWORD),
        ("dwNoPorts", wintypes.DWORD),
        ("dwInErrors", wintypes.DWORD),
        ("dwOutDatagrams", wintypes.DWORD),
        ("dwNumAddrs", wintypes.DWORD),
    ]


class _MIB_TCPSTATS(ctypes.Structure):
    _fields_ = [
        ("dwRtoAlgorithm", wintypes.DWORD),
        ("dwRtoMin", wintypes.DWORD),
        ("dwRtoMax", wintypes.DWORD),
        ("dwMaxConn", wintypes.DWORD),
        ("dwActiveOpens", wintypes.DWORD),
        ("dwPassiveOpens", wintypes.DWORD),
        ("dwAttemptFails", wintypes.DWORD),
        ("dwEstabResets", wintypes.DWORD),
        ("dwCurrEstab", wintypes.DWORD),
        ("dwInSegs", wintypes.DWORD),
        ("dwOutSegs", wintypes.DWORD),
        ("dwRetransSegs", wintypes.DWORD),
        ("dwInErrs", wintypes.DWORD),
        ("dwOutRsts", wintypes.DWORD),
        ("dwNumConns", wintypes.DWORD),
    ]


class _MIBICMPSTATS(ctypes.Structure):
    _fields_ = [
        ("dwMsgs", wintypes.DWORD),
        ("dwErrors", wintypes.DWORD),
        ("dwDestUnreachs", wintypes.DWORD),
        ("dwTimeExcds", wintypes.DWORD),
        ("dwParmProbs", wintypes.DWORD),
        ("dwSrcQuenchs", wintypes.DWORD),
        ("dwRedirects", wintypes.DWORD),
        ("dwEchos", wintypes.DWORD),
        ("dwEchoReps", wintypes.DWORD),
        ("dwTimestamps", wintypes.DWORD),
        ("dwTimestampReps", wintypes.DWORD),
        ("dwAddrMasks", wintypes.DWORD),
        ("dwAddrMaskReps", wintypes.DWORD),
    ]


class _MIBICMPINFO(ctypes.Structure):
    _fields_ = [
        ("icmpInStats", _MIBICMPSTATS),
        ("icmpOutStats", _MIBICMPSTATS),
    ]


class _MIB_ICMP(ctypes.Structure):
    _fields_ = [("stats", _MIBICMPINFO)]


def internet_checksum(data: bytes) -> int:
    """Compute RFC 1071 one's complement checksum."""
    if len(data) % 2 == 1:
        data += b"\x00"
    total = 0
    for i in range(0, len(data), 2):
        total += (data[i] << 8) + data[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def build_icmp_echo_packet(*, ident: int, seq: int, payload: bytes) -> bytes:
    """Build a minimal ICMP Echo Request (type=8, code=0) with valid checksum."""
    header = struct.pack("!BBHHH", 8, 0, 0, ident & 0xFFFF, seq & 0xFFFF)
    chk = internet_checksum(header + payload)
    header = struct.pack("!BBHHH", 8, 0, chk, ident & 0xFFFF, seq & 0xFFFF)
    return header + payload


def counter_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {k: int(after.get(k, 0)) - int(before.get(k, 0)) for k in before}


class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", wintypes.WORD),
        ("sin_port", wintypes.WORD),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_ubyte * 8),
    ]


def find_active_adapter_index(target_ip: str = "203.0.113.1") -> int:
    """Return the InterfaceIndex used by Windows routing for ``target_ip`` via GetBestInterfaceEx."""
    iphlpapi = ctypes.windll.iphlpapi
    sa = _SOCKADDR_IN()
    sa.sin_family = _AF_INET
    addr_bytes = socket.inet_aton(target_ip)
    for i in range(4):
        sa.sin_addr[i] = addr_bytes[i]
    best_idx = wintypes.DWORD(0)
    ret = iphlpapi.GetBestInterfaceEx(ctypes.byref(sa), ctypes.byref(best_idx))
    if ret != 0:
        raise OSError(ret, f"GetBestInterfaceEx failed for {target_ip}")
    return int(best_idx.value)


def list_all_adapter_indices() -> list[int]:
    """Enumerate all InterfaceIndex values visible to GetIfEntry2 (standard user)."""
    iphlpapi = ctypes.windll.iphlpapi
    count = wintypes.DWORD(0)
    iphlpapi.GetNumberOfInterfaces(ctypes.byref(count))
    # Probe InterfaceIndex 1..max(64, count*4) via GetIfEntry2 (returns 0 only for valid entries).
    indices: list[int] = []
    limit = max(64, int(count.value) * 4)
    for idx in range(1, limit + 1):
        row = _MIB_IF_ROW2()
        row.InterfaceIndex = idx
        if iphlpapi.GetIfEntry2(ctypes.byref(row)) == 0:
            indices.append(idx)
    return indices


def read_all_adapters_counters(indices: list[int]) -> dict[str, dict[str, Any]]:
    return {str(idx): read_adapter_counters(idx) for idx in indices}


def _safe_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, Any]:
    deltas: dict[str, int] = {}
    wrapped: list[str] = []
    for k, b_val in before.items():
        a_val = int(after.get(k, 0))
        b_int = int(b_val)
        if a_val < b_int:
            wrapped.append(k)
        deltas[k] = a_val - b_int
    return {"delta": deltas, "wrap_or_reset": bool(wrapped), "wrapped_fields": wrapped}


def read_adapter_counters(if_index: int) -> dict[str, Any]:
    """Read GetIfEntry2 outgoing counters for the given interface index."""
    iphlpapi = ctypes.windll.iphlpapi
    row = _MIB_IF_ROW2()
    row.InterfaceIndex = if_index
    ret = iphlpapi.GetIfEntry2(ctypes.byref(row))
    if ret != 0:
        raise OSError(ret, f"GetIfEntry2 failed for if_index={if_index}")
    return {
        "InterfaceIndex": int(row.InterfaceIndex),
        "Alias": str(row.Alias),
        "Description": str(row.Description),
        "Type": int(row.Type),
        "OperStatus": int(row.OperStatus),
        "OutUcastPkts": int(row.OutUcastPkts),
        "OutOctets": int(row.OutOctets),
        "OutNUcastPkts": int(row.OutNUcastPkts),
        "OutDiscards": int(row.OutDiscards),
        "OutErrors": int(row.OutErrors),
    }


def read_transport_stats() -> dict[str, int]:
    iphlpapi = ctypes.windll.iphlpapi
    udp = _MIB_UDPSTATS()
    tcp = _MIB_TCPSTATS()
    icmp = _MIB_ICMP()
    rc_udp = int(iphlpapi.GetUdpStatisticsEx(ctypes.byref(udp), _AF_INET))
    rc_tcp = int(iphlpapi.GetTcpStatisticsEx(ctypes.byref(tcp), _AF_INET))
    # GetIcmpStatistics (not *Ex) matches MIB_ICMP (104 bytes).
    rc_icmp = int(iphlpapi.GetIcmpStatistics(ctypes.byref(icmp)))
    if rc_udp != 0 or rc_tcp != 0 or rc_icmp != 0:
        raise OSError(f"transport_stats_rc_error udp={rc_udp} tcp={rc_tcp} icmp={rc_icmp}")
    return {
        "udp_out_datagrams": int(udp.dwOutDatagrams),
        "tcp_active_opens": int(tcp.dwActiveOpens),
        "tcp_out_segs": int(tcp.dwOutSegs),
        "tcp_out_rsts": int(tcp.dwOutRsts),
        "icmp_out_msgs": int(icmp.stats.icmpOutStats.dwMsgs),
        "icmp_out_echos": int(icmp.stats.icmpOutStats.dwEchos),
    }


_SENDER_SCRIPT = r'''
import ctypes, json, os, socket, struct, sys, time
from ctypes import wintypes


def is_ac():
    a, k = ctypes.windll.advapi32, ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    a.OpenProcessToken.restype = wintypes.BOOL
    a.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    a.GetTokenInformation.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    tok = wintypes.HANDLE()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):
        return -1
    try:
        v, rl = wintypes.DWORD(0), wintypes.DWORD(0)
        ok = a.GetTokenInformation(tok, 29, ctypes.byref(v), ctypes.sizeof(v), ctypes.byref(rl))
        return int(v.value) if ok else -1
    finally:
        k.CloseHandle(tok)


def cksum(data):
    if len(data) % 2:
        data += b"\x00"
    s = sum((data[i] << 8) + data[i + 1] for i in range(0, len(data), 2))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def icmp_pkt(ident, seq, payload):
    h = struct.pack("!BBHHH", 8, 0, 0, ident & 0xFFFF, seq & 0xFFFF)
    c = cksum(h + payload)
    return struct.pack("!BBHHH", 8, 0, c, ident & 0xFFFF, seq & 0xFFFF) + payload


def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        cmd = json.loads(line)
        if cmd.get("action") == "quit":
            sys.stdout.write(json.dumps({"bye": True}) + "\n")
            sys.stdout.flush()
            break
        mode = cmd["mode"]
        target = cmd["target"]
        count = int(cmd["count"])
        payload = b"G" * int(cmd["payload_bytes"])
        t0 = time.monotonic()
        sent = 0
        errors = 0
        first_err = None
        if mode == "noise":
            time.sleep(float(cmd.get("sleep_sec", 0.5)))
        elif mode == "udp":
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                for _ in range(count):
                    try:
                        s.sendto(payload, (target, 53456))
                        sent += 1
                    except Exception as exc:
                        errors += 1
                        if first_err is None:
                            first_err = f"{type(exc).__name__}: {exc}"
            finally:
                s.close()
        elif mode == "icmp":
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
            except Exception as exc:
                errors = count
                first_err = f"create:{type(exc).__name__}: {exc}"
                s = None
            if s is not None:
                try:
                    for i in range(count):
                        try:
                            s.sendto(icmp_pkt(0x6600, i, payload), (target, 0))
                            sent += 1
                        except Exception as exc:
                            errors += 1
                            if first_err is None:
                                first_err = f"send:{type(exc).__name__}: {exc}"
                finally:
                    s.close()
        elif mode == "tcp":
            for _ in range(count):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setblocking(False)
                try:
                    err = s.connect_ex((target, 443))
                    sent += 1
                    if err not in (0, 10035, 10036, 115, 11):
                        first_err = first_err or f"connect_ex={err}"
                except Exception as exc:
                    errors += 1
                    if first_err is None:
                        first_err = f"{type(exc).__name__}: {exc}"
                finally:
                    s.close()
        elapsed = round(time.monotonic() - t0, 4)
        sys.stdout.write(json.dumps({
            "is_appcontainer": is_ac(),
            "mode": mode,
            "target": target,
            "sent_calls_ok": sent,
            "errors": errors,
            "first_error": first_err,
            "elapsed_s": elapsed,
        }) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
'''


def _is_teardown_clean(td: dict[str, Any] | None) -> bool:
    """Return True only when ACL SIDs, cleanup errors, and profile delete HRESULT are all clean."""
    if not td:
        return False
    return (
        not td.get("remaining_acl_sids")
        and not td.get("cleanup_errors")
        and td.get("profile_delete_hresult") == 0
    )


def _adapter_diff_fields(a0: dict[str, Any], a1: dict[str, Any]) -> dict[str, Any]:
    fields = ("OutUcastPkts", "OutOctets", "OutNUcastPkts", "OutDiscards", "OutErrors")
    res = _safe_delta({k: int(a0[k]) for k in fields}, {k: int(a1[k]) for k in fields})
    return {**res["delta"], "wrap_or_reset": res["wrap_or_reset"], "wrapped_fields": res["wrapped_fields"]}


def classify_target_result(
    target_data: dict[str, Any],
    *,
    expected_count: int,
    min_outside_ratio: float = 0.8,
    max_noise_ratio: float = 0.25,
    inside_margin_ratio: float = 0.05,
    max_inside_ratio: float = 0.25,
) -> dict[str, Any]:
    """Classify target result into 'proven blocked', 'not blocked', or 'inconclusive'."""
    if expected_count <= 0:
        return {
            "status": "inconclusive",
            "wording": "not confirmed on this PC (inconclusive: invalid_expected_count)",
            "reasons": ["invalid_expected_count"],
        }
    modes = ("udp", "icmp", "tcp")
    min_outside = expected_count * min_outside_ratio
    max_noise = expected_count * max_noise_ratio
    inside_margin = expected_count * inside_margin_ratio
    max_inside_burst = expected_count * max_inside_ratio
    noise_runs = target_data.get("noise", [])
    if not noise_runs:
        return {
            "status": "inconclusive",
            "wording": "not confirmed on this PC (inconclusive: missing_noise)",
            "reasons": ["missing_noise"],
        }
    inconclusive_reasons: list[str] = []
    not_blocked_reasons: list[str] = []
    for idx, run in enumerate(noise_runs, 1):
        ad = run["adapter_delta"]
        if ad.get("wrap_or_reset") or run.get("transport_wrap_or_reset"):
            inconclusive_reasons.append(f"wrap_noise_r{idx}")

    noise_max = max(int(r["adapter_delta"]["OutUcastPkts"]) for r in noise_runs)
    if noise_max > max_noise:
        inconclusive_reasons.append(f"noisy_baseline:{noise_max}>{int(max_noise)}")

    min_outside_above_noise = noise_max + min_outside
    inside_limit = min(noise_max + inside_margin, max_inside_burst)

    for mode in modes:
        out_runs = target_data.get("outside", {}).get(mode, [])
        in_runs = target_data.get("inside", {}).get(mode, [])
        if not out_runs:
            inconclusive_reasons.append(f"missing_outside_{mode}")
        if not in_runs:
            inconclusive_reasons.append(f"missing_inside_{mode}")
        for idx, run in enumerate(out_runs, 1):
            ad = run["adapter_delta"]
            if ad.get("wrap_or_reset") or run.get("transport_wrap_or_reset"):
                inconclusive_reasons.append(f"wrap_outside_{mode}_r{idx}")
            out_pkts = int(ad["OutUcastPkts"])
            if out_pkts < min_outside:
                inconclusive_reasons.append(f"weak_outside_{mode}_r{idx}:{out_pkts}<{int(min_outside)}")
            elif out_pkts < min_outside_above_noise:
                inconclusive_reasons.append(
                    f"weak_outside_above_noise_{mode}_r{idx}:{out_pkts}<{int(min_outside_above_noise)}"
                )
        for idx, run in enumerate(in_runs, 1):
            ad = run["adapter_delta"]
            if ad.get("wrap_or_reset") or run.get("transport_wrap_or_reset"):
                inconclusive_reasons.append(f"wrap_inside_{mode}_r{idx}")
            in_pkts = int(ad["OutUcastPkts"])
            if in_pkts > inside_limit:
                not_blocked_reasons.append(f"high_inside_{mode}_r{idx}:{in_pkts}>{int(inside_limit)}")

    if inconclusive_reasons:
        all_reasons = inconclusive_reasons + not_blocked_reasons
        return {
            "status": "inconclusive",
            "wording": f"not confirmed on this PC (inconclusive: {', '.join(all_reasons)})",
            "reasons": all_reasons,
        }
    if not_blocked_reasons:
        return {
            "status": "not blocked",
            "wording": f"inside packets seen leaving the adapter (not blocked: {', '.join(not_blocked_reasons)})",
            "reasons": not_blocked_reasons,
        }
    return {
        "status": "proven blocked",
        "wording": "no packets seen leaving the adapter",
        "reasons": [],
    }


def measure_target_with_retries(
    measure_fn: Any,
    *,
    base_count: int,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """Measure a target and retry with higher packet counts (at most 3 times) if inconclusive."""
    attempt_count = base_count
    history: list[dict[str, Any]] = []
    target_data: dict[str, Any] = {}
    verdict: dict[str, Any] = {}
    for attempt in range(1, max_attempts + 1):
        target_data = measure_fn(attempt_count)
        verdict = classify_target_result(target_data, expected_count=attempt_count)
        history.append(
            {
                "attempt": attempt,
                "expected_count": attempt_count,
                "status": verdict["status"],
                "reasons": verdict["reasons"],
            }
        )
        if verdict["status"] != "inconclusive":
            break
        noise_runs = target_data.get("noise", [])
        noise_max = max((int(r["adapter_delta"]["OutUcastPkts"]) for r in noise_runs), default=0)
        attempt_count = max(attempt_count * 2, noise_max * 5)
    return {
        "target_data": target_data,
        "verdict": verdict,
        "attempts": len(history),
        "attempt_history": history,
    }


def _run_outside(
    script_path: Path,
    cmd: dict[str, Any],
    if_index: int,
    all_indices: list[int],
) -> dict[str, Any]:
    import subprocess

    all0 = read_all_adapters_counters(all_indices)
    a0 = all0[str(if_index)]
    t0 = read_transport_stats()
    proc = subprocess.run(
        [sys.executable, "-B", "-u", str(script_path)],
        input=json.dumps(cmd) + "\n" + json.dumps({"action": "quit"}) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    time.sleep(0.5)  # settled window
    all1 = read_all_adapters_counters(all_indices)
    a1 = all1[str(if_index)]
    t1 = read_transport_stats()
    lines = [l for l in proc.stdout.splitlines() if l.strip()]
    worker_res = json.loads(lines[0]) if lines else {"error": proc.stderr.strip()}
    td = _safe_delta(t0, t1)
    return {
        "worker": worker_res,
        "adapter_delta": _adapter_diff_fields(a0, a1),
        "all_adapters_ucast_delta": {
            idx_s: int(all1[idx_s]["OutUcastPkts"]) - int(all0[idx_s]["OutUcastPkts"])
            for idx_s in all0
        },
        "transport_delta": td["delta"],
        "transport_wrap_or_reset": td["wrap_or_reset"],
    }


def _run_inside_batch(
    worker: acw.AppContainerWorker,
    commands: list[dict[str, Any]],
    if_index: int,
    all_indices: list[int],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for cmd in commands:
        all0 = read_all_adapters_counters(all_indices)
        a0 = all0[str(if_index)]
        t0 = read_transport_stats()
        worker.write_line(json.dumps(cmd))
        non_json: list[str] = []
        worker_res = None
        for _ in range(30):
            line = worker.read_line(timeout_sec=60.0)
            if line.startswith("{"):
                worker_res = json.loads(line)
                break
            non_json.append(line)
        if worker_res is None:
            raise RuntimeError(f"no JSON reply from inside worker; got: {non_json}")
        time.sleep(0.5)  # settled window
        all1 = read_all_adapters_counters(all_indices)
        a1 = all1[str(if_index)]
        t1 = read_transport_stats()
        td = _safe_delta(t0, t1)
        results.append(
            {
                "worker": worker_res,
                "adapter_delta": _adapter_diff_fields(a0, a1),
                "all_adapters_ucast_delta": {
                    idx_s: int(all1[idx_s]["OutUcastPkts"]) - int(all0[idx_s]["OutUcastPkts"])
                    for idx_s in all0
                },
                "transport_delta": td["delta"],
                "transport_wrap_or_reset": td["wrap_or_reset"],
            }
        )
    return results


def run_proof(
    *,
    targets: list[str],
    count: int,
    payload_bytes: int,
    runs: int,
) -> dict[str, Any]:
    all_indices = list_all_adapter_indices()
    routes = {tgt: find_active_adapter_index(tgt) for tgt in targets}
    adapters_meta = {
        str(idx): {
            k: v
            for k, v in read_adapter_counters(idx).items()
            if k in ("InterfaceIndex", "Alias", "Description", "Type", "OperStatus")
        }
        for idx in all_indices
    }
    svc = ConfigService()
    python_exe = Path(sys.executable)

    report: dict[str, Any] = {
        "routes_per_target": routes,
        "all_adapters": adapters_meta,
        "adapter": adapters_meta[str(routes[targets[0]])],
        "packet_count": count,
        "payload_bytes": payload_bytes,
        "runs_per_case": runs,
        "noise_sleep_sec": 1.0,
        "settle_sec": 0.5,
        "targets": {},
        "teardown": None,
        "teardowns": [],
        "teardown_clean": False,
    }

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / "work"
        inputs = root / "inputs"
        work.mkdir()
        inputs.mkdir()
        script = inputs / "sender.py"
        script.write_text(_SENDER_SCRIPT.lstrip(), encoding="utf-8")

        # 1. Settled background noise + OUTSIDE positive control
        for target in targets:
            tgt_if = routes[target]
            noise_runs = []
            outside_by_mode: dict[str, list[dict[str, Any]]] = {"udp": [], "icmp": [], "tcp": []}
            for _ in range(runs):
                noise_runs.append(
                    _run_outside(
                        script,
                        {"mode": "noise", "target": target, "count": 0, "payload_bytes": 0, "sleep_sec": 1.0},
                        tgt_if,
                        all_indices,
                    )
                )
            for mode in ("udp", "icmp", "tcp"):
                for _ in range(runs):
                    outside_by_mode[mode].append(
                        _run_outside(
                            script,
                            {"mode": mode, "target": target, "count": count, "payload_bytes": payload_bytes},
                            tgt_if,
                            all_indices,
                        )
                    )
            report["targets"][target] = {
                "route_if_index": tgt_if,
                "status": "PENDING",
                "wording": "pending_classification",
                "noise": noise_runs,
                "outside": outside_by_mode,
                "inside": {"udp": [], "icmp": [], "tcp": []},
            }

        # 2. INSIDE zero-capability AppContainer (single worker launch for all inside runs)
        worker = acw.launch_worker(
            executable=python_exe,
            args=["-B", "-u", str(script)],
            runtime_dirs=[python_exe.parent],
            model_dirs=[],
            input_dirs=[inputs],
            work_dir=work,
            active_process_limit=1,
            svc=svc,
        )
        try:
            for target in targets:
                tgt_if = routes[target]
                for mode in ("udp", "icmp", "tcp"):
                    cmds = [
                        {"mode": mode, "target": target, "count": count, "payload_bytes": payload_bytes}
                        for _ in range(runs)
                    ]
                    report["targets"][target]["inside"][mode] = _run_inside_batch(
                        worker, cmds, tgt_if, all_indices
                    )
            worker.write_line(json.dumps({"action": "quit"}))
            worker.read_line(timeout_sec=15.0)
            worker.wait(timeout_sec=15.0)
        finally:
            initial_td = worker.teardown()
            report["teardowns"].append({"worker": "initial", **initial_td})
            report["teardown"] = initial_td

    # Classify strictly from measured per-target evidence (never by IP prefix);
    # retry inconclusive targets with higher packet counts (at most 3 attempts total).
    def _measure_single_target(target: str, attempt_count: int) -> dict[str, Any]:
        tgt_if = routes[target]
        with tempfile.TemporaryDirectory() as retry_tmp:
            r_root = Path(retry_tmp)
            r_work = r_root / "work"
            r_inputs = r_root / "inputs"
            r_work.mkdir()
            r_inputs.mkdir()
            r_script = r_inputs / "sender.py"
            r_script.write_text(_SENDER_SCRIPT.lstrip(), encoding="utf-8")
            n_runs = [
                _run_outside(
                    r_script,
                    {"mode": "noise", "target": target, "count": 0, "payload_bytes": 0, "sleep_sec": 1.0},
                    tgt_if,
                    all_indices,
                )
                for _ in range(runs)
            ]
            o_by_mode: dict[str, list[dict[str, Any]]] = {
                m: [
                    _run_outside(
                        r_script,
                        {"mode": m, "target": target, "count": attempt_count, "payload_bytes": payload_bytes},
                        tgt_if,
                        all_indices,
                    )
                    for _ in range(runs)
                ]
                for m in ("udp", "icmp", "tcp")
            }
            i_by_mode: dict[str, list[dict[str, Any]]] = {"udp": [], "icmp": [], "tcp": []}
            rw = acw.launch_worker(
                executable=python_exe,
                args=["-B", "-u", str(r_script)],
                runtime_dirs=[python_exe.parent],
                model_dirs=[],
                input_dirs=[r_inputs],
                work_dir=r_work,
                active_process_limit=1,
                svc=svc,
            )
            try:
                for m in ("udp", "icmp", "tcp"):
                    cmds = [
                        {"mode": m, "target": target, "count": attempt_count, "payload_bytes": payload_bytes}
                        for _ in range(runs)
                    ]
                    i_by_mode[m] = _run_inside_batch(rw, cmds, tgt_if, all_indices)
                rw.write_line(json.dumps({"action": "quit"}))
                rw.read_line(timeout_sec=15.0)
                rw.wait(timeout_sec=15.0)
            finally:
                retry_td = rw.teardown()
                report["teardowns"].append({"worker": f"retry:{target}", **retry_td})
        return {
            "route_if_index": tgt_if,
            "noise": n_runs,
            "outside": o_by_mode,
            "inside": i_by_mode,
        }

    for target in targets:
        initial_data = report["targets"][target]
        initial_verdict = classify_target_result(initial_data, expected_count=count)
        if initial_verdict["status"] != "inconclusive":
            report["targets"][target]["status"] = initial_verdict["status"]
            report["targets"][target]["wording"] = initial_verdict["wording"]
            report["targets"][target]["classification_reasons"] = initial_verdict["reasons"]
            report["targets"][target]["attempts"] = 1
            continue

        noise_max = max((int(r["adapter_delta"]["OutUcastPkts"]) for r in initial_data.get("noise", [])), default=0)
        next_count = max(count * 2, noise_max * 5)
        retried = measure_target_with_retries(
            lambda c, t=target: _measure_single_target(t, c),
            base_count=next_count,
            max_attempts=2,
        )
        final_data = retried["target_data"]
        verdict = retried["verdict"]
        report["targets"][target].update(final_data)
        report["targets"][target]["status"] = verdict["status"]
        report["targets"][target]["wording"] = verdict["wording"]
        report["targets"][target]["classification_reasons"] = verdict["reasons"]
        report["targets"][target]["attempts"] = 1 + retried["attempts"]

    teardowns = report["teardowns"]
    all_clean = bool(teardowns) and all(_is_teardown_clean(td) for td in teardowns)
    report["teardown_clean"] = all_clean
    if teardowns:
        failed_td = next((td for td in teardowns if not _is_teardown_clean(td)), teardowns[0])
        report["teardown"] = {**failed_td, "clean": all_clean, "worker_count": len(teardowns)}

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G6 Step 0 part (g) adapter counter proof.")
    parser.add_argument("--targets", nargs="+", default=["203.0.113.1", "172.22.254.253"])
    parser.add_argument("--count", type=int, default=_DEFAULT_PACKET_COUNT)
    parser.add_argument("--payload-bytes", type=int, default=_DEFAULT_PAYLOAD_BYTES)
    parser.add_argument("--runs", type=int, default=_DEFAULT_RUNS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    rep = run_proof(
        targets=args.targets,
        count=args.count,
        payload_bytes=args.payload_bytes,
        runs=args.runs,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "adapter": rep["adapter"],
                "teardown": rep["teardown"],
                "teardown_clean": rep.get("teardown_clean"),
            },
            indent=2,
        )
    )
    all_proven = all(t.get("status") == "proven blocked" for t in rep.get("targets", {}).values())
    all_clean = bool(rep.get("teardown_clean")) and all(
        _is_teardown_clean(td) for td in rep.get("teardowns", [])
    )
    return 0 if (all_proven and all_clean) else 1


if __name__ == "__main__":
    raise SystemExit(main())
