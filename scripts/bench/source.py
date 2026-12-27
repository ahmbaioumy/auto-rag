"""Core bench step 1: BIRD train metadata artifact (schema, column descriptions, questions and SQL; no table rows).

Downloads the pinned public BIRD train archive on the runner (Aliyun OSS, CC BY-SA 4.0), verifies
its SHA-256, reads train.json / train_tables.json and the database_description CSV files of five
business databases from the nested archive, and writes bench-source/<db>/{schema,descriptions,questions}.json.
The SQLite database files are never extracted and no table rows are written.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import shutil
import struct
import sys
import urllib.request
import zipfile
import zlib
from pathlib import Path

TRAIN = {
    "url": "https://bird-bench.oss-cn-beijing.aliyuncs.com/train.zip",
    "sha256": "66e9e3115b59559554013aa3b124156249f30437a6b4e4f96de3d2dfb5ae8cbc",
    "bytes": 8919543554,
    "licence": "CC BY-SA 4.0",
    "attribution": "BIRD-SQL (Li et al., NeurIPS 2023), https://bird-bench.github.io/",
    "inner": "train/train_databases.zip",
    "questions": "train/train.json",
    "tables": "train/train_tables.json",
}
DATABASES = ("car_retails", "beer_factory", "books", "movie_platform", "superstore")
MIN_QUESTIONS = 15
MIN_TABLES = 3
MIN_LINKED_TABLES = 3
CHUNK = 1 << 20
AGENT = {"User-Agent": "core-bench-source"}
SIG_LOCAL = b"PK\x03\x04"
SIG_CENTRAL = b"PK\x01\x02"
SIG_EOCD = b"PK\x05\x06"
SIG_EOCD64 = b"PK\x06\x06"
SIG_LOCATOR = b"PK\x06\x07"


def _range(url: str, start: int, end: int, timeout: int = 120) -> bytes:
    if start > end:
        return b""
    request = urllib.request.Request(url, headers={**AGENT, "Range": f"bytes={start}-{end}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 206:
            raise RuntimeError(f"range request refused: HTTP {response.status} for bytes {start}-{end}")
        data = response.read()
    expected = end - start + 1
    if len(data) != expected:
        raise RuntimeError(f"short range response: got {len(data)} bytes, wanted {expected}")
    return data


def _zip64_values(extra: bytes) -> list[int]:
    offset = 0
    while offset + 4 <= len(extra):
        tag, length = struct.unpack_from("<HH", extra, offset)
        value = extra[offset + 4:offset + 4 + length]
        offset += 4 + length
        if tag == 0x0001:
            return list(struct.unpack("<" + "Q" * (len(value) // 8), value[:len(value) // 8 * 8]))
    return []


def remote_members(url: str, size: int) -> dict[str, dict]:
    """Central-directory index of a remote ZIP (ZIP64 aware), read with small range requests."""
    tail_len = min(size, 1 << 20)
    tail = _range(url, size - tail_len, size - 1)
    eocd_at = tail.rfind(SIG_EOCD)
    if eocd_at < 0:
        raise RuntimeError("ZIP end-of-central-directory record not found")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment = struct.unpack_from("<4sHHHHIIH", tail, eocd_at)
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF or disk == 0xFFFF:
        loc_at = tail.rfind(SIG_LOCATOR, 0, eocd_at)
        if loc_at < 0:
            raise RuntimeError("ZIP64 locator not found")
        _, _, eocd64_off, _ = struct.unpack_from("<4sIQI", tail, loc_at)
        if eocd64_off >= size - tail_len:
            record = tail[eocd64_off - (size - tail_len):eocd64_off - (size - tail_len) + 56]
        else:
            record = _range(url, eocd64_off, eocd64_off + 55)
        if len(record) < 56 or record[:4] != SIG_EOCD64:
            raise RuntimeError("ZIP64 end-of-central-directory record not found")
        _, _, _, _, _, _, n_disk, n_total, cd_size, cd_off = struct.unpack("<4sQHHIIQQQQ", record)
    central = _range(url, cd_off, cd_off + cd_size - 1)
    members: dict[str, dict] = {}
    pos = 0
    while pos + 46 <= len(central):
        fields = struct.unpack_from("<4sHHHHHHIIIHHHHHII", central, pos)
        if fields[0] != SIG_CENTRAL:
            raise RuntimeError(f"bad central-directory entry at offset {pos}")
        method, flags = fields[4], fields[3]
        crc, csize, usize = fields[7], fields[8], fields[9]
        nlen, elen, clen = fields[10], fields[11], fields[12]
        local_off = fields[16]
        name_bytes = central[pos + 46:pos + 46 + nlen]
        extra = central[pos + 46 + nlen:pos + 46 + nlen + elen]
        name = name_bytes.decode("utf-8" if flags & 0x800 else "cp437", "replace")
        if usize == 0xFFFFFFFF or csize == 0xFFFFFFFF or local_off == 0xFFFFFFFF:
            values = _zip64_values(extra)
            index = 0
            if usize == 0xFFFFFFFF:
                usize = values[index]
                index += 1
            if csize == 0xFFFFFFFF:
                csize = values[index]
                index += 1
            if local_off == 0xFFFFFFFF:
                local_off = values[index]
        members[name] = {"name": name, "method": method, "flags": flags, "crc": crc,
                         "csize": csize, "usize": usize, "local_offset": local_off}
        pos += 46 + nlen + elen + clen
    return members


def member(members: dict[str, dict], suffix: str) -> dict:
    matches = [m for name, m in members.items() if name == suffix or name.endswith("/" + suffix)
               and "__MACOSX" not in name and not Path(name).name.startswith("._")]
    exact = [m for m in matches if m["name"] == suffix]
    chosen = exact or matches
    if len(chosen) != 1:
        raise RuntimeError(f"expected one ZIP member {suffix}, found {[m['name'] for m in chosen]}")
    return chosen[0]


def data_offset(url: str, info: dict) -> int:
    head = _range(url, info["local_offset"], info["local_offset"] + 29)
    if head[:4] != SIG_LOCAL:
        raise RuntimeError(f"bad local header for {info['name']}")
    nlen, elen = struct.unpack_from("<HH", head, 26)
    return info["local_offset"] + 30 + nlen + elen


def fetch_member(url: str, info: dict) -> bytes:
    start = data_offset(url, info)
    compressed = _range(url, start, start + info["csize"] - 1)
    if info["method"] == 0:
        raw = compressed
    elif info["method"] == 8:
        raw = zlib.decompress(compressed, -15)
    else:
        raise RuntimeError(f"unsupported compression {info['method']} for {info['name']}")
    if len(raw) != info["usize"] or zlib.crc32(raw) & 0xFFFFFFFF != info["crc"]:
        raise RuntimeError(f"member check failed for {info['name']}")
    return raw


def fetch_inner_zip(url: str, inner_info: dict, work_dir: Path) -> Path:
    """One streaming pass over train.zip: check its SHA-256 and write the decompressed inner archive."""
    inner_start = data_offset(url, inner_info)
    inner_end = inner_start + inner_info["csize"]
    target = work_dir / "train_databases.zip"
    free = shutil.disk_usage(work_dir).free
    need = inner_info["usize"] + (256 << 20)
    if free < need:
        raise RuntimeError(f"not enough free disk: {free} bytes free, need about {need}")
    inflater = zlib.decompressobj(-15) if inner_info["method"] == 8 else None
    digest = hashlib.sha256()
    inner_crc = 0
    written = 0
    position = 0
    request = urllib.request.Request(url, headers=AGENT)
    try:
        with urllib.request.urlopen(request, timeout=300) as response, target.open("wb") as out:
            length = response.headers.get("Content-Length")
            if length and int(length) != TRAIN["bytes"]:
                raise RuntimeError(f"train.zip size {length} != pinned {TRAIN['bytes']}")
            while True:
                block = response.read(CHUNK)
                if not block:
                    break
                block_start = position
                position += len(block)
                digest.update(block)
                left = max(block_start, inner_start)
                right = min(position, inner_end)
                if left < right:
                    part = block[left - block_start:right - block_start]
                    if inflater is not None:
                        raw = inflater.decompress(part)
                    else:
                        raw = part
                    if raw:
                        out.write(raw)
                        written += len(raw)
                        inner_crc = zlib.crc32(raw, inner_crc)
            if inflater is not None:
                tail = inflater.flush()
                if tail:
                    out.write(tail)
                    written += len(tail)
                    inner_crc = zlib.crc32(tail, inner_crc)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    if position != TRAIN["bytes"]:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"downloaded {position} bytes, expected {TRAIN['bytes']}")
    got = digest.hexdigest()
    if got != TRAIN["sha256"].lower():
        target.unlink(missing_ok=True)
        raise RuntimeError(f"train.zip SHA-256 mismatch: {got}")
    if written != inner_info["usize"] or (inner_crc & 0xFFFFFFFF) != inner_info["crc"]:
        target.unlink(missing_ok=True)
        raise RuntimeError("inner train_databases.zip size or CRC mismatch")
    print(f"train.zip checked: sha256 {got}, bytes {position}; inner {written}", flush=True)
    return target


def linked_table_count(entry: dict) -> int:
    columns = entry.get("column_names_original") or []
    tables: set[int] = set()
    for pair in entry.get("foreign_keys") or []:
        for column_index in pair:
            if 0 <= column_index < len(columns):
                tables.add(columns[column_index][0])
    return len({t for t in tables if 0 <= t < len(entry.get("table_names_original") or [])})


def parse_descriptions(inner: Path, databases: tuple[str, ...]) -> dict[str, dict[str, list[dict]]]:
    found: dict[str, dict[str, list[dict]]] = {db: {} for db in databases}
    with zipfile.ZipFile(inner) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or "__MACOSX" in name or Path(name).name.startswith("._"):
                continue
            parts = name.split("/")
            if "database_description" not in parts:
                continue
            if not name.lower().endswith(".csv"):
                continue
            db = next((d for d in databases if d in parts), None)
            if db is None:
                continue
            raw = archive.read(info)
            text = raw.decode("utf-8-sig", "replace")
            reader = csv.DictReader(io.StringIO(text, newline=""))
            rows = []
            for row in reader:
                clean = {str(k).strip(): ("" if v is None else str(v)) for k, v in row.items() if k is not None}
                if any(value.strip() for value in clean.values()):
                    rows.append(clean)
            found[db][Path(name).stem] = rows
    return found


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def build(out: Path, work: Path, url: str = TRAIN["url"]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    print(f"reading archive index of {url} ({TRAIN['bytes']} bytes)", flush=True)
    members = remote_members(url, TRAIN["bytes"])
    inner_info = member(members, TRAIN["inner"])
    questions_raw = json.loads(fetch_member(url, member(members, TRAIN["questions"])).decode("utf-8"))
    tables_raw = json.loads(fetch_member(url, member(members, TRAIN["tables"])).decode("utf-8"))
    tables_by_db = {entry.get("db_id"): entry for entry in tables_raw}
    questions_by_db: dict[str, list[dict]] = {db: [] for db in DATABASES}
    for item in questions_raw:
        if item.get("db_id") in questions_by_db:
            questions_by_db[item["db_id"]].append(item)
    inner = fetch_inner_zip(url, inner_info, work)
    try:
        descriptions = parse_descriptions(inner, DATABASES)
    finally:
        inner.unlink(missing_ok=True)
    manifest_databases = []
    for db in DATABASES:
        schema = tables_by_db.get(db)
        if schema is None:
            raise RuntimeError(f"{db}: missing from train_tables.json")
        questions = sorted(questions_by_db[db], key=lambda q: (q.get("question_id") is None,
                                                               q.get("question_id", 0), q.get("question", "")))
        tables = len(schema.get("table_names_original") or [])
        linked = linked_table_count(schema)
        desc = descriptions.get(db) or {}
        if tables < MIN_TABLES:
            raise RuntimeError(f"{db}: only {tables} tables")
        if linked < MIN_LINKED_TABLES:
            raise RuntimeError(f"{db}: only {linked} linked tables")
        if len(questions) < MIN_QUESTIONS:
            raise RuntimeError(f"{db}: only {len(questions)} questions")
        if not desc:
            raise RuntimeError(f"{db}: no database_description CSV files found")
        for item in questions:
            if not item.get("question") or not item.get("SQL"):
                raise RuntimeError(f"{db}: question without question or SQL text")
        folder = out / db
        write_json(folder / "schema.json", schema)
        write_json(folder / "descriptions.json", desc)
        write_json(folder / "questions.json", questions)
        manifest_databases.append({"db_id": db, "tables": tables, "linked_tables": linked,
                                   "questions": len(questions), "described_tables": len(desc)})
        print(f"BENCH SOURCE {db}: tables={tables} linked={linked} questions={len(questions)} "
              f"described_tables={len(desc)}", flush=True)
    manifest = {
        "artifact": "bench-source",
        "made": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "contains": "schema, column descriptions, all questions with their SQL; no table rows",
        "source": {"name": "BIRD train", "url": url, "sha256": TRAIN["sha256"], "bytes": TRAIN["bytes"],
                   "licence": TRAIN["licence"], "attribution": TRAIN["attribution"],
                   "inner_archive": TRAIN["inner"], "verified_sha256": True},
        "databases": manifest_databases,
    }
    write_json(out / "manifest.json", manifest)
    print(f"BENCH SOURCE DONE {out}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the bench-source artifact from BIRD train on the runner")
    parser.add_argument("--out", type=Path, default=Path("bench-source"))
    parser.add_argument("--work", type=Path, default=Path(".bench-source-work"))
    parser.add_argument("--url", default=TRAIN["url"], help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    return build(args.out, args.work, args.url)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
