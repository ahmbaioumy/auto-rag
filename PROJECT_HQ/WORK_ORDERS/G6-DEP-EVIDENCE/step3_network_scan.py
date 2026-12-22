import re
import shutil
import tempfile
import zipfile
from pathlib import Path

WHEELS_DIR = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")
TARGETS = ["numpy", "lxml", "tokenizers", "onnxruntime"]

def find_wheel(prefix: str) -> Path:
    for w in sorted(WHEELS_DIR.glob("*.whl")):
        if w.name.lower().startswith(prefix.lower() + "-"):
            return w
    raise FileNotFoundError(prefix)

def grep_file(path: Path, pattern: str, max_hits: int = 20):
    rx = re.compile(pattern)
    hits = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return hits
    for i, line in enumerate(text.splitlines(), 1):
        if rx.search(line):
            hits.append((i, line.rstrip()[:200]))
            if len(hits) >= max_hits:
                break
    return hits

tmp = Path(tempfile.mkdtemp(prefix="g6_step3_"))
try:
    for t in TARGETS:
        w = find_wheel(t)
        d = tmp / t
        d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(w, "r") as zf:
            zf.extractall(d)
        print(f"==================== {t} ({w.name}) ====================")
        if t == "numpy":
            ds = d / "numpy" / "lib" / "_datasource.py"
            print(f"-- {ds.relative_to(d)} --")
            for ln, txt in grep_file(ds, r"urlopen|urllib|http://|https://|ftp://|class DataSource|def _open|def open\(", 40):
                print(f"  L{ln}: {txt}")
            # Also check any other urlopen/http/socket in numpy/*.py
            print("-- other numpy *.py referencing urllib/urlopen/socket --")
            for py in sorted(d.rglob("*.py")):
                if py == ds:
                    continue
                if "tests" in py.parts:
                    continue
                hs = grep_file(py, r"\burlopen\b|\bimport urllib\b|\bfrom urllib\b|\bimport socket\b|\bimport http\.client\b", 10)
                if hs:
                    print(f"  [{py.relative_to(d)}]")
                    for ln, txt in hs:
                        print(f"    L{ln}: {txt}")

        elif t == "lxml":
            print("-- lxml *.py / *.pyi referencing no_network / resolve_entities / load_dtd / dtd_validation / parse / fromstring --")
            for p in sorted(list(d.rglob("*.py")) + list(d.rglob("*.pyi"))):
                hs = grep_file(p, r"no_network|resolve_entities|load_dtd|huge_tree|dtd_validation|urllib|urlopen|socket|http://", 25)
                if hs:
                    print(f"  [{p.relative_to(d)}]")
                    for ln, txt in hs[:25]:
                        print(f"    L{ln}: {txt}")

        elif t == "tokenizers":
            for p in sorted(list(d.rglob("*.py")) + list(d.rglob("*.pyi"))):
                hs = grep_file(p, r"from_pretrained|from_file|from_str|from_buffer|huggingface|hf_hub|urllib|http|socket|__init__|Tokenizer", 40)
                if hs:
                    print(f"  [{p.relative_to(d)}]")
                    for ln, txt in hs[:40]:
                        print(f"    L{ln}: {txt}")

        elif t == "onnxruntime":
            init_py = d / "onnxruntime" / "__init__.py"
            print(f"-- {init_py.relative_to(d)} --")
            for ln, txt in grep_file(init_py, r"telemetry|disable_telemetry|enable_telemetry|preload_dlls|capi", 30):
                print(f"  L{ln}: {txt}")
            print("-- other onnxruntime *.py referencing telemetry / urllib / socket / http / download --")
            for py in sorted(d.rglob("*.py")):
                if py == init_py:
                    continue
                hs = grep_file(py, r"telemetry|disable_telemetry|enable_telemetry|\burlopen\b|\burllib\b|\bimport socket\b|\brequests\b", 15)
                if hs:
                    print(f"  [{py.relative_to(d)}]")
                    for ln, txt in hs:
                        print(f"    L{ln}: {txt}")
            # ThirdPartyNotices.txt telemetry lines
            tpn = next(d.rglob("ThirdPartyNotices.txt"), None)
            if tpn:
                print(f"-- {tpn.relative_to(d)} telemetry hits --")
                for ln, txt in grep_file(tpn, r"(?i)telemetry", 20):
                    print(f"  L{ln}: {txt}")
        print()
finally:
    shutil.rmtree(tmp, ignore_errors=True)
