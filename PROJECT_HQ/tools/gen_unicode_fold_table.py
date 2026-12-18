"""Dev-time generator for `autorag/engine/unicode_fold_table.py` (run by a developer, never at runtime, never by the engine).

It reads four Unicode data files and writes the committed table module. The files are downloaded ONCE (`--download`) into a
git-ignored folder (default `autorag_staging/unicode_data/`); the generated header records each file's URL and SHA-256.

    python PROJECT_HQ/tools/gen_unicode_fold_table.py --download      # fetch the files, then generate
    python PROJECT_HQ/tools/gen_unicode_fold_table.py                 # generate from the files already in the folder
    python PROJECT_HQ/tools/gen_unicode_fold_table.py --check         # exit 1 if the committed table differs from a fresh build

Unicode version 15.0.0 is used because it is the version of `unicodedata` in the Python the app ships (3.12); the table and the
runtime property lookups then describe the same characters.

Data used (all Unicode License v3):
  * DerivedCoreProperties.txt  -> Default_Ignorable_Code_Point ranges (plus U+0640 and U+2800 by owner/PM ruling)
  * HangulSyllableType.txt     -> Hangul leading (L), vowel (V) and trailing (T) jamo ranges
  * UnicodeData.txt            -> names: every trailing jamo -> the leading jamo of the same name; every Hebrew final form -> its
                                  ordinary letter
  * confusables.txt (UTS #39)  -> the explicit source list below (Persian/Arabic kaf and yeh, dotless i), each checked to be present
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
VERSION = "15.0.0"
UCD = f"https://www.unicode.org/Public/{VERSION}/ucd/"
FILES = {
    "UnicodeData.txt": UCD + "UnicodeData.txt",
    "DerivedCoreProperties.txt": UCD + "DerivedCoreProperties.txt",
    "HangulSyllableType.txt": UCD + "HangulSyllableType.txt",
    "confusables.txt": f"https://www.unicode.org/Public/security/{VERSION}/confusables.txt",
}
LICENCE_URL = "https://www.unicode.org/license.txt"
DEFAULT_DATA = REPO / "autorag_staging" / "unicode_data"
DEFAULT_OUT = REPO / "autorag" / "engine" / "unicode_fold_table.py"

# Invisible characters that are not Default_Ignorable_Code_Point but must not hide a name (scout report, PM ruling).
EXTRA_IGNORABLE = (0x0640, 0x2800)
# UTS #39 entries to fold, by source code point: Persian/Arabic kaf (U+06A9), Arabic/Persian yeh (U+064A, U+06CC), dotless i (U+0131).
CONFUSABLE_SOURCES = (0x06A9, 0x064A, 0x06CC, 0x0131)
TRAILING_PREFIX = "HANGUL JONGSEONG "
LEADING_PREFIX = "HANGUL CHOSEONG "
HEBREW_FINAL = re.compile(r"^HEBREW LETTER FINAL ([A-Z]+)$")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").lstrip("\ufeff").splitlines()


def _ranges(path: Path, wanted: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    pattern = re.compile(r"^([0-9A-F]{4,6})(?:\.\.([0-9A-F]{4,6}))?\s*;\s*" + re.escape(wanted) + r"\b")
    for line in _lines(path):
        found = pattern.match(line)
        if found:
            low = int(found.group(1), 16)
            out.append((low, int(found.group(2) or found.group(1), 16)))
    return sorted(out)


def _merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for low, high in sorted(ranges):
        if merged and low <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    return [(low, high) for low, high in merged]


def _names(path: Path) -> dict[int, str]:
    names: dict[int, str] = {}
    for line in _lines(path):
        fields = line.split(";")
        if len(fields) > 1 and not fields[1].startswith("<"):
            names[int(fields[0], 16)] = fields[1]
    return names


def _confusables(path: Path) -> dict[int, int]:
    found: dict[int, int] = {}
    for line in _lines(path):
        fields = [part.strip() for part in line.split("#")[0].split(";")]
        if len(fields) >= 3 and fields[2] == "MA":
            source = fields[0].split()
            target = fields[1].split()
            if len(source) == 1 and len(target) == 1:
                found[int(source[0], 16)] = int(target[0], 16)
    return found


def _escape(code: int) -> str:
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _pairs(pairs: list[tuple[int, int]]) -> str:
    return "".join(_escape(a) + _escape(b) for a, b in pairs)


def _literal(name: str, pairs: list[tuple[int, int]], comment: str) -> list[str]:
    body = _pairs(pairs)
    chunks = [body[i : i + 96] for i in range(0, len(body), 96)] or [""]
    lines = [f"# {comment}", f"{name} = ("]
    lines.extend(f'    "{chunk}"' for chunk in chunks)
    lines.append(")")
    return lines


def build(data: Path) -> str:
    paths = {name: data / name for name in FILES}
    missing = [name for name, path in paths.items() if not path.is_file()]
    if missing:
        raise SystemExit(f"missing data files {missing} in {data} (use --download)")
    names = _names(paths["UnicodeData.txt"])

    ignorable = _merge(_ranges(paths["DerivedCoreProperties.txt"], "Default_Ignorable_Code_Point") + [(c, c) for c in EXTRA_IGNORABLE])
    leading = _merge(_ranges(paths["HangulSyllableType.txt"], "L"))
    vowel = _merge(_ranges(paths["HangulSyllableType.txt"], "V"))
    trailing = _merge(_ranges(paths["HangulSyllableType.txt"], "T"))
    for label, got in (("ignorable", ignorable), ("leading", leading), ("vowel", vowel), ("trailing", trailing)):
        if not got:
            raise SystemExit(f"no {label} ranges found")

    by_name = {name: code for code, name in names.items()}
    trailing_to_leading: list[tuple[int, int]] = []
    unmatched: list[str] = []
    for low, high in trailing:
        for code in range(low, high + 1):
            name = names.get(code, "")
            twin = by_name.get(LEADING_PREFIX + name[len(TRAILING_PREFIX):]) if name.startswith(TRAILING_PREFIX) else None
            if twin is None:
                unmatched.append(f"U+{code:04X} {name}")
            else:
                trailing_to_leading.append((code, twin))

    folds: list[tuple[int, int]] = []
    for code, name in sorted(names.items()):
        found = HEBREW_FINAL.match(name)
        if found:
            plain = by_name.get("HEBREW LETTER " + found.group(1))
            if plain is None:
                raise SystemExit(f"no plain letter for {name}")
            folds.append((code, plain))
    confusable = _confusables(paths["confusables.txt"])
    for code in CONFUSABLE_SOURCES:
        if code not in confusable:
            raise SystemExit(f"confusables.txt has no single-character entry for U+{code:04X}")
        folds.append((code, confusable[code]))
    folds.sort()

    sources = [
        f'#   {name}\n#     {FILES[name]}\n#     sha256 {_sha(paths[name])}' for name in sorted(FILES)
    ]
    header = [
        '"""GENERATED FILE - do not edit. Regenerate with `python PROJECT_HQ/tools/gen_unicode_fold_table.py --download`.',
        "",
        f"Unicode Character Database data, version {VERSION}, as plain strings for the hidden-name redaction in `knowledge_model.py`.",
        "Each table is a string of code point PAIRS: ranges are (first, last); the two mapping tables are (from, to).",
        "",
        "Source files (downloaded once at development time; not read at run time):",
        *[line.replace("#   ", "  ", 1).replace("#     ", "    ", 1) for source in sources for line in source.split("\n")],
        "",
        f"Licence notice: these tables are derived from Unicode Data Files and are used under the Unicode License v3 ({LICENCE_URL}).",
        "Copyright (c) 1991-2026 Unicode, Inc. Unicode and the Unicode Logo are registered trademarks of Unicode, Inc. in the U.S. and",
        "other countries. Permission is hereby granted, free of charge, to any person obtaining a copy of the data files and any",
        "associated documentation (the Data Files) to deal in the Data Files without restriction, subject to the copyright and",
        "permission notice appearing in all copies of the Data Files and associated documentation, as set out in the licence text.",
        "THE DATA FILES ARE PROVIDED AS IS, WITHOUT WARRANTY OF ANY KIND.",
        "(No separate third-party notices file exists in this repository; this header is the NOTICE entry for the data.)",
        "",
    ]
    if unmatched:
        header.append("Trailing jamo with no leading twin of the same name (left unchanged): " + "; ".join(unmatched))
        header.append("")
    header.append('"""')
    body = [
        "",
        "from __future__ import annotations",
        "",
        f'UNICODE_VERSION = "{VERSION}"',
        "",
        *_literal("IGNORABLE_RANGES", ignorable, "Default_Ignorable_Code_Point (DerivedCoreProperties.txt) plus U+0640 and U+2800 (ruling)"),
        "",
        *_literal("HANGUL_LEADING_RANGES", leading, "Hangul_Syllable_Type=L (HangulSyllableType.txt)"),
        "",
        *_literal("HANGUL_VOWEL_RANGES", vowel, "Hangul_Syllable_Type=V (HangulSyllableType.txt)"),
        "",
        *_literal("HANGUL_TRAILING_RANGES", trailing, "Hangul_Syllable_Type=T (HangulSyllableType.txt)"),
        "",
        *_literal(
            "TRAILING_TO_LEADING", trailing_to_leading,
            "trailing jamo -> leading jamo of the same Unicode name (UnicodeData.txt names)",
        ),
        "",
        *_literal(
            "LETTER_FOLDS", folds,
            "Hebrew final forms -> ordinary letters (UnicodeData.txt names); confusables.txt entries for U+06A9, U+064A, U+06CC, U+0131",
        ),
        "",
    ]
    return "\n".join(header + body)


def download(data: Path) -> None:
    data.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        with urllib.request.urlopen(url, timeout=120) as response:  # dev-time only; never imported by the engine
            (data / name).write_bytes(response.read())
        print("downloaded", name, _sha(data / name))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.download:
        download(args.data)
    text = build(args.data)
    if args.check:
        same = args.out.is_file() and args.out.read_text(encoding="utf-8") == text
        print("TABLE_UP_TO_DATE" if same else "TABLE_DIFFERS")
        return 0 if same else 1
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
