"""Make workbook files with macros from invented code, without Excel.

Writes a compound file (MS-CFB, version 3) holding a VBA project (MS-OVBA: compressed streams, the
dir records, the PROJECT stream with its protection value). Only the parts a reader needs."""
from __future__ import annotations

from io import BytesIO
import struct
import zipfile

_END, _FREE, _FATSECT, _NOSTREAM = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD, 0xFFFFFFFF


# ----- MS-OVBA 2.4.1 compression -----

def compress(data: bytes) -> bytes:
    result = bytearray(b"\x01")
    for start in range(0, len(data), 4096):
        chunk = data[start:start + 4096]
        packed = _compress_chunk(chunk)
        if len(packed) <= 4096:
            result += struct.pack("<H", 0xB000 | (len(packed) - 1)) + packed
        else:
            result += struct.pack("<H", 0x3FFF) + chunk.ljust(4096, b"\x00")
    return bytes(result)


def _compress_chunk(chunk: bytes) -> bytes:
    packed = bytearray()
    position = 0
    while position < len(chunk):
        flags, tokens = 0, bytearray()
        for bit in range(8):
            if position >= len(chunk):
                break
            offset_bits = max((position - 1).bit_length() if position > 1 else 0, 4)
            longest = (0xFFFF >> offset_bits) + 3
            best_length, best_offset = 0, 0
            for candidate in range(position - 1, max(-1, position - 400), -1):
                length = 0
                while (position + length < len(chunk) and length < longest
                       and chunk[candidate + length] == chunk[position + length]):
                    length += 1
                if length > best_length:
                    best_length, best_offset = length, position - candidate
            if best_length >= 3:
                tokens += struct.pack("<H", ((best_offset - 1) << (16 - offset_bits)) | (best_length - 3))
                flags |= 1 << bit
                position += best_length
            else:
                tokens.append(chunk[position])
                position += 1
        packed.append(flags)
        packed += tokens
    return bytes(packed)


# ----- MS-CFB writer -----

class _Entry:
    def __init__(self, name: str, kind: int, data: bytes = b""):
        self.name, self.kind, self.data = name, kind, data
        self.children: list[_Entry] = []
        self.left = self.right = self.child = _NOSTREAM
        self.start, self.index = _END, 0


def compound_file(streams: dict[str, bytes]) -> bytes:
    """streams: "Storage/Storage/Name" -> content."""
    root = _Entry("Root Entry", 5)
    for path, data in streams.items():
        parent = root
        parts = path.split("/")
        for part in parts[:-1]:
            found = next((item for item in parent.children if item.name == part), None)
            if found is None:
                found = _Entry(part, 1)
                parent.children.append(found)
            parent = found
        parent.children.append(_Entry(parts[-1], 2, data))
    entries = [root]

    def number(entry: _Entry) -> None:
        for child in entry.children:
            child.index = len(entries)
            entries.append(child)
        for child in entry.children:
            number(child)

    def tree(items: list[_Entry]) -> int:
        if not items:
            return _NOSTREAM
        middle = len(items) // 2
        node = items[middle]
        node.left, node.right = tree(items[:middle]), tree(items[middle + 1:])
        return node.index

    number(root)
    for entry in entries:
        entry.child = tree(sorted(entry.children, key=lambda item: (len(item.name), item.name.upper())))

    mini, mini_fat = bytearray(), []
    for entry in entries:
        if entry.kind == 2 and 0 < len(entry.data) < 4096:
            count = (len(entry.data) + 63) // 64
            entry.start = len(mini_fat)
            mini_fat.extend(list(range(entry.start + 1, entry.start + count)) + [_END])
            mini += entry.data.ljust(count * 64, b"\x00")

    body, fat = bytearray(), []

    def place(data: bytes) -> int:
        if not data:
            return _END
        start, count = len(fat), (len(data) + 511) // 512
        fat.extend(list(range(start + 1, start + count)) + [_END])
        body.extend(data.ljust(count * 512, b"\x00"))
        return start

    for entry in entries:
        if entry.kind == 2 and len(entry.data) >= 4096:
            entry.start = place(entry.data)
    root.start = place(bytes(mini))
    mini_fat_bytes = b"".join(struct.pack("<I", value) for value in mini_fat)
    mini_fat_count = (len(mini_fat_bytes) + 511) // 512
    mini_fat_start = place(mini_fat_bytes.ljust(mini_fat_count * 512, b"\xff")) if mini_fat else _END
    directory = bytearray()
    for entry in entries:
        name = entry.name.encode("utf-16-le")
        size = len(mini) if entry.kind == 5 else len(entry.data)
        directory += (name.ljust(64, b"\x00") + struct.pack("<HBBIII", len(name) + 2, entry.kind, 1,
                                                           entry.left, entry.right, entry.child)
                      + b"\x00" * 36 + struct.pack("<IQ", entry.start if entry.kind != 1 else 0, size))
    while len(directory) % 512:
        directory += b"\x00" * 68 + struct.pack("<III", _NOSTREAM, _NOSTREAM, _NOSTREAM) + b"\x00" * 48
    directory_start = place(bytes(directory))
    fat_count = 1
    while (len(fat) + fat_count) > fat_count * 128:
        fat_count += 1
    fat_start = len(fat)
    fat.extend([_FATSECT] * fat_count)
    fat.extend([_FREE] * (fat_count * 128 - len(fat)))
    body += b"".join(struct.pack("<I", value) for value in fat)
    difat = [fat_start + index for index in range(fat_count)]
    header = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\x00" * 6
              + struct.pack("<IIIIIIIII", 0, fat_count, directory_start, 0, 4096,
                            mini_fat_start, mini_fat_count, _END, 0)
              + b"".join(struct.pack("<I", value) for value in difat + [_FREE] * (109 - len(difat))))
    return header + bytes(body)


