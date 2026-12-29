"""links1: fetch public practice databases (catalogue pins; the other databases of the same pinned archive) and count base and tree.

    python scripts/links/run.py <base checkout> <database> [...]     writes links-output/{base,tree}-<first database>.json"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "catalog"), str(ROOT)]

import prove  # noqa: E402


def fetch(name: str) -> Path:
    spec = prove.read("databases.yaml")
    if name in spec["sources"] or name in spec["bird"]["databases"]:
        return prove.database(name)
    bird, inner = spec["bird"], prove.DATA / "dev_databases.zip"
    if not inner.is_file():
        with zipfile.ZipFile(prove.fetch(bird["url"], prove.DATA / "dev.zip", bird["zip_sha256"])) as outer:
            with outer.open(bird["inner"]) as source, inner.open("wb") as out:
                shutil.copyfileobj(source, out, prove.BLOCK)
    target = prove.DATA / f"{name}.sqlite"
    with zipfile.ZipFile(inner) as archive:
        member = next(i for i in archive.namelist() if i.endswith(f"{name}/{name}.sqlite") and "__MACOSX" not in i)
        with archive.open(member) as source, target.open("wb") as out:
            shutil.copyfileobj(source, out, prove.BLOCK)
    return target


def main() -> None:
    base, names = Path(sys.argv[1]).resolve(), sys.argv[2:]
    paths = [str(fetch(name)) for name in names]
    out = ROOT / "links-output"
    out.mkdir(exist_ok=True)
    for label, checkout in (("tree", ROOT), ("base", base)):
        print("=====", label, flush=True)
        subprocess.run([sys.executable, "-u", str(ROOT / "scripts" / "links" / "count.py"),
                        str(out / f"{label}-{names[0]}.json"), *paths], cwd=checkout, check=True)


if __name__ == "__main__":
    main()
