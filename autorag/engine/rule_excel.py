"""Inventory formulas and dependencies without recalculating Excel workbooks.

A formula is "resolved" only when every function is a known, repeatable Excel function and every
reference points to something that is in this workbook. Anything else is named, never guessed."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
import zipfile

from autorag.engine.rule_redact import redact_text

# functions whose result follows from the cells alone
_KNOWN_FUNCTIONS = frozenset("""
ABS ACOS AGGREGATE AND ASIN ATAN AVERAGE AVERAGEA AVERAGEIF AVERAGEIFS CEILING CEILING.MATH CHOOSE CLEAN CODE
CHAR COLUMN COLUMNS COMBIN CONCAT CONCATENATE COS COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS DATE DATEDIF DATEVALUE
DAY DAYS DAYS360 EDATE EOMONTH EVEN EXACT EXP FIND FIXED FLOOR FLOOR.MATH FILTER HLOOKUP HOUR IF IFERROR IFNA IFS
INDEX INT ISBLANK ISERR ISERROR ISEVEN ISLOGICAL ISNA ISNONTEXT ISNUMBER ISODD ISTEXT ISOWEEKNUM LARGE LEFT LEN LET
LN LOG LOG10 LOOKUP LOWER MATCH MAX MAXA MAXIFS MEDIAN MID MIN MINA MINIFS MINUTE MOD MODE MODE.SNGL MONTH MROUND
N NA NETWORKDAYS NETWORKDAYS.INTL NOT NUMBERVALUE ODD OR PERCENTILE PERCENTILE.INC PERCENTRANK PI POWER PRODUCT
PROPER QUOTIENT RANK RANK.AVG RANK.EQ REPLACE REPT RIGHT ROUND ROUNDDOWN ROUNDUP ROW ROWS SEARCH SECOND SIGN SIN
SMALL SORT SORTBY SQRT STDEV STDEV.P STDEV.S SUBSTITUTE SUBTOTAL SUM SUMIF SUMIFS SUMPRODUCT SWITCH T TAN TEXT
TEXTAFTER TEXTBEFORE TEXTJOIN TIME TIMEVALUE TRANSPOSE TRIM TRUE FALSE TRUNC UNIQUE UPPER VALUE VAR VAR.P VAR.S
VLOOKUP WEEKDAY WEEKNUM WORKDAY WORKDAY.INTL XLOOKUP XMATCH XOR YEAR YEARFRAC
""".split())
_CELL = re.compile(r"(?i)^\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?$|^\$?[A-Z]{1,3}:\$?[A-Z]{1,3}$|^\$?\d+:\$?\d+$")
_STRUCTURED = re.compile(r"^([^\W\d][\w.]*)?\[")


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
    reasons: tuple[str, ...] = ()
    references: tuple[tuple[str, str, tuple[str, ...]], ...] = ()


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
    cell_values: tuple[tuple[str, str, str, str], ...] = ()


@dataclass(frozen=True)
class _Book:
    sheets: frozenset[str]
    names: frozenset[str]
    tables: dict[str, frozenset[str]]


def _tokens(formula: str):
    from openpyxl.formula import Tokenizer
    return Tokenizer(formula).items


def _relative_formula(formula: str, row: int, column: int) -> str:
    """The formula with cell places written as distance to its own cell; constants and names stay."""
    try:
        items = _tokens(formula)
    except Exception:
        return formula
    normalized = []
    for token in items:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            prefix, mark, address = value.rpartition("!")
            if _CELL.match(address):
                value = prefix + mark + _relative_address(address, row, column)
        normalized.append(f"{token.type}:{token.subtype}:{value}")
    return "|".join(normalized)


def _relative_address(address: str, row: int, column: int) -> str:
    from openpyxl.utils.cell import column_index_from_string

    def place(match):
        fixed_column, letters, fixed_row, number = match.groups()
        parts = ""
        if letters:
            parts += f"${letters.upper()}" if fixed_column else f"C[{column_index_from_string(letters.upper()) - column}]"
        if number:
            parts += f"${number}" if fixed_row else f"R[{int(number) - row}]"
        return parts

    return ":".join(re.sub(r"^(\$?)([A-Za-z]{0,3})(\$?)(\d*)$", place, part) for part in address.split(":"))


def _dependencies(formula: str) -> tuple[str, ...]:
    try:
        items = _tokens(formula)
    except Exception:
        return ()
    return tuple(sorted({token.value for token in items if token.type == "OPERAND" and token.subtype == "RANGE"}))


def _reference_details(dependencies: tuple[str, ...], default_sheet: str, workbook) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Keep every formula range with its sheet and any readable header row above it."""
    from openpyxl.utils.cell import range_boundaries
    from openpyxl.utils.cell import get_column_letter

    result = []
    for dependency in dependencies:
        sheet_name, mark, address = dependency.rpartition("!")
        sheet_name = sheet_name.strip("'").replace("''", "'") if mark else default_sheet
        address = address if mark else dependency
        address = address.replace("$", "")
        structured = re.fullmatch(r"([\w.]+)\[([^\[\]]+)\]", address)
        if structured:
            table_name, column_name = structured.groups()
            found_table = next(((one_sheet, table) for one_sheet in workbook.worksheets for table in one_sheet.tables.values()
                                if table.displayName.casefold() == table_name.casefold()), None)
            if found_table is not None:
                one_sheet, table = found_table
                names = [column.name for column in table.tableColumns]
                matched = next((index for index, name in enumerate(names) if name.casefold() == column_name.casefold()), None)
                if matched is not None:
                    min_col, min_row, _max_col, max_row = range_boundaries(table.ref)
                    data_start = min_row + int(getattr(table, "headerRowCount", 1) or 1)
                    data_end = max_row - int(getattr(table, "totalsRowCount", 0) or 0)
                    column = get_column_letter(min_col + matched)
                    result.append((one_sheet.title, f"{column}{data_start}:{column}{data_end}", (column_name,)))
                    continue
        try:
            min_col, min_row, max_col, _ = range_boundaries(address)
        except ValueError:
            result.append((sheet_name, address, ()))
            continue
        headers = ()
        # whole rows (2:5) name no column; a whole column (A:A) has its heading in the first row
        header_row = 1 if min_row is None else min_row - 1
        if header_row and min_col is not None and sheet_name in workbook.sheetnames:
            values = workbook[sheet_name]
            headers = tuple(str(values.cell(header_row, column).value).strip()
                            for column in range(min_col, max_col + 1)
                            if values.cell(header_row, column).value is not None)
        result.append((sheet_name, address, headers))
    return tuple(result)


