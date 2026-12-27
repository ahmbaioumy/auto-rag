"""Extract only the configured SQLite database files from the pinned BIRD train zip on the GitHub runner.

Reuses scripts/bench/source.py (pinned URL, SHA-256 verification, zip64 range index, streaming inner zip).
The SQLite files stay on the runner (GitHub cache / 1-day artifact), never in the repo and never on this PC.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import source  # noqa: E402


def _extract_sqlite(inner: Path, databases: list[str], out: Path) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    found: dict[str, dict] = {}
    wanted = {f"{db}.sqlite": db for db in databases}
    with zipfile.ZipFile(inner) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or "__MACOSX" in name or Path(name).name.startswith("._"):
                continue
            base = Path(name).name
            if base not in wanted:
                continue
            db = wanted[base]
            if f"/{db}/" not in f"/{name}":
                continue
            target = out / f"{db}.sqlite"
            digest = hashlib.sha256()
            written = 0
            with archive.open(info) as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
            found[db] = {
                "database": db,
                "file": target.name,
                "bytes": written,
                "sha256": digest.hexdigest(),
            }
            print(f"SQLITE EXTRACTED {db}: {written} bytes sha256={found[db]['sha256']}", flush=True)
    missing = [db for db in databases if db not in found]
    if missing:
        raise RuntimeError(f"missing SQLite files in BIRD train archive: {missing}")
    return [found[db] for db in databases]


def fetch(databases: list[str], out: Path, work: Path, url: str = source.TRAIN["url"]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    existing = [db for db in databases if (out / f"{db}.sqlite").is_file() and (out / f"{db}.sqlite").stat().st_size > 0]
    if len(existing) == len(databases):
        print(f"SQLITE CACHE HIT: {existing}", flush=True)
        return 0
    print(f"reading archive index of {url}", flush=True)
    members = source.remote_members(url, source.TRAIN["bytes"])
    inner_info = source.member(members, source.TRAIN["inner"])
    inner = source.fetch_inner_zip(url, inner_info, work)
    try:
        manifest = _extract_sqlite(inner, databases, out)
    finally:
        inner.unlink(missing_ok=True)
    (out / "sqlite_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"SQLITE DONE {out}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract pinned BIRD train SQLite files on the runner")
    parser.add_argument("--databases", nargs="+", required=True)
    parser.add_argument("--out", type=Path, default=Path("bench-sqlite"))
    parser.add_argument("--work", type=Path, default=Path(".bench-sqlite-work"))
    parser.add_argument("--url", default=source.TRAIN["url"], help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    return fetch(args.databases, args.out, args.work, args.url)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
