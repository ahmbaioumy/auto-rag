"""The licence list of the portable folder of the reading program, and the check that it holds only permissive parts.
Standard library only.

`write <folder>` (GitHub build): writes licences/files.json (file, part, licence, SHA-256) and prints what the program
loads. `problems(folder)` (test): what is wrong with a folder; an empty list means every file is named, its hash fits,
its licence is allowed and the program loads nothing but Windows itself."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

ALLOWED = frozenset({"Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "MIT", "Zlib"})
PARTS = {  # file -> (part, licence); a file that is not named here is refused
    "tesseract.exe": ("Tesseract 5.5.0 with Leptonica 1.85.0 built in", "Apache-2.0"),
    "tessdata/eng.traineddata": ("tessdata_fast 4.1.0", "Apache-2.0"),
    "tessdata/ara.traineddata": ("tessdata_fast 4.1.0", "Apache-2.0"),
    "licences/tesseract.LICENSE.txt": ("licence text of Tesseract", "Apache-2.0"),
    "licences/leptonica.LICENSE.txt": ("licence text of Leptonica", "BSD-2-Clause"),
}
LIST = "licences/files.json"
MANIFEST = "manifest.sha256.json"
# Windows' own libraries the program may load; anything else would have to be in the folder, with a licence
SYSTEM = ("kernel32.dll", "advapi32.dll", "user32.dll", "ws2_32.dll", "shell32.dll", "ole32.dll", "bcrypt.dll")
COPYLEFT = (b"GNU General Public License", b"GNU Lesser General Public", b"GNU Affero", b"libjbig", b"JBIG-KIT")


def imports(path: Path) -> list[str]:
    data = path.read_bytes()
    header = struct.unpack_from("<I", data, 0x3C)[0]
    sections, optional_size = struct.unpack_from("<H12xH", data, header + 6)
    optional = header + 24
    directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
    table = [struct.unpack_from("<8xIIII", data, optional + optional_size + 40 * index) for index in range(sections)]

    def offset(rva: int) -> int:
        for size, start, raw_size, raw in table:
            if start <= rva < start + max(size, raw_size):
                return raw + rva - start
        raise ValueError(f"address outside the sections of {path.name}")

    names = []
    for directory, step, name_at in ((1, 20, 12), (13, 32, 4)):  # imports, delayed imports
        rva = struct.unpack_from("<I", data, directories + 8 * directory)[0]
        entry = offset(rva) if rva else 0
        while entry and (name_rva := struct.unpack_from("<I", data, entry + name_at)[0]):
            start = offset(name_rva)
            names.append(data[start:data.index(b"\0", start)].decode("ascii"))
            entry += step
    return names


def _files(folder: Path) -> list[str]:
    return sorted(item.relative_to(folder).as_posix() for item in folder.rglob("*") if item.is_file())


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def problems(folder: Path) -> list[str]:
    folder = Path(folder)
    try:
        listed = json.loads((folder / LIST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["no licence list"]
    found = []
    for name in _files(folder):
        if name in (LIST, MANIFEST):
            continue
        entry = listed.get(name)
        if entry is None:
            found.append(f"not in the licence list: {name}")
            continue
        if entry["licence"] not in ALLOWED:
            found.append(f"licence not allowed: {name} {entry['licence']}")
        if entry["sha256"] != _sha256(folder / name):
            found.append(f"changed file: {name}")
        data = (folder / name).read_bytes()
        found += [f"copyleft mark in {name}: {mark.decode()}" for mark in COPYLEFT if mark in data]
        if name.endswith((".exe", ".dll")):
            try:
                loaded = imports(folder / name)
            except (struct.error, ValueError):
                found.append(f"not a readable program: {name}")
                continue
            found += [f"{name} loads {library}, which is neither Windows nor listed" for library in loaded
                      if library.casefold() not in SYSTEM and library not in listed]
    return found


def write(folder: Path) -> int:
    folder = Path(folder)
    unnamed = [name for name in _files(folder) if name not in PARTS]
    if unnamed:
        print(f"files without a named licence: {unnamed}")
        return 1
    listed = {name: {"part": part, "licence": licence, "sha256": _sha256(folder / name)}
              for name, (part, licence) in PARTS.items() if (folder / name).is_file()}
    (folder / LIST).write_text(json.dumps(listed, indent=1), encoding="utf-8")
    print(f"tesseract.exe loads: {imports(folder / 'tesseract.exe')}")
    found = problems(folder)
    print(f"licence check: {found or 'clean'}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(write(Path(sys.argv[2])))
