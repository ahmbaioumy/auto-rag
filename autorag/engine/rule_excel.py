"""Inventory formulas and dependencies without recalculating Excel workbooks."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from io import BytesIO
import re
import zipfile

from autorag.engine.rule_redact import redact_text


@dataclass(frozen=True)
class FormulaUnit:
    sheet: str
    range: str
    formula: str
    cells: int
    dependencies: tuple[str, ...]
    state: str
    stored_results: tuple[tuple[str, object], ...]
    note: str | None = None
    stored_result_state: str = "missing"
    result_note: str = "excel_saved_result_may_be_stale"


@dataclass(frozen=True)
class ExcelResult:
    units: tuple[FormulaUnit, ...]
    hidden_sheets: tuple[str, ...]
    named_ranges: tuple[tuple[str, str], ...]
    pivots: tuple[tuple[str, str], ...]
    power_query_parts: tuple[str, ...]
    unsupported: tuple[str, ...]
    removed_secret_count: int = 0
    redacted_positions: tuple[tuple[str, int, int], ...] = ()


def _relative_formula(formula: str, origin: str, anchor: str) -> str:
    from openpyxl.formula import Tokenizer
    from openpyxl.formula.translate import Translator
    from openpyxl.utils.cell import column_index_from_string

    try:
        tokens = Tokenizer(formula).items
        Translator(formula, origin=origin).translate_formula(anchor)
    except Exception:
        return formula
    source_row, source_column = _coordinate(origin)
    normalized = []
    for token in tokens:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            value = _normalize_reference(value, source_row, source_column, column_index_from_string)
        normalized.append(f"{token.type}:{token.subtype}:{value}")
    return "|".join(normalized)


def _normalize_reference(value: str, source_row: int, source_column: int, column_index_from_string) -> str:
    def replace_cell(match):
        column_fixed, column, row_fixed, row = match.groups()
        column_value = column_index_from_string(column.upper())
        row_value = int(row)
        column_part = f"${column.upper()}" if column_fixed else f"C[{column_value - source_column}]"
        row_part = f"${row_value}" if row_fixed else f"R[{row_value - source_row}]"
        return f"{column_part}:{row_part}"

    normalized = re.sub(r"(?<![A-Za-z0-9_])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_])",
                        replace_cell, value, flags=re.I)

    def replace_column_range(match):
        left_fixed, left, right_fixed, right = match.groups()
        left_value = f"${left.upper()}" if left_fixed else f"C[{column_index_from_string(left.upper()) - source_column}]"
        right_value = f"${right.upper()}" if right_fixed else f"C[{column_index_from_string(right.upper()) - source_column}]"
        return f"{left_value}:{right_value}"

    return re.sub(r"(?<![A-Za-z0-9_])(\$?)([A-Z]{1,3}):(\$?)([A-Z]{1,3})(?![A-Za-z0-9_])",
                  replace_column_range, normalized, flags=re.I)


def _coordinate(value: str) -> tuple[int, int]:
    from openpyxl.utils.cell import coordinate_to_tuple
    return coordinate_to_tuple(value)


def _dependencies(formula: str) -> tuple[str, ...]:
    from openpyxl.formula import Tokenizer
    found = set()
    try:
        tokens = Tokenizer(formula).items
        found.update(token.value for token in tokens if token.type == "OPERAND" and token.subtype == "RANGE")
    except Exception:
        pass
    clean = []
    quoted = False
    index = 0
    while index < len(formula):
        char = formula[index]
        if char == '"':
            if quoted and index + 1 < len(formula) and formula[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
            clean.append(" ")
        else:
            clean.append(" " if quoted else char)
        index += 1
    text = "".join(clean)
    patterns = (
        r"\[[^\]]+\][A-Za-z_][A-Za-z0-9_. ]*!\$?[A-Z]{1,3}\$?(?:\d+)?(?::\$?[A-Z]{1,3}\$?(?:\d+)?)?",
        r"(?:'[^']+'|[A-Za-z_][A-Za-z0-9_. ]+)!\$?[A-Z]{1,3}\$?(?:\d+)?(?::\$?[A-Z]{1,3}\$?(?:\d+)?)?",
        r"(?<![A-Za-z0-9_])\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])\$?[A-Z]{1,3}:\$?[A-Z]{1,3}(?![A-Za-z0-9_])",
        r"\b[A-Za-z_][A-Za-z0-9_.]*\[[^\]]+\]",
    )
    for pattern in patterns:
        found.update(match.group(0) for match in re.finditer(pattern, text))
    for match in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_.]*\b", text):
        name = match.group(0)
        after = text[match.end():].lstrip()
        before = text[:match.start()].rstrip()
        if not before.endswith("[") and not after.startswith(("(", "[", "!")) and not re.fullmatch(r"(?i)(?:TRUE|FALSE|SUM|COUNT|IF|AND|OR|NOT|MIN|MAX|ROUND)", name):
            if not any(re.fullmatch(pattern, name) for pattern in patterns[:4]):
                found.add(name)
    return tuple(sorted(found))


def _rectangles(cells: dict[tuple[int, int], tuple[str, str, object, bool]]) -> list[tuple[list[tuple[int, int]], str]]:
    signatures = {coordinate: value[0] for coordinate, value in cells.items()}
    unvisited = set(cells)
    groups: list[tuple[list[tuple[int, int]], str]] = []
    while unvisited:
        row, column = min(unvisited)
        signature = signatures[(row, column)]
        last_column = column
        while (row, last_column + 1) in unvisited and signatures.get((row, last_column + 1)) == signature:
            last_column += 1
        last_row = row
        while all((last_row + 1, candidate_column) in unvisited and signatures.get((last_row + 1, candidate_column)) == signature
                  for candidate_column in range(column, last_column + 1)):
            last_row += 1
        members = [(candidate_row, candidate_column) for candidate_row in range(row, last_row + 1)
                   for candidate_column in range(column, last_column + 1)]
        for member in members:
            unvisited.remove(member)
        groups.append((members, signature))
    return groups


def inspect_workbook(data: bytes | str | Path, source_name: str) -> ExcelResult:
    from openpyxl import load_workbook
    if isinstance(data, (str, Path)):
        content = Path(data).read_bytes()
    else:
        content = data
    cleaned = BytesIO()
    redacted_positions = []
    removed_secret_count = 0
    with zipfile.ZipFile(BytesIO(content)) as incoming, zipfile.ZipFile(cleaned, "w", zipfile.ZIP_DEFLATED) as outgoing:
        for member in incoming.infolist():
            raw = incoming.read(member.filename)
            if member.filename.casefold().endswith((".xml", ".rels")):
                decoded = raw.decode("utf-8")
                scrubbed = redact_text(decoded)
                raw = scrubbed.text.encode("utf-8")
                removed_secret_count += scrubbed.removed_count
                redacted_positions.extend((member.filename, start, end) for start, end in scrubbed.positions)
            outgoing.writestr(member, raw)
    content = cleaned.getvalue()
    formulas = load_workbook(BytesIO(content), data_only=False, read_only=False, keep_links=False)
    values = load_workbook(BytesIO(content), data_only=True, read_only=False, keep_links=False)
    grouped: list[FormulaUnit] = []
    unsupported: list[str] = []
    for sheet_name in formulas.sheetnames:
        sheet = formulas[sheet_name]
        value_sheet = values[sheet_name]
        formula_cells: dict[tuple[int, int], tuple[str, str, object, bool]] = {}
        for row in sheet.iter_rows():
            for cell in row:
                if not isinstance(cell.value, str) or not cell.value.startswith("="):
                    continue
                safe_formula = redact_text(cell.value).text
                anchor = "A1"
                try:
                    from openpyxl.formula import Tokenizer
                    Tokenizer(safe_formula)
                    tokenizer_supported = True
                except Exception:
                    tokenizer_supported = False
                signature = _relative_formula(safe_formula, cell.coordinate, anchor)
                cached = value_sheet[cell.coordinate].value
                if isinstance(cached, str):
                    cached = redact_text(cached).text
                formula_cells[(cell.row, cell.column)] = (signature, safe_formula, cached, tokenizer_supported)
        groups = _rectangles(formula_cells)
        for members, signature in groups:
            first_row, first_column = members[0]
            last_row = max(row for row, _ in members)
            last_column = max(column for _, column in members)
            first_cell = sheet.cell(first_row, first_column)
            cell_range = first_cell.coordinate if len(members) == 1 else f"{first_cell.coordinate}:{sheet.cell(last_row, last_column).coordinate}"
            nearby = any((first_row + delta_row, first_column + delta_column) in formula_cells
                         and formula_cells[(first_row + delta_row, first_column + delta_column)][0] != signature
                         for delta_row, delta_column in ((-1, 0), (1, 0), (0, -1), (0, 1)))
            formula = formula_cells[(first_row, first_column)][1]
            try:
                dependencies = _dependencies(formula)
                all_tokenized = all(formula_cells[coordinate][3] for coordinate in members)
                state = "unresolved" if not all_tokenized else "unsupported" if re.search(r"(?i)\b(?:INDIRECT|OFFSET|NOW|TODAY|RAND|RANDBETWEEN)\s*\(", formula) else "resolved"
            except Exception:
                dependencies = ()
                state = "unresolved"
            if state != "resolved":
                unsupported.append(f"{sheet_name}!{cell_range}:formula_not_fully_supported")
            results = tuple((sheet.cell(row, column).coordinate, formula_cells[(row, column)][2]) for row, column in members)
            has_cached = any(value is not None for _, value in results)
            grouped.append(FormulaUnit(sheet_name, cell_range, formula, len(members), dependencies, state, results,
                                       "differs_from_cells_around_it" if nearby and len(members) == 1 else None,
                                       "present" if has_cached else "missing", "excel_saved_result_may_be_stale"))
    names = [(name.name, str(name.attr_text or "")) for name in formulas.defined_names.values()]
    for sheet_name in formulas.sheetnames:
        names.extend((f"{sheet_name}!{name.name}", str(name.attr_text or ""))
                     for name in formulas[sheet_name].defined_names.values())
    names = tuple(sorted(names))
    hidden = tuple(name for name in formulas.sheetnames if formulas[name].sheet_state != "visible")
    pivots = tuple(sorted((sheet_name, str(pivot.name or pivot.cacheId or "pivot"))
                          for sheet_name in formulas.sheetnames for pivot in formulas[sheet_name]._pivots))
    power_query_parts: tuple[str, ...] = ()
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            power_query_parts = tuple(sorted(name for name in archive.namelist()
                                             if name.casefold().endswith("/datamashup")
                                             or name.casefold().startswith("customxml/item")
                                             or "querytable" in name.casefold()))
    except zipfile.BadZipFile:
        unsupported.append("workbook_container_unreadable")
    values.close()
    formulas.close()
    return ExcelResult(tuple(grouped), hidden, names, pivots, power_query_parts, tuple(unsupported),
                       removed_secret_count, tuple(redacted_positions))
