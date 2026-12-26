"""WO-G6-DOCS S-B1 Step 0 part (h): supporting evidence A-C (static scan + module inventory).

Within the stamp threat boundary:
- (A) Module inventory helper (before/after loaded DLLs via EnumProcessModules / psutil-free ctypes)
- (B) Static PE import/delay-import + ASCII/UTF-16 indicator scan for dynamically resolved
      network APIs (GetProcAddress/LoadLibrary + WSAIoctl/ConnectEx/WinHTTP/WinINet/DNSAPI/WS2_32)
- (C) Static indicator scan for WinRT / COM / RPC / named-pipe brokers per shipped DLL/PYD
      in the isolated venv site-packages.

No admin rights (OWN-19). Pure read-only static inspection + JSON report.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import struct
from ctypes import wintypes
from pathlib import Path
from typing import Any

_NET_DLL_NAMES = ("ws2_32.dll", "winhttp.dll", "wininet.dll", "dnsapi.dll", "mswsock.dll", "iphlpapi.dll")
_DYNAMIC_NET_NAMES = (
    b"GetProcAddress",
    b"LoadLibrary",
    b"WSAIoctl",
    b"ConnectEx",
    b"WSAConnect",
    b"WSASendTo",
    b"sendto",
    b"connect",
    b"getaddrinfo",
    b"GetAddrInfoW",
    b"GetAddrInfoExW",
    b"WinHttpOpen",
    b"InternetOpen",
)
_BROKER_NAMES = (
    b"CoCreateInstance",
    b"CoInitialize",
    b"RoActivateInstance",
    b"RoGetActivationFactory",
    b"RpcBindingFromStringBinding",
    b"NdrClientCall",
    b"CreateNamedPipe",
    b"CallNamedPipe",
    b"WaitNamedPipe",
    b"WinHttp",
    b"ole32.dll",
    b"rpcrt4.dll",
    b"combase.dll",
)


def _rva_to_offset(rva: int, sections: list[tuple[int, int, int, int]]) -> int | None:
    for vaddr, vsize, raw_ptr, raw_size in sections:
        span = max(vsize, raw_size)
        if vaddr <= rva < vaddr + span:
            return raw_ptr + (rva - vaddr)
    return None


def _read_cstr(data: bytes, offset: int) -> str:
    end = data.find(b"\x00", offset)
    if end < 0:
        return ""
    return data[offset:end].decode("ascii", errors="ignore")


def parse_pe_imports(path: Path) -> dict[str, list[str]]:
    """Minimal pure-Python PE32+ import and delay-import DLL name parser."""
    data = path.read_bytes()
    if len(data) < 64 or data[:2] != b"MZ":
        return {"imports": [], "delay_imports": [], "parse_error": ["not_mz"]}
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return {"imports": [], "delay_imports": [], "parse_error": ["bad_pe"]}
    num_sections = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic == 0x20B:  # PE32+
        dd_off = opt_off + 112
    elif magic == 0x10B:  # PE32
        dd_off = opt_off + 96
    else:
        return {"imports": [], "delay_imports": [], "parse_error": [f"unknown_magic_{magic:#x}"]}

    sec_off = opt_off + opt_size
    sections: list[tuple[int, int, int, int]] = []
    for i in range(num_sections):
        so = sec_off + i * 40
        if so + 40 > len(data):
            break
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, so + 8)
        sections.append((vaddr, vsize, raw_ptr, raw_size))

    imports: list[str] = []
    imp_rva, _imp_size = struct.unpack_from("<II", data, dd_off + 1 * 8)
    if imp_rva:
        off = _rva_to_offset(imp_rva, sections)
        while off is not None and off + 20 <= len(data):
            name_rva = struct.unpack_from("<I", data, off + 12)[0]
            if name_rva == 0 and struct.unpack_from("<I", data, off)[0] == 0:
                break
            name_off = _rva_to_offset(name_rva, sections)
            if name_off is not None:
                dll = _read_cstr(data, name_off)
                if dll:
                    imports.append(dll)
            off += 20

    delay_imports: list[str] = []
    if dd_off + 14 * 8 <= len(data):
        dly_rva, _dly_size = struct.unpack_from("<II", data, dd_off + 13 * 8)
        if dly_rva:
            off = _rva_to_offset(dly_rva, sections)
            while off is not None and off + 32 <= len(data):
                dll_name_rva = struct.unpack_from("<I", data, off + 4)[0]
                if dll_name_rva == 0:
                    break
                name_off = _rva_to_offset(dll_name_rva, sections)
                if name_off is not None:
                    dll = _read_cstr(data, name_off)
                    if dll:
                        delay_imports.append(dll)
                off += 32

    return {"imports": sorted(set(imports)), "delay_imports": sorted(set(delay_imports))}


def scan_binary_indicators(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    low = data.lower()
    pe = parse_pe_imports(path)
    all_imp_low = {d.lower() for d in pe["imports"] + pe["delay_imports"]}
    net_imports = sorted(d for d in _NET_DLL_NAMES if d in all_imp_low)
    dyn_hits = sorted(
        tok.decode("ascii")
        for tok in _DYNAMIC_NET_NAMES
        if tok.lower() in low or tok.decode("ascii").lower().encode("utf-16le") in low
    )
    broker_hits = sorted(
        tok.decode("ascii")
        for tok in _BROKER_NAMES
        if tok.lower() in low or tok.decode("ascii").lower().encode("utf-16le") in low
    )
    return {
        "file": path.name,
        "size_bytes": len(data),
        "net_dll_imports": net_imports,
        "import_count": len(pe["imports"]),
        "delay_import_count": len(pe["delay_imports"]),
        "delay_imports": pe["delay_imports"],
        "dynamic_network_string_hits": dyn_hits,
        "broker_string_hits": broker_hits,
        "encoding_scan": ["ascii", "utf-16le"],
    }


def list_loaded_modules_self() -> list[str]:
    """List loaded module basenames in the current process (standard user, no psutil)."""
    if os.name != "nt":
        return []
    psapi = ctypes.windll.psapi
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.EnumProcessModules.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.HMODULE),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    psapi.EnumProcessModules.restype = wintypes.BOOL
    psapi.GetModuleBaseNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.HMODULE,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    psapi.GetModuleBaseNameW.restype = wintypes.DWORD
    proc = kernel32.GetCurrentProcess()
    arr = (wintypes.HMODULE * 1024)()
    needed = wintypes.DWORD(0)
    if not psapi.EnumProcessModules(proc, arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    count = int(needed.value) // ctypes.sizeof(wintypes.HMODULE)
    names: list[str] = []
    buf = ctypes.create_unicode_buffer(512)
    for i in range(min(count, 1024)):
        if psapi.GetModuleBaseNameW(proc, arr[i], buf, len(buf)):
            names.append(buf.value.lower())
    return sorted(set(names))


_WORKER_INVENTORY_SCRIPT = r'''
import ctypes, json, os, sys
from ctypes import wintypes
from pathlib import Path

NET = {"ws2_32.dll", "winhttp.dll", "wininet.dll", "dnsapi.dll", "mswsock.dll", "iphlpapi.dll"}

def list_mods():
    psapi, k32 = ctypes.windll.psapi, ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    psapi.EnumProcessModules.restype = wintypes.BOOL
    psapi.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    psapi.GetModuleBaseNameW.restype = wintypes.DWORD
    proc = k32.GetCurrentProcess()
    arr = (wintypes.HMODULE * 1024)()
    needed = wintypes.DWORD(0)
    if not psapi.EnumProcessModules(proc, arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    count = int(needed.value) // ctypes.sizeof(wintypes.HMODULE)
    buf = ctypes.create_unicode_buffer(512)
    out = set()
    for i in range(min(count, 1024)):
        if psapi.GetModuleBaseNameW(proc, arr[i], buf, len(buf)):
            out.add(buf.value.lower())
    return sorted(out)

def main():
    cfg = json.loads(sys.stdin.readline())
    if cfg.get("venv_sp"):
        sys.path.insert(0, cfg["venv_sp"])
    role = cfg["role"]
    before = list_mods()
    work_res = {}
    if role == "parser":
        import docx, openpyxl, pypdfium2 as pdfium
        d = docx.Document(cfg["docx_path"])
        work_res["docx_paras"] = len(d.paragraphs)
        wb = openpyxl.load_workbook(cfg["xlsx_path"], read_only=True, data_only=True)
        work_res["xlsx_sheets"] = list(wb.sheetnames)
        wb.close()
        pdf = pdfium.PdfDocument(cfg["pdf_path"])
        work_res["pdf_pages"] = len(pdf)
        pdf.close()
    elif role == "embedding":
        import numpy as np, onnxruntime as ort
        from tokenizers import Tokenizer
        ort.disable_telemetry_events()
        tok = Tokenizer.from_file(cfg["tokenizer_path"])
        sess = ort.InferenceSession(cfg["onnx_path"], providers=["CPUExecutionProvider"])
        enc = tok.encode("hello world")
        ids = np.array([enc.ids], dtype=np.int64)
        mask = np.array([enc.attention_mask], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if any(i.name == "token_type_ids" for i in sess.get_inputs()):
            feeds["token_type_ids"] = np.zeros_like(ids, dtype=np.int64)
        out = sess.run(None, feeds)[0]
        work_res["output_shape"] = list(out.shape)
    after = list_mods()
    loaded_delta = sorted(set(after) - set(before))
    sys.stdout.write(json.dumps({
        "role": role,
        "workload": work_res,
        "before_count": len(before),
        "after_count": len(after),
        "net_dlls_before": sorted(set(before) & NET),
        "net_dlls_after": sorted(set(after) & NET),
        "net_dlls_loaded_delta": sorted(set(loaded_delta) & NET),
        "loaded_delta_sample": loaded_delta[:40],
    }) + "\n")
    sys.stdout.flush()

if __name__ == "__main__":
    main()
'''


def _create_minimal_fixtures(inputs: Path) -> dict[str, str]:
    """Create tiny real DOCX, XLSX, and PDF fixtures using the isolated venv."""
    import subprocess
    venv_py = Path(os.path.expandvars(r"%TEMP%\g6-step0-venv\Scripts\python.exe"))
    docx_p = inputs / "sample.docx"
    xlsx_p = inputs / "sample.xlsx"
    pdf_p = inputs / "sample.pdf"
    gen = (
        f"import docx, openpyxl\n"
        f"d = docx.Document(); d.add_paragraph('hello g6 docx'); d.save({str(docx_p)!r})\n"
        f"wb = openpyxl.Workbook(); ws = wb.active; ws['A1'] = 'hello g6 xlsx'; wb.save({str(xlsx_p)!r})\n"
        f"open({str(pdf_p)!r}, 'wb').write(b'%PDF-1.4\\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\\n3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\\nxref\\n0 4\\n0000000000 65535 f \\n0000000009 00000 n \\n0000000058 00000 n \\n0000000115 00000 n \\ntrailer<</Size 4/Root 1 0 R>>\\nstartxref\\n190\\n%%EOF\\n')\n"
    )
    proc = subprocess.run([str(venv_py), "-B", "-c", gen], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"fixture gen failed: {proc.stderr}")
    return {"docx_path": str(docx_p), "xlsx_path": str(xlsx_p), "pdf_path": str(pdf_p)}


def run_worker_module_inventories(model_dir: Path | None = None) -> dict[str, Any]:
    """Run real parser and embedding workloads inside zero-cap AppContainer with before/after module lists."""
    import tempfile
    from autorag.engine import appcontainer_worker as acw
    from autorag.engine.config import ConfigService

    venv_root = Path(os.path.expandvars(r"%TEMP%\g6-step0-venv"))
    venv_py = venv_root / "Scripts" / "python.exe"
    base_py_dir = Path(r"C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python")
    if not venv_py.is_file():
        return {"status": "skipped_no_venv"}

    svc = ConfigService()
    out: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        inputs = root / "inputs"
        work = root / "work"
        model_stage = root / "model"
        inputs.mkdir()
        work.mkdir()
        model_stage.mkdir()
        script = inputs / "inv_worker.py"
        script.write_text(_WORKER_INVENTORY_SCRIPT.lstrip(), encoding="utf-8")
        fixtures = _create_minimal_fixtures(inputs)

        # Grant RX to venv + base python (DLLs/stdlib)
        model_dirs: list[Path] = []
        emb_cfg: dict[str, str] = {}
        if model_dir and (model_dir / "model_optimized.onnx").is_file():
            os.link((model_dir / "model_optimized.onnx").resolve(), model_stage / "model_optimized.onnx")
            os.link((model_dir / "tokenizer.json").resolve(), model_stage / "tokenizer.json")
            model_dirs.append(model_stage)
            emb_cfg = {
                "onnx_path": str(model_stage / "model_optimized.onnx"),
                "tokenizer_path": str(model_stage / "tokenizer.json"),
            }

        venv_sp = str(venv_root / "Lib" / "site-packages")
        roles = [("parser", {"role": "parser", "venv_sp": venv_sp, **fixtures})]
        if emb_cfg:
            roles.append(("embedding", {"role": "embedding", "venv_sp": venv_sp, **emb_cfg}))

        for role, payload in roles:
            # Launch base python.exe directly (venv Scripts\python.exe is a redirector stub that spawns a child, hitting ActiveProcessLimit=1).
            wk = acw.launch_worker(
                executable=base_py_dir / "python.exe",
                args=["-B", "-u", str(script)],
                runtime_dirs=[venv_root / "Lib" / "site-packages", base_py_dir],
                model_dirs=model_dirs if role == "embedding" else [],
                input_dirs=[inputs],
                work_dir=work,
                svc=svc,
            )
            try:
                wk.write_line(json.dumps(payload))
                raw_lines = []
                parsed = None
                for _ in range(20):
                    line = wk.read_line(timeout_sec=60.0)
                    raw_lines.append(line)
                    if line.startswith("{"):
                        parsed = json.loads(line)
                        break
                rc = wk.wait(timeout_sec=15.0)
                out[role] = {"rc": rc, "inventory": parsed, "raw_lines": raw_lines if parsed is None else []}
            finally:
                out.setdefault(role, {})["teardown"] = wk.teardown()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G6 Step 0 part (h) static supporting evidence.")
    parser.add_argument(
        "--site-packages",
        type=Path,
        default=Path(os.path.expandvars(r"%TEMP%\g6-step0-venv\Lib\site-packages")),
    )
    parser.add_argument("--with-workers", action="store_true", help="Run real parser & embedding workers inside AppContainer.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    binaries = sorted(
        p
        for p in args.site_packages.rglob("*")
        if p.is_file() and p.suffix.lower() in (".dll", ".pyd")
    )
    results = []
    for bin_path in binaries:
        info = scan_binary_indicators(bin_path)
        info["rel_path"] = str(bin_path.relative_to(args.site_packages)).replace("\\", "/")
        results.append(info)

    model_dir = None
    cache = Path(
        os.path.expandvars(
            r"%LOCALAPPDATA%\Temp\g6-measure\models_cache\models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q\snapshots"
        )
    )
    if cache.is_dir():
        snaps = sorted(p for p in cache.iterdir() if p.is_dir())
        if snaps:
            model_dir = snaps[0]

    worker_inv = run_worker_module_inventories(model_dir) if args.with_workers else None

    summary = {
        "site_packages": str(args.site_packages),
        "binary_count": len(results),
        "encoding_scan": ["ascii", "utf-16le"],
        "binaries_with_net_dll_imports": [
            r["rel_path"] for r in results if r["net_dll_imports"]
        ],
        "binaries_with_dynamic_net_strings": [
            r["rel_path"] for r in results if r["dynamic_network_string_hits"]
        ],
        "binaries_with_broker_strings": [
            r["rel_path"] for r in results if r["broker_string_hits"]
        ],
        "current_process_loaded_net_dlls": [
            m for m in list_loaded_modules_self() if m in _NET_DLL_NAMES
        ],
        "worker_module_inventories": worker_inv,
        "binaries": results,
        "status": "supporting_evidence_only",
        "gaps_and_hold": [
            {
                "area": "A-transient-loader-events",
                "status": "not shown — blocked by Windows design (AppContainer), not observed",
                "disposition": "HOLD",
                "route": "transient DLL load/unload between worker before/after snapshots",
                "enforcement_cost": "admin-dependent ETW ImageLoad provider (forbidden under OWN-19) or kernel driver",
            },
            {
                "area": "B-dynamic-network-function-instrumentation",
                "status": "not shown — blocked by Windows design (AppContainer), not observed",
                "disposition": "HOLD",
                "route": "dynamically resolved network pointers (GetProcAddress / WSAIoctl -> ConnectEx) inside lxml",
                "enforcement_cost": "in-process IAT/inline hooking across all DLLs (high complexity/fragility) or WFP kernel filter (admin required, forbidden under OWN-19)",
            },
            {
                "area": "C-runtime-broker-winrt-com-rpc-pipes",
                "status": "not shown — blocked by Windows design (AppContainer), not observed",
                "disposition": "HOLD",
                "route": "WinRT/COM/RPC/named-pipe delegated broker calls outside descendant PID tree",
                "enforcement_cost": "admin ETW RPC/ALPC tracing or Windows Sandbox/VM isolation (heavyweight deployment cost)",
            },
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "binary_count": summary["binary_count"],
        "binaries_with_net_dll_imports": summary["binaries_with_net_dll_imports"],
        "worker_roles": list(worker_inv.keys()) if isinstance(worker_inv, dict) else None,
        "worker_net_after": {k: (v.get("inventory") or {}).get("net_dlls_after") for k, v in (worker_inv or {}).items() if isinstance(v, dict)},
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