def _reference_problem(value: str, book: _Book) -> str | None:
    if "#REF" in value.upper():
        return "broken_reference"
    prefix, mark, address = value.rpartition("!")
    if mark:
        sheet = prefix.strip("'").replace("''", "'")
        if "[" in sheet:
            return "other_workbook"
        if any(part.casefold() not in book.sheets for part in sheet.split(":")):
            return "sheet_not_found"
    if _CELL.match(address):
        return None
    structured = _STRUCTURED.match(address)
    if structured:
        table = (structured.group(1) or "").casefold()
        if table not in book.tables:
            return "table_not_found"
        columns = [item.strip("@' ") for item in re.findall(r"\[([^\[\]]*)\]", address)]
        unknown = [item for item in columns if item and not item.startswith("#") and item.casefold() not in book.tables[table]]
        return "table_column_not_found" if unknown else None
    parts = address.split(":")
    if all(part.casefold() in book.names or _CELL.match(part) for part in parts):
        return None
    return "name_not_found"


def _problems(formula: str, book: _Book) -> tuple[str, ...]:
    try:
        items = _tokens(formula)
    except Exception:
        return ("formula_not_readable",)
    found = []
    for token in items:
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = token.value[:-1].upper().lstrip("@")
            name = name.removeprefix("_XLFN.").removeprefix("_XLWS.")
            if name not in _KNOWN_FUNCTIONS and name:
                found.append(f"function_not_followed:{name}")
        elif token.type == "OPERAND" and token.subtype == "ERROR":
            found.append("error_value_in_formula")
        elif token.type == "OPERAND" and token.subtype == "RANGE":
            problem = _reference_problem(token.value, book)
            if problem:
                found.append(problem)
    return tuple(dict.fromkeys(found))


def _rectangles(signatures: dict[tuple[int, int], str]) -> list[list[tuple[int, int]]]:
    """Neighbouring cells with the same relative formula, joined to whole areas."""
    unvisited = set(signatures)
    groups = []
    for row, column in sorted(signatures):
        if (row, column) not in unvisited:
            continue
        signature = signatures[(row, column)]

        def same(place):
            return place in unvisited and signatures[place] == signature

        last_column = column
        while same((row, last_column + 1)):
            last_column += 1
        last_row = row
        while all(same((last_row + 1, candidate)) for candidate in range(column, last_column + 1)):
            last_row += 1
        members = [(r, c) for r in range(row, last_row + 1) for c in range(column, last_column + 1)]
        unvisited.difference_update(members)
        groups.append(members)
    return groups


