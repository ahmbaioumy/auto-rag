import re
import shutil
import struct
import tempfile
import zipfile
from pathlib import Path

WHEELS_DIR = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")
PY_DIR = Path(r"C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python")
LLAMA_DIR = Path(r"C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\llama_cpp")

SELECTED_12 = {
    "python-docx", "lxml", "openpyxl", "et-xmlfile", "pypdfium2",
    "onnxruntime", "flatbuffers", "numpy", "packaging", "protobuf",
    "tokenizers", "typing-extensions",
}

def norm_name(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()

def parse_pe_imports(data: bytes):
    """Minimal pure-stdlib PE32/PE32+ import table & delay-import table parser."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None, None
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off:pe_off + 4] != b"PE\x00\x00":
        return None, None
    num_sections = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic == 0x10B:  # PE32
        dd_off = opt_off + 96
        num_dd = struct.unpack_from("<I", data, opt_off + 92)[0]
    elif magic == 0x20B:  # PE32+
        dd_off = opt_off + 112
        num_dd = struct.unpack_from("<I", data, opt_off + 108)[0]
    else:
        return None, None

    sec_off = opt_off + opt_size
    sections = []
    for i in range(num_sections):
        s = sec_off + i * 40
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, s + 8)
        sections.append((vaddr, max(vsize, rsize), rptr, rsize))

    def rva_to_off(rva: int):
        for vaddr, span, rptr, rsize in sections:
            if vaddr <= rva < vaddr + span:
                off = rptr + (rva - vaddr)
                if 0 <= off < len(data):
                    return off
        return None

    def read_cstr(off: int) -> str:
        end = data.find(b"\x00", off)
        if end == -1:
            end = min(len(data), off + 260)
        return data[off:end].decode("ascii", errors="replace")

    imports = []
    if num_dd > 1:
        imp_rva, imp_size = struct.unpack_from("<II", data, dd_off + 8 * 1)
        if imp_rva:
            off = rva_to_off(imp_rva)
            while off is not None and off + 20 <= len(data):
                ilt, ts, fc, name_rva, iat = struct.unpack_from("<IIIII", data, off)
                if ilt == 0 and ts == 0 and fc == 0 and name_rva == 0 and iat == 0:
                    break
                noff = rva_to_off(name_rva)
                if noff is not None:
                    imports.append(read_cstr(noff))
                off += 20

    delay_imports = []
    if num_dd > 13:
        d_rva, d_size = struct.unpack_from("<II", data, dd_off + 8 * 13)
        if d_rva:
            off = rva_to_off(d_rva)
            while off is not None and off + 32 <= len(data):
                attrs, name_rva = struct.unpack_from("<II", data, off)
                if attrs == 0 and name_rva == 0:
                    break
                noff = rva_to_off(name_rva)
                if noff is not None:
                    delay_imports.append(read_cstr(noff))
                off += 32

    return sorted(set(imports), key=str.lower), sorted(set(delay_imports), key=str.lower)

def is_windows_system_or_api_set(dll: str) -> bool:
    low = dll.lower()
    if low.startswith(("api-ms-win-", "ext-ms-win-")):
        return True
    known_sys = {
        "kernel32.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "shell32.dll",
        "ole32.dll", "oleaut32.dll", "shlwapi.dll", "ws2_32.dll", "crypt32.dll",
        "bcrypt.dll", "bcryptprimitives.dll", "ntdll.dll", "rpcrt4.dll", "msvcrt.dll",
        "ucrtbase.dll", "secur32.dll", "version.dll", "winmm.dll", "dbghelp.dll",
        "comdlg32.dll", "comctl32.dll", "usp10.dll", "dwrite.dll", "dxgi.dll",
        "setupapi.dll", "cfgmgr32.dll", "powrprof.dll", "iphlpapi.dll", "userenv.dll",
        "netapi32.dll", "imm32.dll", "winhttp.dll", "wininet.dll", "psapi.dll",
        "propsys.dll", "dwmapi.dll", "uxtheme.dll", "credui.dll", "ncrypt.dll",
    }
    return low in known_sys

def check_non_sys_missing(dlls, available_lower):
    missing = []
    for d in dlls:
        dl = d.lower()
        if dl in available_lower:
            continue
        if is_windows_system_or_api_set(dl):
            continue
        missing.append(d)
    return missing

py_dlls = {p.name.lower() for p in PY_DIR.glob("*.dll")}
llama_dlls = {p.name.lower() for p in LLAMA_DIR.glob("*.dll")}
print("Bundled beside staging Python:", sorted(py_dlls))
print("Bundled beside llama-server:", sorted(llama_dlls))
print()

# First check llama-server.exe and llama-server-impl.dll and python312.dll
print("=== HOST BINARIES ===")
for p in [PY_DIR / "python.exe", PY_DIR / "python312.dll", LLAMA_DIR / "llama-server.exe", LLAMA_DIR / "llama-server-impl.dll"]:
    if p.exists():
        imps, dimps = parse_pe_imports(p.read_bytes())
        vcpp = [d for d in (imps or []) + (dimps or []) if any(k in d.lower() for k in ("vcruntime", "msvcp", "concrt", "vcomp", "libomp", "ucrt"))]
        miss = check_non_sys_missing((imps or []) + (dimps or []), py_dlls | llama_dlls)
        print(f"  {p.name}: imports={imps} delay={dimps}")
        print(f"    VC++/OMP/UCRT: {vcpp} | non-sys not beside python/llama: {miss}")
print()

print("=== SELECTED 12 WHEELS NATIVE MODULES (.pyd / .dll) ===")
all_missing_by_pkg = {}
for w in sorted(WHEELS_DIR.glob("*.whl"), key=lambda p: p.name.lower()):
    with zipfile.ZipFile(w, "r") as zf:
        meta_name = next((n for n in zf.namelist() if n.endswith(".dist-info/METADATA")), None)
        if not meta_name:
            continue
        meta = zf.read(meta_name).decode("utf-8", errors="replace")
        pkg_name = None
        for line in meta.splitlines():
            if line.startswith("Name:"):
                pkg_name = line.split(":", 1)[1].strip()
                break
        if norm_name(pkg_name or "") not in SELECTED_12:
            continue
        natives = [n for n in zf.namelist() if n.lower().endswith((".pyd", ".dll"))]
        if not natives:
            continue
        wheel_dlls = {Path(n).name.lower() for n in natives if n.lower().endswith(".dll")}
        avail = py_dlls | llama_dlls | wheel_dlls
        print(f"Package: {pkg_name} ({w.name}) | {len(natives)} native binaries")
        pkg_miss = set()
        for n in sorted(natives):
            imps, dimps = parse_pe_imports(zf.read(n))
            all_imps = sorted(set((imps or []) + (dimps or [])), key=str.lower)
            non_sys_miss = check_non_sys_missing(all_imps, avail)
            miss_vs_py_llama_only = check_non_sys_missing(all_imps, py_dlls | llama_dlls | {Path(n).name.lower()})
            vcpp = [d for d in all_imps if any(k in d.lower() for k in ("vcruntime", "msvcp", "concrt", "vcomp", "libomp", "ucrt"))]
            ws2 = [d for d in all_imps if d.lower() in ("ws2_32.dll", "winhttp.dll", "wininet.dll", "dnsapi.dll")]
            # Print compactly for every binary with VC++, ws2, or missing DLLs, plus summary for others
            if non_sys_miss or vcpp or ws2 or n.lower().endswith(".dll"):
                print(f"  {n}")
                print(f"    VC++/CRT/OMP: {vcpp}")
                if ws2:
                    print(f"    NETWORK DLLs: {ws2}")
                print(f"    NOT in (python + llama + wheel): {non_sys_miss}")
            for m in non_sys_miss:
                pkg_miss.add(m)
        if pkg_miss:
            all_missing_by_pkg[pkg_name] = sorted(pkg_miss)
        print()

print("=== SUMMARY: Non-system DLLs NOT bundled beside Python, llama-server, or the wheel itself ===")
for k, v in sorted(all_missing_by_pkg.items()):
    print(f"  {k}: {v}")
