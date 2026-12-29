"""List the libraries a Windows program needs from its own folder (read from the import tables), so that the
portable folder holds only those and their licences can be named. GitHub only, standard library only."""

from __future__ import annotations

import struct
import sys
from pathlib import Path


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


def closure(program: Path) -> list[Path]:
    beside = {item.name.casefold(): item for item in program.parent.iterdir() if item.is_file()}
    found = {program.name.casefold(): program}
    waiting = [program]
    while waiting:
        for name in imports(waiting.pop()):
            item = beside.get(name.casefold())
            if item and name.casefold() not in found:
                found[name.casefold()] = item
                waiting.append(item)
    return sorted(found.values(), key=lambda item: item.name.casefold())


if __name__ == "__main__":
    for item in closure(Path(sys.argv[1])):
        print(item)
