"""Size and licences of what one candidate installed. 'before' snapshots, 'after' prints the difference."""
import json, pathlib, site, sys
from importlib.metadata import distributions
SNAP = pathlib.Path(__file__).resolve().parent / "work" / "before.json"
def dists():
    out = {}
    for d in distributions():
        size = sum((d.locate_file(f).stat().st_size for f in (d.files or []) if d.locate_file(f).is_file()), 0)
        lic = d.metadata.get("License-Expression") or d.metadata.get("License") or "; ".join(c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier", []) if c.startswith("License ::")) or "unknown"
        out[d.metadata["Name"]] = (d.version, size, lic.strip().splitlines()[0][:60] if lic.strip() else "unknown")
    return out
if sys.argv[1] == "before":
    SNAP.parent.mkdir(exist_ok=True); SNAP.write_text(json.dumps(dists()))
else:
    old = json.loads(SNAP.read_text()); new = {k: v for k, v in dists().items() if k not in old}
    print(f"NEW PACKAGES: {len(new)}  TOTAL SIZE: {sum(v[1] for v in new.values())/1e6:.1f} MB")
    for k, (ver, size, lic) in sorted(new.items(), key=lambda kv: -kv[1][1]): print(f"{k}=={ver}\t{size/1e6:.1f} MB\t{lic}")
