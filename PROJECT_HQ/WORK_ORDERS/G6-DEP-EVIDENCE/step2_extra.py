import pathlib
import re
import zipfile

wd = pathlib.Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")

# 1. onnxruntime ThirdPartyNotices.txt component list
with zipfile.ZipFile(wd / "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl") as zf:
    tpn = zf.read("onnxruntime/ThirdPartyNotices.txt").decode("utf-8", "replace").splitlines()
    print("=== ORT ThirdPartyNotices.txt component headers ===")
    comps = []
    for i, l in enumerate(tpn, 1):
        s = l.strip()
        if re.match(r"^[A-Za-z0-9_./+\- ()]{2,80},\s*https?://", s):
            comps.append((i, s))
    print(f"Found {len(comps)} component headers:")
    for i, c in comps:
        print(f"  L{i}: {c[:120]}")
    print("=== ORT _pybind_state.py L1-35 ===")
    pb = zf.read("onnxruntime/capi/_pybind_state.py").decode("utf-8", "replace").splitlines()
    for i, l in enumerate(pb[:35], 1):
        print(f"  L{i}: {l}")

# 2. lxml xmlversion.h and iconv version search in etree.pyd binary strings
with zipfile.ZipFile(wd / "lxml-6.2.1-cp312-cp312-win_amd64.whl") as zf:
    names = zf.namelist()
    xv = next((n for n in names if "xmlversion.h" in n), None)
    if xv:
        txt = zf.read(xv).decode("utf-8", "replace")
        print(f"=== lxml {xv} ===")
        for i, l in enumerate(txt.splitlines(), 1):
            if "VERSION" in l and ("DOTTED" in l or "LIBXML_VERSION_STRING" in l):
                print(f"  L{i}: {l}")
    etree_bin = zf.read("lxml/etree.cp312-win_amd64.pyd")
    hits = sorted(set(m.decode("ascii", "ignore") for m in re.findall(rb"(?:lib)?iconv[\x20-\x7e]{0,30}\d+\.\d+[\x20-\x7e]{0,10}", etree_bin, re.I)))
    print(f"=== lxml etree.pyd binary iconv version hits: {hits[:20]} ===")
    # Check libxml2 / libxslt / zlib binary strings
    hits_xml = sorted(set(m.decode("ascii", "ignore") for m in re.findall(rb"libxml2[\x20-\x7e]{0,20}\d+\.\d+\.\d+", etree_bin, re.I)))
    print(f"=== lxml etree.pyd binary libxml2 hits: {hits_xml[:10]} ===")
    # Also check etree.cp312-win_amd64.pyd for _libiconv_version or GNU libiconv strings
    hits_gnu = sorted(set(m.decode("ascii", "ignore") for m in re.findall(rb"GNU libiconv[\x20-\x7e]{0,30}", etree_bin, re.I)))
    print(f"=== lxml etree.pyd binary GNU libiconv hits: {hits_gnu[:10]} ===")
    # Check etree.pyi parser flags
    for n in sorted(names):
        if n.endswith(".pyi") and "etree" in n:
            pt = zf.read(n).decode("utf-8", "replace").splitlines()
            flag_hits = [(i, l.strip()[:140]) for i, l in enumerate(pt, 1) if re.search(r"\b(no_network|resolve_entities|load_dtd|dtd_validation|huge_tree)\b", l)]
            if flag_hits:
                print(f"=== lxml {n} parser flags ({len(flag_hits)} hits) ===")
                for i, l in flag_hits[:20]:
                    print(f"  L{i}: {l}")
    # Also check lxml/includes/libiconv or iconv.h existence
    ic_files = [n for n in names if "iconv" in n.lower()]
    print(f"=== lxml files matching 'iconv': {ic_files} ===")
    # Check lxml etree.cp312-win_amd64.pyd strings for libxml/libxslt/zlib URLs or XML_PARSE_NONET
    print("=== lxml lxml/includes/etree_defs.h & __init__.py summary ===")
    if "lxml/__init__.py" in names:
        print(zf.read("lxml/__init__.py").decode("utf-8", "replace")[:400])
    # Check lxml-6.2.1.dist-info/METADATA for iconv
    meta = zf.read("lxml-6.2.1.dist-info/METADATA").decode("utf-8", "replace")
    for i, l in enumerate(meta.splitlines(), 1):
        if re.search(r"iconv|libxml2|libxslt|zlib", l, re.I) and i <= 150:
            print(f"  METADATA L{i}: {l[:160]}")
