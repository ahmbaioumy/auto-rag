import json
import pathlib
import sys
import urllib.parse
import urllib.request

manifest_path = pathlib.Path(
    r"C:\Users\lenovo\Desktop\Auto_RAG-g6\PROJECT_HQ\WORK_ORDERS\run-G6-depfix\g6_wheel_manifest.json"
)
data = json.loads(manifest_path.read_text(encoding="utf-8"))

headers = {"User-Agent": "python-urllib/3.12"}
mismatches = []
missing = []
results = []

for w in data["wheels"]:
    name = w["name"]
    version = w["version"]
    fname = w["file"]
    recomputed = w["sha256"]
    url = f"https://pypi.org/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        missing.append((name, version, fname, f"HTTP_ERROR: {e}"))
        results.append((name, version, fname, recomputed, None, url, "ERROR"))
        continue
    pub_hash = None
    for u in payload.get("urls", []):
        if u.get("filename") == fname:
            pub_hash = (u.get("digests") or {}).get("sha256")
            break
    if pub_hash is None:
        missing.append((name, version, fname, "filename not found in urls[]"))
        results.append((name, version, fname, recomputed, None, url, "NOT_FOUND"))
    else:
        match = pub_hash.lower() == recomputed.lower()
        if not match:
            mismatches.append((name, version, fname, recomputed, pub_hash, url))
        results.append((name, version, fname, recomputed, pub_hash, url, "MATCH" if match else "MISMATCH"))

match_count = sum(1 for r in results if r[6] == "MATCH")
print(f"TOTAL: {len(results)} | MATCH: {match_count} | MISMATCH: {len(mismatches)} | MISSING/ERR: {len(missing)}")
print("| # | Package | Version | Filename | Recomputed SHA-256 | Publisher SHA-256 | Match |")
print("|---:|---|---|---|---|---|---|")
for i, (name, version, fname, rec, pub, url, st) in enumerate(results, 1):
    print(f"| {i} | {name} | {version} | {fname} | {rec} | {pub} | {st} |")

if mismatches:
    print("\nMISMATCHES FOUND:")
    for m in mismatches:
        print(m)
    sys.exit(2)
if missing:
    print("\nMISSING/ERRORS:")
    for m in missing:
        print(m)
    sys.exit(3)

by_file = {r[2]: (r[4], r[5], r[6] == "MATCH") for r in results}
for w in data["wheels"]:
    pub_hash, source_url, is_match = by_file[w["file"]]
    w["publisher_hash"] = pub_hash
    w["source"] = source_url
    w["publisher_hash_status"] = "PyPI public JSON API urls[].digests.sha256"
    w["match"] = is_match

data["note_publisher_hashes"] = (
    "Publisher SHA-256 hashes verified read-only via PyPI public JSON API "
    "(https://pypi.org/pypi/<name>/<version>/json) urls[].digests.sha256 on 2026-12-22. "
    "No package files downloaded."
)
data["publisher_hash_mismatches"] = []
manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print(f"\nUPDATED: {manifest_path}")
