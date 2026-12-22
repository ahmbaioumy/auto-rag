import hashlib
import json
import os
import re
import zipfile
from pathlib import Path

WHEELS_DIR = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\wheels")
MODEL_DIR = Path(
    r"C:\Users\lenovo\AppData\Local\Temp\g6-measure\models_cache"
    r"\models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"
)
SNAPSHOT_ID = "faf4aa4225822f3bc6376869cb1164e8e3feedd0"
SNAPSHOT_DIR = MODEL_DIR / "snapshots" / SNAPSHOT_ID
MEASURE_RESULT = Path(
    r"C:\Users\lenovo\Desktop\Auto_RAG\PROJECT_HQ\WORK_ORDERS\run-G6-measure\attempt-1\result.json"
)
OUT_DIR = Path(r"C:\Users\lenovo\Desktop\Auto_RAG-g6\PROJECT_HQ\WORK_ORDERS\run-G6-depfix")

SELECTED_12 = {
    "python-docx", "lxml", "openpyxl", "et-xmlfile", "pypdfium2",
    "onnxruntime", "flatbuffers", "numpy", "packaging", "protobuf",
    "tokenizers", "typing-extensions",
}

def norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def parse_wheel_meta(whl_path: Path):
    name, version = None, None
    has_record = False
    with zipfile.ZipFile(whl_path, "r") as zf:
        names = zf.namelist()
        for n in names:
            if n.endswith(".dist-info/METADATA"):
                data = zf.read(n).decode("utf-8", errors="replace")
                for line in data.splitlines():
                    if line.startswith("Name:") and name is None:
                        name = line.split(":", 1)[1].strip()
                    elif line.startswith("Version:") and version is None:
                        version = line.split(":", 1)[1].strip()
                    elif line == "":
                        break
            elif n.endswith(".dist-info/RECORD"):
                has_record = True
    return name, version, has_record

# Check for any offline .sha256 or index json files in g6-measure
g6_measure_root = Path(r"C:\Users\lenovo\AppData\Local\Temp\g6-measure")
offline_hash_files = []
for p in g6_measure_root.iterdir():
    if p.is_file() and (p.suffix in (".sha256", ".json") or "sha" in p.name.lower() or "index" in p.name.lower()):
        offline_hash_files.append(p.name)

# Parse prior recorded hashes from result.json (for comparison / mismatch reporting)
prior_hashes = {}
if MEASURE_RESULT.exists():
    mr = json.loads(MEASURE_RESULT.read_text(encoding="utf-8"))
    msg = mr.get("finalMessage", "")
    for m in re.finditer(r"`([A-Za-z0-9_.\-]+\.whl)`\s*\|\s*[^|]+\|\s*[^|]+\|\s*[^|]+\|\s*`([0-9A-Fa-f]+)`", msg):
        prior_hashes[m.group(1)] = m.group(2).lower()
    for m in re.finditer(r"`(models--Qdrant--[^`]+)`\s*\|\s*[^|]+\|\s*`([0-9A-Fa-f]+)`", msg):
        prior_hashes[m.group(1)] = m.group(2).lower()

wheels = sorted(WHEELS_DIR.glob("*.whl"), key=lambda p: p.name.lower())
print(f"Offline hash/index files in g6-measure root: {offline_hash_files}")
print(f"Found {len(wheels)} wheels in {WHEELS_DIR}")

wheel_entries = []
bad_len = []
prior_mismatches = []

for w in wheels:
    name, version, has_record = parse_wheel_meta(w)
    digest = sha256_file(w)
    ok_len = (len(digest) == 64 and bool(re.fullmatch(r"[0-9a-f]{64}", digest)))
    if not ok_len:
        bad_len.append(w.name)
    prior = prior_hashes.get(w.name)
    prior_match = (prior == digest) if prior is not None else None
    if prior is not None and not prior_match:
        prior_mismatches.append((w.name, len(prior), prior, digest))
    wheel_entries.append({
        "name": name,
        "version": version,
        "file": w.name,
        "size": w.stat().st_size,
        "sha256": digest,
        "sha256_len": len(digest),
        "selected": norm_name(name or "") in SELECTED_12,
        "has_internal_record": has_record,
        "publisher_hash": None,
        "publisher_hash_status": "publisher hash not available offline",
        "match": None,
        "prior_measurement_hash": prior,
        "prior_measurement_hash_len": len(prior) if prior else None,
        "prior_measurement_match": prior_match,
    })

# Model snapshot files + check offline tree/metadata json
tree_file = MODEL_DIR / "trees" / f"{SNAPSHOT_ID}.json"
meta_file = MODEL_DIR / "files_metadata.json"
tree_info = {}
if tree_file.exists():
    tree_data = json.loads(tree_file.read_text(encoding="utf-8"))
    if isinstance(tree_data, dict):
        print(f"Model tree json keys: {list(tree_data.keys())}")
        files_map = tree_data.get("files")
        if isinstance(files_map, dict):
            tree_info = files_map
            print(f"Model tree json files entries: {len(tree_info)}")
    elif isinstance(tree_data, list):
        print(f"Model tree json entries: {len(tree_data)}")
        for item in tree_data:
            if isinstance(item, dict) and "path" in item:
                tree_info[item["path"]] = item

