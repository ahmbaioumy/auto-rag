#!/usr/bin/env python3
"""Check that the released v6.4 ZIP contains only byte-identical kit files."""
from __future__ import annotations

import io
import struct
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE_PATH = "AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip"
SOURCE_ROOT = "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/"
MEMBER_PREFIX = "auto_rag_v6_4_agent_kit/"
EOCD = b"PK\x05\x06"


class CheckError(Exception):
    pass


def git_bytes(*args: str) -> bytes:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if result.returncode:
        raise CheckError(f"git {' '.join(args[:2])} failed (exit {result.returncode})")
    return result.stdout


def source_paths(ref: str) -> set[bytes]:
    result = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "--name-only", ref],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise CheckError(f"could not list member sources in {ref}")
    return {path for path in result.stdout.split(b"\0") if path}


def source_bytes(ref: str, relpath: str, paths: set[bytes]) -> bytes | None:
    repo_path = f"{SOURCE_ROOT}{relpath}"
    if repo_path.encode("utf-8") not in paths:
        return None
    return git_bytes("show", f"{ref}:{repo_path}")


def validate_records(payload: bytes, archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    end = payload.rfind(EOCD)
    if end < 0 or end + 22 > len(payload):
        raise ValueError("missing or truncated end record")
    signature, disk, cd_disk, disk_entries, entries, cd_size, cd_offset, comment_len = struct.unpack_from(
        "<4s4H2LH", payload, end
    )
    if signature != EOCD or comment_len != 0 or end + 22 + comment_len != len(payload):
        raise ValueError("archive comment or trailing bytes are present")
    if disk != 0 or cd_disk != 0 or disk_entries != entries or cd_offset + cd_size != end:
        raise ValueError("multi-disk, prefixed, or gapped archive records are not allowed")
    infos = archive.infolist()
    if not infos or min(info.header_offset for info in infos) != 0:
        raise ValueError("bytes before the first member or an empty archive are not allowed")
    names = [info.orig_filename for info in infos]
    if len(names) != len(set(names)):
        raise ValueError("duplicate member name")
    for info in infos:
        name = info.orig_filename
        pure = PurePosixPath(name)
        if (
            info.comment
            or "\x00" in name
            or "\\" in name
            or pure.is_absolute()
            or ".." in pure.parts
            or ":" in name
            or info.is_dir()
            or not name.startswith(MEMBER_PREFIX)
            or not name[len(MEMBER_PREFIX) :]
        ):
            raise ValueError(f"unsafe or unexpected member path: {name!r}")
    return infos


def check(branch: str, blob: str) -> int:
    git_bytes("rev-parse", "--verify", branch)
    payload = git_bytes("cat-file", "blob", blob)
    differences: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            infos = validate_records(payload, archive)
            if archive.comment:
                raise ValueError("archive comment is not allowed")
            refs = [branch]
            origin_probe = subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", "origin/master"],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if origin_probe.returncode == 0:
                refs.append("origin/master")
            elif origin_probe.returncode != 1:
                raise CheckError("could not resolve origin/master")
            paths_by_ref = {ref: source_paths(ref) for ref in refs}
            for info in infos:
                relpath = info.orig_filename[len(MEMBER_PREFIX) :]
                member_data = archive.read(info)
                matches = False
                for ref in refs:
                    candidate = source_bytes(ref, relpath, paths_by_ref[ref])
                    if candidate is not None and candidate == member_data:
                        matches = True
                        break
                if not matches:
                    differences.append(relpath)
    except (zipfile.BadZipFile, RuntimeError, ValueError, struct.error) as error:
        print(f"KIT ZIP INVALID: {error}", file=sys.stderr)
        return 1
    if differences:
        for path in sorted(set(differences)):
            print(f"KIT ZIP DIFFERING MEMBER: {path}", file=sys.stderr)
        return 1
    print(f"KIT ZIP OK: {ARCHIVE_PATH} ({len(infos)} members)")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: check_kit_zip.py <branch-ref> <archive-blob-id>", file=sys.stderr)
        return 2
    try:
        return check(argv[1], argv[2])
    except CheckError as error:
        print(f"KIT ZIP CHECK ERROR: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"KIT ZIP CHECK ERROR: {type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