def inspect_workbook(data: bytes | str | Path, source_name: str) -> ExcelResult:
    from openpyxl import load_workbook
    content = Path(data).read_bytes() if isinstance(data, (str, Path)) else data
    formulas = load_workbook(BytesIO(content), data_only=False, read_only=False, keep_links=False)
    values = load_workbook(BytesIO(content), data_only=True, read_only=False, keep_links=False)
    removed = 0
    positions: list[tuple[str, int, int]] = []

    def clean(text: str, place: str) -> str:
        """Secrets leave every text before it goes anywhere."""
        nonlocal removed
        result = redact_text(text)
        removed += result.removed_count
        positions.extend((place, start, end) for start, end in result.positions)
        return result.text

    names = [(name.name, clean(str(name.attr_text or ""), name.name)) for name in formulas.defined_names.values()]
    local_names = {name.casefold() for name, _ in names}
    tables: dict[str, frozenset[str]] = {}
    for sheet_name in formulas.sheetnames:
        sheet = formulas[sheet_name]
        for name in sheet.defined_names.values():
            names.append((f"{sheet_name}!{name.name}", clean(str(name.attr_text or ""), name.name)))
            local_names.add(name.name.casefold())
        for table in sheet.tables.values():
            tables[table.displayName.casefold()] = frozenset(column.name.casefold() for column in table.tableColumns)
    book = _Book(frozenset(name.casefold() for name in formulas.sheetnames), frozenset(local_names), tables)

    grouped: list[FormulaUnit] = []
    cell_values: list[tuple[str, str, str, str]] = []
    unsupported: list[str] = []
    for sheet_name in formulas.sheetnames:
        sheet = formulas[sheet_name]
        value_sheet = values[sheet_name]
        for row in value_sheet.iter_rows():
            for cell in row:
                value = cell.value
                formula_value = sheet[cell.coordinate].value
                if value is None and formula_value == '=""':
                    value = ""
                if value is None:
                    continue
                if isinstance(value, str):
                    value = clean(value, f"{sheet_name}!{cell.coordinate}")
                    value_type = "text"
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    value_type = "number"
                elif hasattr(value, "isoformat"):
                    value = value.isoformat()
                    value_type = "date"
                else:
                    value_type = "text"
                    value = str(value)
                cell_values.append((sheet_name, cell.coordinate, value_type, str(value)))
        found: dict[tuple[int, int], tuple[str, object, str]] = {}
        signatures: dict[tuple[int, int], str] = {}
        for row in sheet.iter_rows():
            for cell in row:
                value, special = cell.value, ""
                if type(value).__name__ == "ArrayFormula":
                    value, special = value.text, "array_formula"
                elif type(value).__name__ == "DataTableFormula":
                    unsupported.append(f"{sheet_name}!{cell.coordinate}:data_table_not_read")
                    continue
                if cell.data_type not in ("f",) and not special:
                    continue
                if not isinstance(value, str) or not value.startswith("="):
                    unsupported.append(f"{sheet_name}!{cell.coordinate}:formula_not_readable")
                    continue
                safe = clean(value, f"{sheet_name}!{cell.coordinate}")
                cached = value_sheet[cell.coordinate].value
                if isinstance(cached, str):
                    cached = clean(cached, f"{sheet_name}!{cell.coordinate}")
                place = (cell.row, cell.column)
                found[place] = (safe, cached, special)
                signatures[place] = special + _relative_formula(safe, cell.row, cell.column)
        for members in _rectangles(signatures):
            first_row, first_column = members[0]
            last_row, last_column = members[-1]
            first = sheet.cell(first_row, first_column).coordinate
            cell_range = first if len(members) == 1 else f"{first}:{sheet.cell(last_row, last_column).coordinate}"
            signature = signatures[members[0]]
            differs = len(members) == 1 and any(
                signatures.get((first_row + dr, first_column + dc), signature) != signature
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)))
            formula, _, special = found[members[0]]
            reasons = tuple(dict.fromkeys(reason for member in members for reason in _problems(found[member][0], book)))
            if "█" in formula:
                reasons += ("secret_removed",)
            if special:
                reasons += (special,)
            state = "resolved"
            if reasons:
                volatile = any(reason.startswith("function_not_followed") for reason in reasons)
                state = "unsupported" if volatile else "unresolved"
                unsupported.append(f"{sheet_name}!{cell_range}:{','.join(reasons)}")
            results = tuple((sheet.cell(row, column).coordinate, found[(row, column)][1]) for row, column in members)
            missing = sum(value is None for _, value in results)
            stored = "missing" if missing == len(results) else "partly_missing" if missing else "present"
            dependencies = _dependencies(formula)
            grouped.append(FormulaUnit(sheet_name, cell_range, formula, len(members), dependencies, state, results,
                                       "differs_from_cells_around_it" if differs else None, stored,
                                       "excel_saved_result_may_be_stale", reasons,
                                       _reference_details(dependencies, sheet_name, formulas)))
    hidden = tuple(name for name in formulas.sheetnames if formulas[name].sheet_state != "visible")
    pivots = tuple(sorted((sheet_name, str(pivot.name or pivot.cacheId or "pivot"))
                          for sheet_name in formulas.sheetnames for pivot in formulas[sheet_name]._pivots))
    with zipfile.ZipFile(BytesIO(content)) as archive:
        power_query = tuple(sorted(name for name in archive.namelist()
                                   if "datamashup" in name.casefold() or name.casefold().startswith("customxml/item")
                                   or "querytable" in name.casefold() or name.casefold() == "xl/connections.xml"))
    values.close()
    formulas.close()
    return ExcelResult(tuple(grouped), hidden, tuple(sorted(names)), pivots, power_query, tuple(unsupported),
                       removed, tuple(positions), tuple(cell_values))
