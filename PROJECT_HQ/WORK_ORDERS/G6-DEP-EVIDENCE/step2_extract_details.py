import re
import zipfile
from pathlib import Path

WHEELS_DIR = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")

def find_wheel(prefix: str) -> Path:
    for w in sorted(WHEELS_DIR.glob("*.whl")):
        if w.name.lower().startswith(prefix.lower() + "-"):
            return w
    raise FileNotFoundError(prefix)

def show_member(whl_prefix: str, member: str, max_lines: int = 200):
    w = find_wheel(whl_prefix)
    with zipfile.ZipFile(w, "r") as zf:
        data = zf.read(member).decode("utf-8", errors="replace")
        lines = data.splitlines()
        print(f"=== {whl_prefix} ! {member} ({len(lines)} lines) ===")
        for i, l in enumerate(lines[:max_lines], 1):
            print(f"{i:4d}: {l}")
        if len(lines) > max_lines:
            print(f"... ({len(lines) - max_lines} more lines)")
        print()

# 1. lxml LICENSES.txt & LICENSE.txt
show_member("lxml", "lxml-6.2.1.dist-info/licenses/LICENSES.txt", 120)

# 2. numpy main LICENSE.txt + check bundled openblas / msvcp140 notices
show_member("numpy", "numpy-2.5.5.dist-info/licenses/LICENSE.txt", 60)

# 3. onnxruntime ThirdPartyNotices.txt summary (extract section headers / numbered entries)
w_ort = find_wheel("onnxruntime")
with zipfile.ZipFile(w_ort, "r") as zf:
    tpn = zf.read("onnxruntime/ThirdPartyNotices.txt").decode("utf-8", errors="replace")
    lines = tpn.splitlines()
    print(f"=== onnxruntime ! onnxruntime/ThirdPartyNotices.txt ({len(lines)} lines) ===")
    # Find component headings (lines starting with '## ', or numbered 'N. ', or '---' separators)
    headings = []
    for i, l in enumerate(lines, 1):
        s = l.strip()
        if re.match(r"^(#{1,4}\s+.+|\d+\.\s+\S.{2,80}|[A-Z][A-Za-z0-9._\- /+]{2,60}\s+v?\d+\.\d+.*)$", s):
            if len(s) < 100 and not s.startswith(("1. ", "2. ", "3. ", "4. ", "5. ", "6. ", "7. ", "8. ", "9. ")) or re.match(r"^\d+\.\s+[A-Z]", s):
                headings.append((i, s))
    # Also find Microsoft telemetry / license blocks
    for i, l in enumerate(lines, 1):
        if "telemetry" in l.lower() or "microsoft" in l.lower() and ("notice" in l.lower() or "client" in l.lower()):
            print(f"  [keyword L{i}] {l.strip()[:140]}")
    print(f"  Total candidate headings: {len(headings)}")
    # Print lines matching component separators (==== or ----) or '%% '
    pct = [(i, l.strip()) for i, l in enumerate(lines, 1) if l.strip().startswith("%% ") or "NOTICES AND INFORMATION" in l]
    print(f"  '%%' notice headers ({len(pct)}):")
    for i, s in pct[:80]:
        print(f"    L{i}: {s[:140]}")
    print()

# 4. pypdfium2 BUILD_LICENSES first line of each file
w_pdf = find_wheel("pypdfium2")
with zipfile.ZipFile(w_pdf, "r") as zf:
    print("=== pypdfium2 notice files first non-empty line ===")
    for n in sorted(zf.namelist()):
        if "dist-info/licenses/" in n and not n.endswith("/"):
            txt = zf.read(n).decode("utf-8", errors="replace")
            first = next((l.strip()[:120] for l in txt.splitlines() if l.strip()), "(empty)")
            print(f"  {n.split('dist-info/licenses/', 1)[1]}: {first}")
    print()

# 5. protobuf LICENSE head
show_member("protobuf", "protobuf-7.37.1.dist-info/LICENSE", 40)

# 6. Check if lxml mentions iconv version anywhere in wheel
w_lxml = find_wheel("lxml")
with zipfile.ZipFile(w_lxml, "r") as zf:
    print("=== lxml iconv version search in wheel text/metadata/source ===")
    for n in zf.namelist():
        if n.lower().endswith((".txt", ".rst", ".md", ".py", ".h", ".c", "metadata")):
            txt = zf.read(n).decode("utf-8", errors="replace")
            for i, l in enumerate(txt.splitlines(), 1):
                if re.search(r"iconv|libxml2|libxslt|zlib", l, re.I) and re.search(r"\d+\.\d+", l):
                    if len(l) < 180:
                        print(f"  {n}:L{i}: {l.strip()}")