meta_info = {}
if meta_file.exists():
    meta_data = json.loads(meta_file.read_text(encoding="utf-8"))
    print(f"Model files_metadata.json keys: {list(meta_data.keys()) if isinstance(meta_data, dict) else type(meta_data).__name__}")

model_files = sorted(SNAPSHOT_DIR.iterdir(), key=lambda p: p.name.lower())
print(f"Found {len(model_files)} model snapshot files in {SNAPSHOT_DIR}")
model_entries = []
model_prior_mismatches = []
for mf in model_files:
    digest = sha256_file(mf)
    ok_len = (len(digest) == 64 and bool(re.fullmatch(r"[0-9a-f]{64}", digest)))
    if not ok_len:
        bad_len.append(mf.name)
    rel_key = f"models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q\\snapshots\\{SNAPSHOT_ID}\\{mf.name}"
    prior = prior_hashes.get(rel_key)
    prior_match = (prior == digest) if prior is not None else None
    if prior is not None and not prior_match:
        model_prior_mismatches.append((mf.name, len(prior), prior, digest))
    ti = tree_info.get(mf.name, {})
    pub_sha = ti.get("lfs_sha256") if isinstance(ti, dict) else None
    if pub_sha:
        pub_sha = pub_sha.lower()
        pub_status = "offline HF trees JSON lfs_sha256"
        pub_match = (pub_sha == digest)
    else:
        pub_status = "publisher hash not available offline (no lfs_sha256; git blob_id is sha1)"
        pub_match = None
    model_entries.append({
        "name": "Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q",
        "snapshot": SNAPSHOT_ID,
        "file": mf.name,
        "size": mf.stat().st_size,
        "sha256": digest,
        "sha256_len": len(digest),
        "publisher_hash": pub_sha,
        "publisher_hash_status": pub_status,
        "match": pub_match,
        "prior_measurement_hash": prior,
        "prior_measurement_match": prior_match,
    })

manifest = {
    "generated_by": "run-G6-depfix/step1_hashes.py",
    "offline_only": True,
    "wheels_dir": str(WHEELS_DIR),
    "wheel_count": len(wheel_entries),
    "selected_wheel_count": sum(1 for e in wheel_entries if e["selected"]),
    "selected_compressed_bytes": sum(e["size"] for e in wheel_entries if e["selected"]),
    "all_wheels_compressed_bytes": sum(e["size"] for e in wheel_entries),
    "note_publisher_hashes": (
        "No PyPI index JSON or .sha256 files exist offline in g6-measure. "
        "Wheel dist-info/RECORD files contain internal per-member hashes, not the publisher hash of the .whl archive itself. "
        "Therefore publisher_hash is null ('publisher hash not available offline') for all 35 wheels."
    ),
    "wheels": wheel_entries,
    "model_dir": str(SNAPSHOT_DIR),
    "model_file_count": len(model_entries),
    "model_total_bytes": sum(e["size"] for e in model_entries),
    "model_files": model_entries,
    "prior_measurement_mismatches": [
        {"file": f, "prior_len": pl, "prior": p, "recomputed": r}
        for (f, pl, p, r) in prior_mismatches
    ],
    "model_prior_mismatches": [
        {"file": f, "prior_len": pl, "prior": p, "recomputed": r}
        for (f, pl, p, r) in model_prior_mismatches
    ],
}

OUT_DIR.mkdir(parents=True, exist_ok=True)
out_path = OUT_DIR / "g6_wheel_manifest.json"
out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

print(f"Bad sha256 length count: {len(bad_len)}")
print(f"Selected wheels: {manifest['selected_wheel_count']} ({manifest['selected_compressed_bytes']:,} bytes compressed)")
print(f"All wheels: {manifest['wheel_count']} ({manifest['all_wheels_compressed_bytes']:,} bytes compressed)")
print(f"Model snapshot files: {manifest['model_file_count']} ({manifest['model_total_bytes']:,} bytes)")
print(f"Prior measurement mismatches (wheels): {len(prior_mismatches)}")
for f, pl, p, r in prior_mismatches:
    print(f"  MISMATCH {f}: prior_len={pl} prior={p} recomputed={r}")
print(f"Prior measurement mismatches (model): {len(model_prior_mismatches)}")
print(f"Model publisher lfs.oid matches:")
for me in model_entries:
    print(f"  {me['file']}: pub={me['publisher_hash']} match={me['match']} ({me['publisher_hash_status']})")
print(f"Wrote {out_path}")