# ----- the VBA project -----

def encrypt_project_value(data: bytes, project_key: int, seed: int = 0x41) -> str:
    """MS-OVBA 2.4.3.2."""
    version = 2
    output = [seed, seed ^ version, seed ^ project_key]
    previous, before, plain = output[2], output[1], project_key
    for byte in bytes([7] * ((seed & 6) // 2)) + len(data).to_bytes(4, "little") + data:
        encrypted = byte ^ ((before + plain) & 0xFF)
        output.append(encrypted)
        before, previous, plain = previous, encrypted, byte
    return bytes(output).hex().upper()


def _record(identifier: int, data: bytes) -> bytes:
    return struct.pack("<HI", identifier, len(data)) + data


def project_streams(modules: dict[str, str], *, password: bool = False, codepage: int = 1252) -> dict[str, bytes]:
    encoding = f"cp{codepage}"
    identifier = "{11111111-2222-3333-4444-555555555555}"
    key = sum(identifier.encode("ascii")) & 0xFF
    directory = (_record(1, struct.pack("<I", 1)) + _record(2, struct.pack("<I", 0x409))
                 + _record(0x14, struct.pack("<I", 0x409)) + _record(3, struct.pack("<H", codepage))
                 + _record(4, b"VBAProject") + _record(5, b"") + _record(0x40, b"") + _record(6, b"")
                 + _record(0x3D, b"") + _record(7, struct.pack("<I", 0)) + _record(8, struct.pack("<I", 0))
                 + struct.pack("<HIIH", 9, 4, 1, 1) + _record(0x0C, b"") + _record(0x3C, b"")
                 + _record(0x0F, struct.pack("<H", len(modules))) + _record(0x13, struct.pack("<H", 0xFFFF)))
    streams: dict[str, bytes] = {}
    listing = [f'ID="{identifier}"']
    for name, code in modules.items():
        raw, wide = name.encode(encoding), name.encode("utf-16-le")
        directory += (_record(0x19, raw) + _record(0x47, wide) + _record(0x1A, raw) + _record(0x32, wide)
                      + _record(0x1C, b"") + _record(0x48, b"") + _record(0x31, struct.pack("<I", 0))
                      + _record(0x1E, struct.pack("<I", 0)) + _record(0x2C, struct.pack("<H", 0xFFFF))
                      + struct.pack("<HI", 0x21, 0) + struct.pack("<HI", 0x2B, 0))
        text = f'Attribute VB_Name = "{name}"\r\n' + code.replace("\r\n", "\n").replace("\n", "\r\n")
        streams[f"VBA/{name}"] = compress(text.encode(encoding))
        listing.append(f"Module={name}")
    directory += struct.pack("<HI", 0x10, 0)
    secret = b"\xff" + bytes(range(28)) if password else b"\x00"
    listing += ['Name="VBAProject"', 'HelpContextID="0"',
                f'CMG="{encrypt_project_value(struct.pack("<I", 1 if password else 0), key)}"',
                f'DPB="{encrypt_project_value(secret, key)}"',
                f'GC="{encrypt_project_value(bytes([0xFF]), key)}"', ""]
    streams["VBA/dir"] = compress(directory)
    streams["VBA/_VBA_PROJECT"] = b"\xcc\x61\xff\xff\x00\x00\x00"
    streams["PROJECT"] = "\r\n".join(listing).encode(encoding)
    return streams


def vba_project(modules: dict[str, str], **options) -> bytes:
    return compound_file(project_streams(modules, **options))


# ----- the three workbook formats -----

def xlsm(project: bytes, book=None) -> bytes:
    from openpyxl import Workbook
    if book is None:
        book = Workbook()
        book.active.title = "Data"
        book.active["B1"] = "=A1*2"
    plain = BytesIO()
    book.save(plain)
    result = BytesIO()
    with zipfile.ZipFile(plain) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for member in source.infolist():
            content = source.read(member.filename)
            if member.filename == "[Content_Types].xml":
                content = content.replace(b"</Types>", b'<Default Extension="bin" ContentType='
                                          b'"application/vnd.ms-office.vbaProject"/></Types>')
                content = content.replace(b"sheet.main+xml", b"sheet.macroEnabled.main+xml").replace(
                    b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.macroEnabled",
                    b"application/vnd.ms-excel.sheet.macroEnabled")
            target.writestr(member.filename, content)
        target.writestr("xl/vbaProject.bin", project)
    return result.getvalue()


def xlsb(project: bytes) -> bytes:
    result = BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr("[Content_Types].xml",
                        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                        '<Default Extension="bin" ContentType="application/vnd.ms-excel.sheet.binary.macroEnabled.main"/>'
                        "</Types>")
        target.writestr("xl/workbook.bin", b"\x83\x01\x00\x84\x01\x00")
        target.writestr("xl/vbaProject.bin", project)
    return result.getvalue()


def xls(modules: dict[str, str], **options) -> bytes:
    streams = {f"_VBA_PROJECT_CUR/{path}": data for path, data in project_streams(modules, **options).items()}
    bof = struct.pack("<HHHHHHII", 0x0809, 16, 0x0600, 0x0005, 0x0DBB, 0x07CC, 0, 6)
    streams["Workbook"] = bof + struct.pack("<HH", 0x000A, 0)
    return compound_file(streams)
