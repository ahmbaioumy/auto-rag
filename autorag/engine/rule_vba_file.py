"""Get the macro source out of a workbook file. olevba only reads; nothing is run, no Excel, no p-code.

A file that cannot be read completely always says so: encrypted workbook, password-protected project,
damaged project or a module that is named in the project but could not be read."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
import zipfile

from autorag.engine.rule_vba import VBAResult, VBAUnit, parse_vba_text, procedure_names, silent_procedures

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _state_only(label: str, limitation: str, state: str = "unresolved") -> VBAResult:
    unit = VBAUnit("module", "project", label, "", f"{label}:1", state, (limitation,))
    return VBAResult((), (), (limitation,), 0, (unit,))


def decrypt_project_value(hex_text: str) -> bytes:
    """MS-OVBA 2.4.3.3: the CMG / DPB / GC values of the PROJECT stream."""
    data = bytes.fromhex(hex_text)
    seed, version_encoded, key_encoded = data[0], data[1], data[2]
    project_key = seed ^ key_encoded
    encrypted_previous, encrypted_before, plain_previous = key_encoded, version_encoded, project_key
    plain = bytearray()
    for byte in data[3:]:
        value = byte ^ ((encrypted_before + plain_previous) & 0xFF)
        plain.append(value)
        encrypted_before, encrypted_previous, plain_previous = encrypted_previous, byte, value
    ignored = (seed & 6) // 2
    length = int.from_bytes(plain[ignored:ignored + 4], "little")
    return bytes(plain[ignored + 4:ignored + 4 + length])


def _project_roots(ole) -> list[str]:
    """Storages that hold a VBA project: the one with a PROJECT stream and VBA/dir."""
    roots = []
    for parts in ole.listdir(streams=True):
        if parts[-1].casefold() == "project":
            prefix = "/".join(parts[:-1])
            prefix = prefix + "/" if prefix else ""
            roots.append(prefix)
    return roots


def _project_info(container: bytes) -> tuple[bool, tuple[str, ...], bool]:
    """(password protected, module names the project lists, a project is there)."""
    import olefile
    with olefile.OleFileIO(BytesIO(container)) as ole:
        protected, names = False, []
        roots = _project_roots(ole)
        for root in roots:
            text = ole.openstream(root + "PROJECT").read().decode("cp1252", "replace")
            for line in text.splitlines():
                key, _, value = line.partition("=")
                if key in {"Module", "Class", "Document", "BaseClass"}:
                    names.append(value.split("/")[0].strip().casefold())
                if key == "DPB":
                    try:
                        protected = protected or len(decrypt_project_value(value.strip().strip('"'))) > 1
                    except (ValueError, IndexError):
                        protected = True
        return protected, tuple(names), bool(roots)


def _containers(content: bytes) -> tuple[list[bytes], bool]:
    """The compound files that may hold macros; True when the workbook itself is encrypted."""
    import olefile
    if content.startswith(_OLE_MAGIC):
        with olefile.OleFileIO(BytesIO(content)) as ole:
            encrypted = ole.exists("EncryptionInfo") or ole.exists("EncryptedPackage")
        return ([] if encrypted else [content]), encrypted
    with zipfile.ZipFile(BytesIO(content)) as archive:
        return [archive.read(name) for name in archive.namelist() if name.casefold().endswith("vbaproject.bin")], False


def extract_vba(path: str | bytes | Path, source_name: str | None = None) -> VBAResult:
    try:
        from oletools.olevba import VBA_Parser
    except ImportError as exc:
        raise RuntimeError("oletools_olevba_unavailable") from exc
    label = source_name or (str(path) if not isinstance(path, bytes) else "workbook.xlsm")
    try:
        content = path if isinstance(path, bytes) else Path(path).read_bytes()
        containers, encrypted = _containers(content)
        if encrypted:
            return _state_only(label, "workbook_encrypted")
        if not containers:
            return _state_only(label, "no_readable_vba", "unsupported")
        listed: list[str] = []
        has_project = False
        for container in containers:
            protected, names, present = _project_info(container)
            if protected:
                return _state_only(label, "project_password_protected")
            listed.extend(names)
            has_project = has_project or present
        if not has_project:
            legacy = content.startswith(_OLE_MAGIC)
            return _state_only(label, "no_readable_vba" if legacy else "project_unreadable",
                               "unsupported" if legacy else "unresolved")
        parser = VBA_Parser(label, data=content, disable_pcode=True)
        try:
            extracted = []
            if parser.detect_vba_macros():
                for _, _, filename, code in parser.extract_vba_macros() if hasattr(parser, "extract_vba_macros") else parser.extract_macros():
                    if isinstance(code, bytes):
                        code = code.decode("utf-8", "replace")
                    extracted.append((filename or "module", code))
        finally:
            parser.close()
    except Exception:
        return _state_only(label, "project_unreadable")

    modules, seen = [], set()
    for filename, code in extracted:
        stem = filename.rsplit(".", 1)[0].casefold()
        if stem in seen or not filename.casefold().endswith((".bas", ".cls", ".frm")):
            continue
        seen.add(stem)
        # the VBA editor does not show the leading Attribute lines: line numbers as the person sees them
        lines = code.splitlines()
        while lines and re.match(r"(?i)^Attribute\s+VB_", lines[0]):
            lines.pop(0)
        modules.append((filename, "\n".join(lines)))
    names = set().union(*(procedure_names(code) for _, code in modules)) if modules else set()
    silent = set().union(*(silent_procedures(code, {name.casefold() for name in names}) for _, code in modules)) if modules else set()
    results = [parse_vba_text(code, filename, names, project_silent=silent) for filename, code in modules]
    units = [unit for result in results for unit in result.module_units]
    limitations = [item for result in results for item in result.limitations]
    for name in listed:
        if name not in seen:
            limitations.append("module_unreadable")
            units.append(VBAUnit("module", name, label, "", f"{label}:{name}", "unresolved", ("module_unreadable",)))
    if not modules:
        limitations.append("project_unreadable")
        units.append(VBAUnit("module", "project", label, "", f"{label}:1", "unresolved", ("project_unreadable",)))
    return VBAResult(tuple(p for r in results for p in r.procedures), tuple(q for r in results for q in r.queries),
                     tuple(limitations), sum(r.removed_secret_count for r in results), tuple(units),
                     tuple(c for r in results for c in r.calls),
                     tuple(position for r in results for position in r.redacted_positions))
