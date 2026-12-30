"""Translate supported workbook formulas into the report rule calculation contract."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
from typing import Any

from autorag.engine.rule_form import CalcForm, Combine, Part
from autorag.engine.rule_rows import Ref, condition_sql


@dataclass(frozen=True)
class FormulaRule:
    state: str
    reason: str
    measure: Any = None
    output_place: tuple[str, str] | None = None
    grouped_outputs: tuple[tuple[str, str, str], ...] = ()


_AGGREGATES = {"SUM": "sum", "COUNT": "rows", "COUNTA": "count_values", "AVERAGE": "average",
               "MIN": "smallest", "MAX": "largest"}
_CELL = re.compile(r"^\$?([A-Z]+)\$?(\d+)$", re.IGNORECASE)
_RANGE = re.compile(r"^\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)$", re.IGNORECASE)
_CRITERION = re.compile(r"^(<=|>=|<>|=|<|>)(.*)$", re.DOTALL)


def _failure(reason: str) -> FormulaRule:
    return FormulaRule("not_understood", reason)


def _text(key: str, **values: Any) -> str:
    from autorag.engine.config import get_message

    return get_message(key, **values)


def _measure(unit: Any, state: str, reason: str) -> Any:
    return type("FormulaMeasure", (), {"name": str(unit.name), "unit_id": unit.id, "place": unit.locator,
                                       "state": state, "reason": reason, "names": (), "form": None,
                                       "outputs": (), "group_names": (), "period": "all"})()


def _rejected(unit: Any, reason: str) -> FormulaRule:
    return FormulaRule("not_understood", reason, _measure(unit, "not_understood", reason))


def _arguments(formula: str) -> tuple[str, list[list[Any]]]:
    from openpyxl.formula import Tokenizer

    tokens = Tokenizer(formula).items
    if len(tokens) < 3 or tokens[0].type != "FUNC" or tokens[0].subtype != "OPEN":
        return "", []
    name = tokens[0].value[:-1].upper()
    args: list[list[Any]] = [[]]
    depth = 0
    for token in tokens[1:]:
        if token.type == "FUNC" and token.subtype == "OPEN":
            depth += 1
        elif token.type == "FUNC" and token.subtype == "CLOSE":
            if depth == 0:
                break
            depth -= 1
        elif token.type == "PAREN" and token.subtype == "OPEN":
            depth += 1
        elif token.type == "PAREN" and token.subtype == "CLOSE":
            depth -= 1
        if token.type == "SEP" and token.subtype == "ARG" and depth == 0:
            args.append([])
        else:
            args[-1].append(token)
    return name, args


def _range_arg(tokens: list[Any], sheet: Any = None) -> tuple[str, int, int]:
    if len(tokens) != 1 or tokens[0].type != "OPERAND" or tokens[0].subtype != "RANGE":
        raise ValueError(_text("RULE-FORMULA-RANGE-SHAPE", range=tokens[0].value if tokens else ""))
    match = _RANGE.fullmatch(tokens[0].value.replace("$", ""))
    if match is None:
        structured = re.fullmatch(r"([\w.]+)\[([^\[\]]+)\]", tokens[0].value)
        if structured and sheet is not None:
            table_name, column_name = structured.groups()
            for table in sheet.tables.values():
                if table.displayName.casefold() != table_name.casefold():
                    continue
                names = [column.name for column in table.tableColumns]
                if column_name.casefold() not in {name.casefold() for name in names}:
                    break
                from openpyxl.utils.cell import get_column_letter, range_boundaries

                min_column, min_row, _max_column, max_row = range_boundaries(table.ref)
                column = get_column_letter(min_column + next(i for i, name in enumerate(names)
                                                              if name.casefold() == column_name.casefold()))
                data_start = min_row + int(getattr(table, "headerRowCount", 1) or 1)
                data_end = max_row - int(getattr(table, "totalsRowCount", 0) or 0)
                return column, data_start, data_end
        raise ValueError(_text("RULE-FORMULA-RANGE-SHAPE", range=tokens[0].value))
    first_column, first_row, last_column, last_row = match.groups()
    if first_column.casefold() != last_column.casefold():
        raise ValueError(_text("RULE-FORMULA-RANGE-SHAPE", range=tokens[0].value))
    return first_column.upper(), int(first_row), int(last_row)


def _criterion(tokens: list[Any], sheet: Any) -> tuple[str, str]:
    if len(tokens) != 1 or tokens[0].type != "OPERAND":
        raise ValueError(_text("RULE-FORMULA-CRITERION", condition=tokens[0].value if tokens else ""))
    token = tokens[0]
    if token.subtype == "TEXT":
        value = token.value[1:-1].replace('""', '"')
    elif token.subtype == "NUMBER":
        value = token.value
    elif token.subtype == "RANGE":
        cell = _CELL.fullmatch(token.value.replace("$", ""))
        if cell is None:
            raise ValueError(_text("RULE-FORMULA-CRITERION", condition=token.value))
        value = sheet[token.value.replace("$", "")].value
        if value is None:
            value = ""
        elif isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
            raise ValueError(_text("RULE-FORMULA-CRITERION", condition=token.value))
        value = str(value)
    else:
        raise ValueError(_text("RULE-FORMULA-CRITERION", condition=token.value))
    match = _CRITERION.fullmatch(str(value))
    if match:
        operator, value = match.groups()
    else:
        operator, value = "=", str(value)
    if any(mark in str(value) for mark in ("*", "?", "~")):
        raise ValueError(_text("RULE-FORMULA-WILDCARD", condition=str(value)))
    if isinstance(value, str) and not re.fullmatch(r"-?(?:\d+(?:\.\d*)?|\.\d+)", value):
        literal = "'" + value.replace("'", "''") + "'"
    else:
        literal = value
    return operator, literal


def _cycle_path(book: Any, start_sheet: str, start: str) -> tuple[str, ...]:
    from openpyxl.formula import Tokenizer

    formulas = {(sheet.title, cell.coordinate): str(cell.value) for sheet in book.worksheets
                for row in sheet.iter_rows() for cell in row if cell.data_type == "f" and isinstance(cell.value, str)}
    active: list[tuple[str, str]] = []
    complete: set[tuple[str, str]] = set()

    def visit(sheet_name: str, place: str) -> tuple[tuple[str, str], ...]:
        key = (sheet_name, place)
        if key in active:
            return tuple(active[active.index(key):] + [key])
        if key in complete or key not in formulas:
            return ()
        active.append(key)
        try:
            tokens = Tokenizer(formulas[key]).items
        except Exception:
            tokens = ()
        for token in tokens:
            if token.type != "OPERAND" or token.subtype != "RANGE" or "[" in token.value:
                continue
            prefix, mark, address = token.value.rpartition("!")
            target_sheet = prefix.strip("'").replace("''", "'") if mark else sheet_name
            if target_sheet not in book.sheetnames:
                continue
            normalized = address.replace("$", "") if mark else token.value.replace("$", "")
            try:
                from openpyxl.utils.cell import range_boundaries

                minimum_column, minimum_row, maximum_column, maximum_row = range_boundaries(normalized)
            except ValueError:
                continue
            if minimum_column is None or minimum_row is None or maximum_column is None or maximum_row is None:
                continue
            target = book[target_sheet]
            for row in range(minimum_row, maximum_row + 1):
                for column in range(minimum_column, maximum_column + 1):
                    found = visit(target_sheet, target.cell(row, column).coordinate)
                    if found:
                        return found
        active.pop()
        complete.add(key)
        return ()

    return tuple(f"{sheet}!{place}" for sheet, place in visit(start_sheet, start.upper()))


def _list_rows(sheet: Any, header_row: int, columns: tuple[str, ...] = ()) -> tuple[list[int], frozenset[str]]:
    from autorag.engine.config import get_message
    from openpyxl.utils.cell import range_boundaries

    if columns and header_row > 1:
        from openpyxl.utils.cell import column_index_from_string

        candidate = [sheet.cell(header_row, column_index_from_string(column)).value for column in columns]
        above = [sheet.cell(header_row - 1, column_index_from_string(column)).value for column in columns]
        if any(isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) for value in candidate) \
                and all(isinstance(value, str) and value.strip() for value in above):
            header_row -= 1
    totals = frozenset(get_message(key).casefold() for key in
                       ("RULE-FORMULA-TOTAL-1", "RULE-FORMULA-TOTAL-2", "RULE-FORMULA-TOTAL-3"))
    matching_table = next(((min_column, max_column,
                           max_row - int(getattr(table, "totalsRowCount", 0) or 0))
                      for table in sheet.tables.values()
                      for min_column, min_row, max_column, max_row in (range_boundaries(table.ref),)
                      if min_row + int(getattr(table, "headerRowCount", 1) or 1) - 1 == header_row), sheet.max_row)
    if isinstance(matching_table, tuple):
        first_column, last_column, table_end = matching_table
    else:
        first_column = 1
        last_column = max((column for column in range(1, sheet.max_column + 1)
                           if sheet.cell(header_row, column).value is not None), default=sheet.max_column)
    rows = []
    for row in range(header_row + 1, table_end + 1):
        values = []
        for column in range(first_column, last_column + 1):
            cell = sheet.cell(row, column)
            if cell.data_type != "f":
                values.append(cell.value)
            elif cell.value == '=""':
                values.append("")
        if any(isinstance(value, str) and value.strip().casefold() in totals for value in values):
            break
        if not any(value is not None for value in values):
            break
        rows.append(row)
    return rows, totals


def _column_kind(sheet: Any, column: str, rows: range | list[int]) -> str:
    from openpyxl.utils.cell import column_index_from_string

    values = [sheet.cell(row, column_index_from_string(column)).value for row in rows]
    kinds = {"text" if isinstance(value, str) else "number"
             if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) else "other"
             for value in values if value is not None}
    if len(kinds) > 1 or "other" in kinds:
        raise ValueError(_text("RULE-FORMULA-CONDITION-TYPE", column=column))
    return next(iter(kinds), "unknown")


def _typed_gap(sheet: Any, place: str) -> str | None:
    from autorag.engine.rule_excel import _relative_formula

    current = sheet[place]
    if current.data_type != "f":
        return None
    signature = _relative_formula(str(current.value), current.row, current.column)
    same = [cell for row in sheet.iter_rows() for cell in row
            if cell.data_type == "f" and _relative_formula(str(cell.value), cell.row, cell.column) == signature
            and (cell.column == current.column or cell.row == current.row)]
    for other in same:
        if other.coordinate == current.coordinate:
            continue
        if other.column == current.column:
            start, end = sorted((other.row, current.row))
            gaps = [sheet.cell(row, current.column) for row in range(start + 1, end)]
        else:
            start, end = sorted((other.column, current.column))
            gaps = [sheet.cell(current.row, column) for column in range(start + 1, end)]
        planted = next((cell.coordinate for cell in gaps if isinstance(cell.value, (int, float, Decimal))
                        and not isinstance(cell.value, bool)), None)
        if planted:
            return planted
    return None


def _arithmetic_rule(content: bytes, unit: Any, sheet: Any, formula: str, body_tokens: list[Any] | None = None) -> FormulaRule:
    from types import SimpleNamespace
    from openpyxl.formula import Tokenizer

    tokens = body_tokens if body_tokens is not None else Tokenizer(formula).items
    position = 0
    parts: list[Part] = []

    def remap(tree: Any, offset: int) -> Any:
        if isinstance(tree, dict):
            if "part" in tree:
                return {"part": tree["part"] + offset}
            return {key: remap(value, offset) for key, value in tree.items()}
        if isinstance(tree, list):
            return [remap(value, offset) for value in tree]
        return tree

    def cell_value(address: str) -> dict[str, Any]:
        prefix, mark, cell_address = address.rpartition("!")
        target_sheet = prefix.strip("'").replace("''", "'") if mark else sheet.title
        cell = _CELL.fullmatch((cell_address if mark else address).replace("$", ""))
        if cell is None:
            raise ValueError(_text("RULE-FORMULA-REFERENCE-CELL", place=address))
        target = (cell_address if mark else address).replace("$", "").upper()
        if "[" in target_sheet or target_sheet not in sheet.parent.sheetnames:
            raise ValueError(_text("RULE-FORMULA-REFERENCE-LOCAL", place=address))
        target_ws = sheet.parent[target_sheet]
        value = target_ws[target].value
        if not isinstance(value, str) or not value.startswith("="):
            raise ValueError(_text("RULE-FORMULA-REFERENCE-NOT-FORMULA", place=target))
        child = SimpleNamespace(id=f"{unit.id}:{target}", module=unit.module, name=target,
                                locator=f"{unit.module}:{target_sheet}!{target}", evidence=value)
        outcome = formula_rule(content, child)
        if outcome.measure is None or outcome.measure.form is None:
            raise ValueError(_text("RULE-FORMULA-REFERENCE-UNSUPPORTED", place=target, reason=outcome.reason))
        offset = len(parts)
        parts.extend(outcome.measure.form.parts)
        if outcome.measure.form.combine.expression is not None:
            return remap(outcome.measure.form.combine.expression, offset)
        if len(outcome.measure.form.parts) != 1:
            raise ValueError(_text("RULE-FORMULA-REFERENCE-COMBINATION", place=target))
        return {"part": offset}

    def atom() -> dict[str, Any]:
        nonlocal position
        if position >= len(tokens):
            raise ValueError(_text("RULE-FORMULA-EXPRESSION-INCOMPLETE"))
        token = tokens[position]
        if token.type == "PAREN" and token.subtype == "OPEN":
            position += 1
            value = expression(0)
            if position >= len(tokens) or tokens[position].type != "PAREN" or tokens[position].subtype != "CLOSE":
                raise ValueError(_text("RULE-FORMULA-PARENTHESES"))
            position += 1
            return value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            position += 1
            return cell_value(token.value)
        if token.type == "FUNC" and token.subtype == "OPEN":
            function = token.value[:-1].upper()
            if function not in _AGGREGATES:
                raise ValueError(_text("RULE-FORMULA-FUNCTION-UNSUPPORTED", function=function))
            position += 1
            if position >= len(tokens) or tokens[position].type != "OPERAND" or tokens[position].subtype != "RANGE":
                raise ValueError(_text("RULE-FORMULA-FUNCTION-RANGE", function=function))
            from openpyxl.utils.cell import column_index_from_string

            column, first_row, last_row = _range_arg([tokens[position]], sheet)
            position += 1
            if position >= len(tokens) or tokens[position].type != "FUNC" or tokens[position].subtype != "CLOSE":
                raise ValueError(_text("RULE-FORMULA-FUNCTION-ARGUMENTS", function=function))
            position += 1
            header_row = first_row - 1
            rows, _markers = _list_rows(sheet, header_row, (column,))
            if first_row < 2 or not rows or rows[0] != first_row or rows[-1] != last_row:
                raise ValueError(_text("RULE-FORMULA-RANGE-NOT-COMPLETE", range=f"{column}{first_row}:{column}{last_row}"))
            heading = sheet.cell(header_row, column_index_from_string(column)).value
            if not isinstance(heading, str) or not heading.strip():
                raise ValueError(_text("RULE-FORMULA-RANGE-NO-HEADING", range=f"{column}{first_row}:{column}{last_row}"))
            values = [sheet.cell(row, column_index_from_string(column)).value for row in rows]
            typed = [value for value in values if value is not None]
            if function != "COUNTA" and any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal))
                                             for value in typed):
                raise ValueError(_text("RULE-FORMULA-COLUMN-MIXED", column=heading))
            operation = "count_values" if function in {"COUNT", "COUNTA"} else _AGGREGATES[function]
            part = Part(operation, (Ref("t", heading),), whole=False)
            part.exact = operation == "average"
            if operation in ("sum", "smallest", "largest"):
                part.when_none = "zero_if_rows"
            parts.append(part)
            return {"part": len(parts) - 1}
        raise ValueError(_text("RULE-FORMULA-TERM-UNSUPPORTED", term=token.value))

    precedence = {"+": 1, "-": 1, "*": 2, "/": 2}

    def expression(minimum: int) -> dict[str, Any]:
        nonlocal position
        left = atom()
        while position < len(tokens):
            token = tokens[position]
            if token.type != "OP_IN" or token.value not in precedence or precedence[token.value] < minimum:
                break
            operator = token.value
            level = precedence[operator]
            position += 1
            right = expression(level + 1)
            left = {"op": operator, "left": left, "right": right}
        return left

    try:
        tree = expression(0)
        if position != len(tokens) or not parts:
            raise ValueError(_text("RULE-FORMULA-TRAILING-SYNTAX"))
    except (ValueError, IndexError) as error:
        return _rejected(unit, str(error))
    measure = _measure(unit, "understood", "")
    measure.form = CalcForm("proposal", [], "", [], [], [], parts, Combine(expression=tree))
    measure.outputs = (str(unit.name),)
    return FormulaRule("understood", "", measure, (sheet.title, str(unit.name)))


def _is_cell_arithmetic(tokens: list[Any]) -> bool:
    allowed = all((token.type == "OPERAND" and token.subtype == "RANGE")
                  or (token.type == "OP_IN" and token.value in ("+", "-", "*", "/"))
                  or (token.type == "PAREN" and token.subtype in ("OPEN", "CLOSE"))
                  or (token.type == "FUNC" and token.subtype == "OPEN" and token.value[:-1].upper() in _AGGREGATES)
                  or (token.type == "FUNC" and token.subtype == "CLOSE") for token in tokens)
    return bool(tokens) and any(token.type == "OP_IN" for token in tokens) \
        and allowed


def formula_rule(content: bytes, unit: Any) -> FormulaRule:
    """Check a formula against its actual workbook cells and return one shared CalcForm measure."""
    from io import BytesIO
    from openpyxl import load_workbook
    from openpyxl.utils.cell import column_index_from_string

    book = load_workbook(BytesIO(content), data_only=False, keep_links=False)
    sheet_name = str(unit.locator).split("!", 1)[0].rsplit(":", 1)[-1]
    address = str(unit.name)
    output_span = _RANGE.fullmatch(address)
    if output_span:
        first_column, first_row, last_column, last_row = output_span.groups()
        horizontal = first_row == last_row and first_column.casefold() != last_column.casefold()
        vertical = first_column.casefold() == last_column.casefold() and first_row != last_row
        if first_column.casefold() != last_column.casefold() and first_row != last_row:
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-BLOCK-COLUMNS", range=address))
        address = f"{first_column}{first_row}"
    if sheet_name not in book.sheetnames or not _CELL.fullmatch(address):
        book.close()
        return _rejected(unit, _text("RULE-FORMULA-PLACE-UNREADABLE", place=unit.locator))
    sheet = book[sheet_name]
    formula = str(unit.evidence).strip()
    if sheet.sheet_state != "visible" or any(sheet.row_dimensions[row].hidden for row in range(1, sheet.max_row + 1)) \
            or any(sheet.column_dimensions[column].hidden for column in sheet.column_dimensions):
        book.close()
        return _rejected(unit, _text("RULE-FORMULA-HIDDEN", place=unit.locator))
    if sheet.auto_filter.ref:
        book.close()
        return _rejected(unit, _text("RULE-FORMULA-FILTERED", place=unit.locator))
    overwritten = _typed_gap(sheet, address)
    if overwritten:
        book.close()
        return _rejected(unit, _text("RULE-FORMULA-TYPED-GAP", cell=overwritten))
    cycle = _cycle_path(book, sheet_name, address)
    if cycle:
        book.close()
        return _rejected(unit, _text("RULE-FORMULA-CYCLE", path=" -> ".join(cycle)))
    try:
        function, args = _arguments(formula)
    except Exception:
        function, args = "", []
    from openpyxl.formula import Tokenizer
    try:
        formula_tokens = Tokenizer(formula).items
    except Exception:
        formula_tokens = []
    if _is_cell_arithmetic(formula_tokens):
        result = _arithmetic_rule(content, unit, sheet, formula)
        book.close()
        return result
    if function == "IFERROR" and len(args) == 2 and any(token.type == "OP_IN" and token.value == "/" for token in args[0]) \
            and len(args[1]) == 1 and args[1][0].type == "OPERAND" \
            and (args[1][0].subtype == "NUMBER" and args[1][0].value == "0"
                 or args[1][0].subtype == "TEXT" and args[1][0].value == '""'):
        result = _arithmetic_rule(content, unit, sheet, formula, args[0])
        if result.measure is not None and result.measure.form is not None:
            result.measure.form.notes.append("no_value_at_zero")
        book.close()
        return result
    if function == "ROUND" and len(args) == 2 and len(args[1]) == 1 and args[1][0].type == "OPERAND" \
            and args[1][0].subtype == "NUMBER" and re.fullmatch(r"-?\d+", args[1][0].value):
        result = _arithmetic_rule(content, unit, sheet, formula, args[0])
        if result.measure is not None and result.measure.form is not None:
            result.measure.form.combine.round = int(args[1][0].value)
            result.measure.form.notes.append("round_display_only")
        book.close()
        return result
    conditional = {"SUMIF": "sum", "COUNTIF": "rows", "AVERAGEIF": "average", "SUMIFS": "sum",
                   "COUNTIFS": "rows", "AVERAGEIFS": "average", "MINIFS": "smallest", "MAXIFS": "largest"}
    if function in conditional:
        try:
            if function.endswith("IFS"):
                if function == "COUNTIFS":
                    if len(args) < 2 or len(args) % 2:
                        raise ValueError(_text("RULE-FORMULA-CRITERION", condition=formula))
                    base = _range_arg(args[0], sheet)
                    pairs = list(zip(args[0::2], args[1::2]))
                    aggregate = None
                else:
                    if len(args) < 3 or len(args) % 2 == 0:
                        raise ValueError(_text("RULE-FORMULA-CRITERION", condition=formula))
                    base = _range_arg(args[0], sheet)
                    pairs = list(zip(args[1::2], args[2::2]))
                    aggregate = base
            else:
                if len(args) not in (2, 3):
                    raise ValueError(_text("RULE-FORMULA-CRITERION", condition=formula))
                first = _range_arg(args[0], sheet)
                pairs = [(args[0], args[1])]
                aggregate = _range_arg(args[2], sheet) if len(args) == 3 else (None if function == "COUNTIF" else first)
                base = aggregate or first
            spans = [base] + [_range_arg(one, sheet) for one, _condition in pairs]
            row_start, row_end = base[1:]
            if row_start < 2:
                raise ValueError(_text("RULE-FORMULA-DATA-HEADING"))
            if any(start != row_start or end != row_end for _column, start, end in spans):
                raise ValueError(_text("RULE-FORMULA-RANGES-MISALIGNED"))
            data_rows, _total_markers = _list_rows(sheet, row_start - 1, tuple(column for column, _start, _end in spans))
            present_rows = len(data_rows)
            last_data_row = data_rows[-1] if data_rows else 1
            if row_start != (data_rows[0] if data_rows else 1) or row_end != last_data_row:
                covered_rows = row_end - row_start + 1
                raise ValueError(_text("RULE-FORMULA-RANGE-COMPLETE", range=f"{row_start}:{row_end}",
                                       covered=covered_rows, present=present_rows))
            filters = []
            group_header = None
            group_column = None
            for (range_tokens, criterion_tokens), (column, _start, _end) in zip(pairs, spans[1:]):
                heading = sheet.cell(row_start - 1, column_index_from_string(column)).value
                if not isinstance(heading, str) or not heading.strip():
                    raise ValueError(_text("RULE-FORMULA-HEADING-MISSING", range=column))
                kind = _column_kind(sheet, column, list(range(row_start, row_end + 1)))
                operator, literal = _criterion(criterion_tokens, sheet)
                criterion_kind = "text" if literal.startswith("'") else "number"
                if kind != "unknown" and kind != criterion_kind:
                    raise ValueError(_text("RULE-FORMULA-CONDITION-TYPE", column=heading))
                test = {"ref": Ref("t", heading), "op": operator, "values": [literal]}
                if literal.startswith("'"):
                    test["of"] = "case_insensitive"
                if output_span is not None and len(criterion_tokens) == 1 and criterion_tokens[0].subtype == "RANGE":
                    criterion_cell = _CELL.fullmatch(criterion_tokens[0].value.replace("$", ""))
                    vertical_group = vertical and criterion_cell and int(criterion_cell.group(2)) == int(output_span.group(2))
                    horizontal_group = horizontal and criterion_cell and int(criterion_cell.group(2)) == int(output_span.group(2)) - 1 \
                        and column_index_from_string(output_span.group(1)) <= column_index_from_string(criterion_cell.group(1)) \
                        <= column_index_from_string(output_span.group(3))
                    if vertical_group or horizontal_group:
                        group_header = heading
                        group_column = criterion_cell.group(1).upper()
                        if not isinstance(group_header, str) or not group_header.strip():
                            raise ValueError(_text("RULE-FORMULA-GROUP-HEADING"))
                        continue
                filters.append(test)
            operation = conditional[function]
            if aggregate is None:
                columns, header = (), ""
            else:
                aggregate_column = aggregate[0]
                header = sheet.cell(row_start - 1, column_index_from_string(aggregate_column)).value
                if not isinstance(header, str) or not header.strip():
                    raise ValueError(_text("RULE-FORMULA-HEADING-MISSING", range=aggregate_column))
                values = [sheet.cell(row, column_index_from_string(aggregate_column)).value
                          for row in range(row_start, row_end + 1)]
                typed = [value for value in values if value is not None]
                if any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal)) for value in typed):
                    raise ValueError(_text("RULE-FORMULA-MIXED-VALUES", column=header, range=f"{row_start}:{row_end}"))
                if operation in ("average", "smallest", "largest") and not typed:
                    raise ValueError(_text("RULE-FORMULA-NO-NUMBERS", column=header, range=f"{row_start}:{row_end}"))
                columns = (Ref("t", header),)
            part = Part(operation, columns, filters=filters, whole=False)
            part.exact = operation == "average"
            if operation == "sum" or operation in ("smallest", "largest"):
                part.when_none = "zero_if_rows"
            measure = _measure(unit, "understood", "")
            measure.name = header or str(unit.name)
            groups = [{"of": "", "alias": "t", "column": group_header}] if group_header else []
            measure.form = CalcForm("proposal", [], "", [], groups, [0] if groups else [], [part], Combine())
            measure.group_names = (group_header,) if group_header else ()
            measure.outputs = (measure.name,)
            place = (sheet_name, address)
            grouped_outputs = ()
            if group_header and output_span and group_column:
                output_column, first_row, last_column, last_row = output_span.groups()
                if horizontal:
                    from openpyxl.utils.cell import column_index_from_string, get_column_letter
                    grouped_outputs = tuple((sheet_name, f"{get_column_letter(column)}{first_row}",
                                             str(sheet[f"{get_column_letter(column)}{int(first_row) - 1}"].value or ""))
                                            for column in range(column_index_from_string(output_column),
                                                                column_index_from_string(last_column) + 1))
                else:
                    grouped_outputs = tuple((sheet_name, f"{output_column}{row}",
                                             str(sheet[f"{group_column}{row}"].value or ""))
                                            for row in range(int(first_row), int(last_row) + 1))
            book.close()
            return FormulaRule("understood", "", measure, place, grouped_outputs)
        except (ValueError, TypeError) as error:
            book.close()
            return _rejected(unit, str(error))
    if function == "SUMPRODUCT":
        try:
            filters = []
            if len(args) == 2:
                ranges = [_range_arg(item, sheet) for item in args]
                columns = [item[0] for item in ranges]
            elif len(args) == 1 and len(args[0]) == 7:
                tokens = args[0]
                if (tokens[0].type, tokens[0].subtype) != ("PAREN", "OPEN") \
                        or tokens[2].type != "OP_IN" or tokens[2].value != "=" \
                        or (tokens[4].type, tokens[4].subtype) != ("PAREN", "CLOSE") \
                        or tokens[5].type != "OP_IN" or tokens[5].value != "*":
                    raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-SHAPE"))
                criteria_range = _range_arg([tokens[1]], sheet)
                product_range = _range_arg([tokens[6]], sheet)
                operator, literal = _criterion([tokens[3]], sheet)
                ranges = [criteria_range, product_range]
                columns = [product_range[0]]
                heading = sheet.cell(criteria_range[1] - 1, column_index_from_string(criteria_range[0])).value
                if not isinstance(heading, str) or not heading.strip():
                    raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-CONDITION"))
                kind = _column_kind(sheet, criteria_range[0], list(range(criteria_range[1], criteria_range[2] + 1)))
                criterion_kind = "text" if literal.startswith("'") else "number"
                if kind != "unknown" and kind != criterion_kind:
                    raise ValueError(_text("RULE-FORMULA-CONDITION-TYPE", column=heading))
                test = {"ref": Ref("t", heading), "op": operator, "values": [literal]}
                if literal.startswith("'"):
                    test["of"] = "case_insensitive"
                filters.append(test)
            else:
                raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-SHAPE"))
            if any(start < 2 or start != ranges[0][1] or end != ranges[0][2]
                   for _column, start, end in ranges):
                raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-ALIGNED"))
            data_rows, _total_markers = _list_rows(sheet, ranges[0][1] - 1, tuple(columns))
            if not data_rows or ranges[0][1] != data_rows[0] or ranges[0][2] != data_rows[-1]:
                raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-COMPLETE"))
            names = []
            for column in columns:
                heading = sheet.cell(ranges[0][1] - 1, column_index_from_string(column)).value
                values = [sheet.cell(row, column_index_from_string(column)).value for row in data_rows]
                if not isinstance(heading, str) or not heading.strip():
                    raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-HEADING"))
                if any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal)) for value in values
                       if value is not None):
                    raise ValueError(_text("RULE-FORMULA-SUMPRODUCT-MIXED", column=heading))
                names.append(heading)
            part = Part("sum", tuple(Ref("t", name) for name in names), filters=filters, when_none="zero_if_rows")
            measure = _measure(unit, "understood", "")
            measure.name = str(names[-1])
            measure.form = CalcForm("proposal", [], "", [], [], [], [part], Combine())
            measure.outputs = (measure.name,)
            place = (sheet_name, address)
            book.close()
            return FormulaRule("understood", "", measure, place)
        except (ValueError, TypeError) as error:
            book.close()
            return _rejected(unit, str(error))
    if function in _AGGREGATES and len(args) == 1:
        try:
            first_col, first_row, last_row = _range_arg(args[0], sheet)
        except ValueError:
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-RANGE-SHAPE", range=formula))
        if first_row < 2:
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-RANGE-SHAPE", range=formula))
        column = column_index_from_string(first_col)
        header_row = first_row - 1
        header = sheet.cell(header_row, column).value
        data_rows, _total_markers = _list_rows(sheet, header_row, (column,))
        present_rows = len(data_rows)
        covered_rows = last_row - first_row + 1
        last_data_row = data_rows[-1] if data_rows else 1
        if first_row != (data_rows[0] if data_rows else 1) or last_row != last_data_row:
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-RANGE-COMPLETE", range=formula,
                                         covered=covered_rows, present=present_rows))
        if not isinstance(header, str) or not header.strip():
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-HEADING-MISSING", range=formula))
        values = [sheet.cell(row, column).value for row in range(first_row, last_row + 1)]
        typed = [value for value in values if value is not None]
        if function != "COUNTA" and any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal)) for value in typed):
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-MIXED-VALUES", column=header, range=formula))
        operation = _AGGREGATES[function]
        if function in {"COUNT", "COUNTA"}:
            operation = "count_values"
        if operation in ("average", "smallest", "largest") and not typed:
            book.close()
            return _rejected(unit, _text("RULE-FORMULA-NO-NUMBERS", column=header, range=formula))
        part = Part(operation, (Ref("t", header),), whole=False)
        part.exact = operation == "average"
        if operation == "sum" or operation in ("smallest", "largest"):
            part.when_none = "zero_if_rows"
        form = CalcForm("proposal", [], "", [], [], [], [part], Combine())
        measure = type("FormulaMeasure", (), {"name": str(header), "unit_id": unit.id, "place": unit.locator,
                                               "state": "understood", "reason": "", "names": (), "form": form,
                                               "outputs": (str(header),), "group_names": (), "period": "all"})()
        place = (sheet_name, address)
        book.close()
        return FormulaRule("understood", "", measure, place)
    book.close()
    return _rejected(unit, _text("RULE-FORMULA-UNSUPPORTED", formula=formula))


def bind_formula_measure(measure: Any, table_name: str) -> Any:
    """Complete a checked aggregate with the table selected by the existing rule binder."""
    from autorag.engine.rule_form import group_sql
    from autorag.engine.rule_rows import from_sql

    measure.form.tables = [{"name": table_name, "alias": "t", "join": "", "on": [], "on_filters": []}]
    measure.form.counted_table = "t"
    measure.form.from_sql = from_sql(measure.form.tables)
    measure.form.group_sql = ", ".join(group_sql(group) for group in measure.form.groups)
    for part in measure.form.parts:
        operation = {"sum": "SUM", "average": "AVG", "smallest": "MIN", "largest": "MAX"}.get(part.operation, "COUNT")
        operand = " * ".join(ref.sql() for ref in part.columns) if part.columns else "*"
        if part.exact and part.columns:
            operand = f"CAST({operand} AS FLOAT)"
        where = " AND ".join(condition_sql(test) for test in part.filters)
        selected = [f"{group_sql(group)} AS [g{index}]" for index, group in enumerate(measure.form.groups)]
        selected.append(f"{operation}({operand}) AS [value]")
        part.text = f"SELECT {', '.join(selected)} FROM {measure.form.from_sql}" \
            + (f" WHERE {where}" if where else "")
        if measure.form.group_sql:
            part.text += f" GROUP BY {measure.form.group_sql}"
    return measure

