import re
import zipfile
from pathlib import Path

WHEELS_DIR = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")
MODEL_README = Path(
    r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\models_cache"
    r"\models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"
    r"\snapshots\faf4aa4225822f3bc6376869cb1164e8e3feedd0\README.md"
)

SELECTED_12 = {
    "python-docx", "lxml", "openpyxl", "et-xmlfile", "pypdfium2",
    "onnxruntime", "flatbuffers", "numpy", "packaging", "protobuf",
    "tokenizers", "typing-extensions",
}

def norm_name(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()

def find_selected_wheels():
    res = []
    for w in sorted(WHEELS_DIR.glob("*.whl"), key=lambda p: p.name.lower()):
        with zipfile.ZipFile(w, "r") as zf:
            meta_name = next((n for n in zf.namelist() if n.endswith(".dist-info/METADATA")), None)
            if not meta_name:
                continue
            meta = zf.read(meta_name).decode("utf-8", errors="replace")
            name = ver = lic = lic_expr = None
            classifiers = []
            for line in meta.splitlines():
                if line == "":
                    break
                if line.startswith("Name:") and name is None:
                    name = line.split(":", 1)[1].strip()
                elif line.startswith("Version:") and ver is None:
                    ver = line.split(":", 1)[1].strip()
                elif line.startswith("License:") and lic is None:
                    lic = line.split(":", 1)[1].strip()
                elif line.startswith("License-Expression:") and lic_expr is None:
                    lic_expr = line.split(":", 1)[1].strip()
                elif line.startswith("Classifier:") and "License" in line:
                    classifiers.append(line.split(":", 1)[1].strip())
            if norm_name(name or "") in SELECTED_12:
                lic_files = [
                    n for n in zf.namelist()
                    if any(k in n.lower() for k in ("license", "licence", "notice", "copying", "authors", "thirdparty"))
                ]
                res.append((name, ver, w, lic, lic_expr, classifiers, lic_files))
    return res

wheels = find_selected_wheels()
print(f"Found {len(wheels)} selected wheels\n")
for name, ver, w, lic, lic_expr, classifiers, lic_files in wheels:
    print(f"=== {name} {ver} ({w.name}) ===")
    print(f"  License: {lic}")
    print(f"  License-Expression: {lic_expr}")
    print(f"  License Classifiers: {classifiers}")
    print(f"  License/Notice files ({len(lic_files)}):")
    for lf in lic_files:
        print(f"    - {lf}")
    print()

print("=== MODEL README.md ===")
print(MODEL_README.read_text(encoding="utf-8", errors="replace"))
