"""Translate supported workbook formulas into the report rule calculation contract.

The workbook is read, never calculated. A formula is understood only when every range is a whole column of a list in
this workbook and every value in it means the same to Excel and to the app; anything else is refused with its reason."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO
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
    ranges: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (sheet, range, heading) of every column used
    lists: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (sheet, every heading of the list used)
    same_cells: tuple[str, ...] = ()  # further cells that hold the very same formula


class _No(Exception):
    """Not understood; the text is the plain reason."""


_AGGREGATES = {"SUM": "sum", "COUNT": "count_values", "COUNTA": "count_values", "AVERAGE": "average",
               "MIN": "smallest", "MAX": "largest"}
_CONDITIONAL = {"SUMIF": "sum", "COUNTIF": "rows", "AVERAGEIF": "average", "SUMIFS": "sum", "COUNTIFS": "rows",
                "AVERAGEIFS": "average", "MINIFS": "smallest", "MAXIFS": "largest"}
_AGGREGATING = ("SUM(", "SUBTOTAL(", "AGGREGATE(", "COUNT(", "COUNTA(", "AVERAGE(", "MIN(", "MAX(")
_CELL = re.compile(r"^(\$?)([A-Z]{1,3})(\$?)(\d+)$", re.IGNORECASE)
_RANGE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)$", re.IGNORECASE)
_STRUCTURED = re.compile(r"^([\w.]+)\[([^\[\]]+)\]$")
_CRITERION = re.compile(r"^(<=|>=|<>|=|<|>)(.*)$", re.DOTALL)
_NUMBER = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)")
_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2}


def _no(key: str, **values: Any) -> _No:
    from autorag.engine.config import get_message

    return _No(get_message(key, **values))


def _say(key: str, **values: Any) -> str:
    from autorag.engine.config import get_message

    return get_message(key, **values)


def _tokens(formula: str) -> list[Any]:
    from openpyxl.formula import Tokenizer

    return [token for token in Tokenizer(formula).items if token.type != "WHITE-SPACE"]


def _function(token: Any) -> str:
    name = token.value[:-1].upper().lstrip("@")
    return name.removeprefix("_XLFN.").removeprefix("_XLWS.")


def _arguments(tokens: list[Any], start: int) -> tuple[list[list[Any]], int]:
    """The arguments of the call opening at `start`, and the position behind its closing bracket."""
    args: list[list[Any]] = [[]]
    depth = 0
    for at in range(start + 1, len(tokens)):
        token = tokens[at]
        if token.subtype == "OPEN" and token.type in ("FUNC", "PAREN", "ARRAY"):
            depth += 1
        elif token.subtype == "CLOSE" and token.type in ("FUNC", "PAREN", "ARRAY"):
            if depth == 0:
                return args, at + 1
            depth -= 1
        if token.type == "SEP" and token.subtype == "ARG" and depth == 0:
            args.append([])
        else:
            args[-1].append(token)
    raise _no("RULE-FORMULA-PARENTHESES")


def _split_sheet(value: str, default: str) -> tuple[str, str]:
    prefix, mark, address = value.rpartition("!")
    if not mark:
        return default, value
    return prefix.strip("'").replace("''", "'"), address


def _text_of(value: Any) -> str:
    return value.strip().casefold() if isinstance(value, str) else ""


def _total_words() -> frozenset[str]:
    return frozenset(_say(f"RULE-FORMULA-TOTAL-{number}").casefold() for number in (1, 2, 3))


@dataclass
class _List:
    sheet: Any
    header_row: int
    columns: dict[int, str]  # column number -> heading
    rows: list[int]


@dataclass
class _Draft:
    """What one formula needs, gathered while it is read."""
    parts: list[Part] = field(default_factory=list)
    names: list[str] = field(default_factory=list)  # one name for each part
    ranges: dict[tuple[str, str], str] = field(default_factory=dict)
    lists: dict[str, tuple[str, ...]] = field(default_factory=dict)
    group: str = ""


class _Reader:
    def __init__(self, book: Any) -> None:
        self.book = book
        self._criterion_cells: set[tuple[str, str]] | None = None

    # ---- the sheet and the list --------------------------------------------------------------------------------------

    def sheet(self, name: str) -> Any:
        if "[" in name or name not in self.book.sheetnames:
            raise _no("RULE-FORMULA-REFERENCE-LOCAL", place=name)
        return self.book[name]

    def check_shown(self, sheet: Any) -> None:
        if sheet.sheet_state != "visible" or any(one.hidden for one in sheet.row_dimensions.values()) \
                or any(one.hidden for one in sheet.column_dimensions.values()):
            raise _no("RULE-FORMULA-HIDDEN", place=sheet.title)
        if sheet.auto_filter.ref or any(table.autoFilter is not None and table.autoFilter.filterColumn
                                        for table in sheet.tables.values()):
            raise _no("RULE-FORMULA-FILTERED", place=sheet.title)

    def criterion_cells(self) -> set[tuple[str, str]]:
        """Cells some formula names one by one: they are not values of a list."""
        if self._criterion_cells is None:
            found: set[tuple[str, str]] = set()
            for sheet in self.book.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.data_type != "f" or not isinstance(cell.value, str):
                            continue
                        for token in _tokens(cell.value):
                            if token.type == "OPERAND" and token.subtype == "RANGE":
                                name, address = _split_sheet(token.value, sheet.title)
                                if _CELL.match(address):
                                    found.add((name, address.replace("$", "").upper()))
            self._criterion_cells = found
        return self._criterion_cells

    def _totals_formula(self, cell: Any) -> bool:
        """A formula in a list's own column that adds up cells above it: a total row, with or without the word."""
        from openpyxl.utils.cell import range_boundaries

        if cell.data_type != "f" or not isinstance(cell.value, str):
            return False
        upper = cell.value.upper()
        if not any(name in upper for name in _AGGREGATING):
            return False
        for token in _tokens(cell.value):
            if token.type != "OPERAND" or token.subtype != "RANGE" or "!" in token.value or ":" not in token.value:
                continue
            try:
                first_column, first_row, last_column, _last_row = range_boundaries(token.value.replace("$", ""))
            except ValueError:
                continue
            if first_column == cell.column == last_column and first_row is not None and first_row < cell.row:
                return True
        return False

    def find_list(self, sheet: Any, column: int, first_row: int) -> _List:
        from openpyxl.utils.cell import range_boundaries

        for table in sheet.tables.values():
            left, top, right, bottom = range_boundaries(table.ref)
            header = top + int(getattr(table, "headerRowCount", 1) or 0) - 1
            if left <= column <= right and header < first_row <= bottom:
                columns = {at: str(sheet.cell(header, at).value or "").strip() for at in range(left, right + 1)}
                end = bottom - int(getattr(table, "totalsRowCount", 0) or 0)
                return _List(sheet, header, columns, list(range(header + 1, end + 1)))
        header = first_row - 1
        if header < 1:
            raise _no("RULE-FORMULA-DATA-HEADING")

        def block(row: int) -> list[int]:
            found = [column]
            while found[0] > 1 and sheet.cell(row, found[0] - 1).value is not None:
                found.insert(0, found[0] - 1)
            while sheet.cell(row, found[-1] + 1).value is not None:
                found.append(found[-1] + 1)
            return found

        if sheet.cell(header, column).value is None:
            raise _no("RULE-FORMULA-HEADING-MISSING", range=sheet.cell(header, column).coordinate)
        # a range that starts late: the heading is higher up, above further data rows
        while header > 1 and sheet.cell(header - 1, column).value is not None \
                and all(sheet.cell(header - 1, at).value is not None for at in block(header)):
            header -= 1
        numbers = block(header)
        words = _total_words()
        rows: list[int] = []
        for row in range(header + 1, sheet.max_row + 1):
            cells = [sheet.cell(row, at) for at in numbers]
            if all(cell.value is None for cell in cells):
                break
            if any(_text_of(cell.value) in words or self._totals_formula(cell) for cell in cells):
                break
            rows.append(row)
        columns = {at: str(sheet.cell(header, at).value).strip() for at in numbers}
        return _List(sheet, header, columns, rows)

    def column(self, token_list: list[Any], home: Any, draft: _Draft) -> tuple[_List, int, str]:
        """One range argument as (its list, column number, heading); only a whole column of a list passes."""
        from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

        if len(token_list) != 1 or token_list[0].type != "OPERAND" or token_list[0].subtype != "RANGE":
            raise _no("RULE-FORMULA-RANGE-SHAPE", range="".join(t.value for t in token_list))
        written = token_list[0].value
        structured = _STRUCTURED.match(written)
        if structured:
            table_name, column_name = structured.groups()
            found = next(((sheet, table) for sheet in self.book.worksheets for table in sheet.tables.values()
                          if table.displayName.casefold() == table_name.casefold()), None)
            names = [c.name.casefold() for c in found[1].tableColumns] if found else []
            if column_name.casefold() not in names:
                raise _no("RULE-FORMULA-RANGE-SHAPE", range=written)
            sheet = found[0]
            left, top, _right, bottom = range_boundaries(found[1].ref)
            number = left + names.index(column_name.casefold())
            first = top + int(getattr(found[1], "headerRowCount", 1) or 0)
            last = bottom - int(getattr(found[1], "totalsRowCount", 0) or 0)
        else:
            name, address = _split_sheet(written, home.title)
            match = _RANGE.match(address)
            if not match or match.group(1).upper() != match.group(3).upper():
                raise _no("RULE-FORMULA-RANGE-SHAPE", range=written)
            sheet = self.sheet(name)
            number = column_index_from_string(match.group(1).upper())
            first, last = int(match.group(2)), int(match.group(4))
        self.check_shown(sheet)
        data = self.find_list(sheet, number, first)
        if data.rows and first == data.rows[0] and last > data.rows[-1] + 1 \
                and all(sheet.cell(data.rows[-1] + 1, at).value is None for at in data.columns) \
                and any(sheet.cell(row, number).value is not None for row in range(data.rows[-1] + 2, last + 1)):
            raise _no("RULE-FORMULA-EMPTY-ROW", range=written, row=data.rows[-1] + 1)
        if not data.rows or first != data.rows[0] or last != data.rows[-1]:
            raise _no("RULE-FORMULA-RANGE-COMPLETE", range=written, covered=max(last - first + 1, 0),
                      present=len(data.rows))
        heading = data.columns.get(number, "")
        if not isinstance(sheet.cell(data.header_row, number).value, str) or not heading or heading.startswith("="):
            raise _no("RULE-FORMULA-HEADING-MISSING", range=written)
        if sum(1 for other in data.columns.values() if other.casefold() == heading.casefold()) > 1:
            raise _no("RULE-FORMULA-HEADING-TWICE", column=heading)
        words = _total_words()
        for row in range(data.rows[-1] + 1, sheet.max_row + 1):
            cell = sheet.cell(row, number)
            if cell.value is None or cell.data_type == "f" or (sheet.title, cell.coordinate) in self.criterion_cells():
                continue
            if any(_text_of(sheet.cell(row, at).value) in words for at in data.columns):
                continue
            raise _no("RULE-FORMULA-BELOW-LIST", cell=cell.coordinate, column=heading)
        letter = get_column_letter(number)
        draft.ranges[(sheet.title, f"{letter}{first}:{letter}{last}")] = heading
        draft.lists[sheet.title] = tuple(h for h in data.columns.values() if h and not h.startswith("="))
        return data, number, heading

    def values(self, data: _List, number: int) -> list[Any]:
        """The values of one column as Excel sees them; a column computed or holding errors is refused."""
        found = []
        heading = data.columns[number]
        for row in data.rows:
            cell = data.sheet.cell(row, number)
            if cell.data_type == "f" and str(cell.value).upper() in ("=TRUE()", "=FALSE()"):
                found.append(str(cell.value).upper() == "=TRUE()")  # how LibreOffice saves TRUE and FALSE
            elif cell.data_type == "f":
                if cell.value != '=""':
                    raise _no("RULE-FORMULA-COMPUTED-COLUMN", column=heading)
                found.append("")
            elif cell.data_type == "e":
                raise _no("RULE-FORMULA-ERROR-VALUES", column=heading)
            elif cell.value is not None:
                found.append(cell.value)
        return found

    def numbers(self, data: _List, number: int) -> list[Any]:
        values = self.values(data, number)
        heading = data.columns[number]
        for value in values:
            kind = _kind(value)
            if kind != "number":
                raise _no("RULE-FORMULA-HOLDS-" + kind.upper(), column=heading)
        return values

    # ---- conditions ---------------------------------------------------------------------------------------------------

    def criterion(self, tokens: list[Any], home: Any) -> tuple[str, str, Any]:
        """(operator, value as text, the value as written) of one condition."""
        if len(tokens) != 1 or tokens[0].type != "OPERAND":
            raise _no("RULE-FORMULA-CRITERION", condition="".join(t.value for t in tokens))
        token = tokens[0]
        if token.subtype == "TEXT":
            value: Any = token.value[1:-1].replace('""', '"')
        elif token.subtype == "NUMBER":
            value = token.value
        elif token.subtype == "RANGE":
            name, address = _split_sheet(token.value, home.title)
            if not _CELL.match(address):
                raise _no("RULE-FORMULA-CRITERION", condition=token.value)
            cell = self.sheet(name)[address.replace("$", "")]
            if cell.data_type == "f":
                raise _no("RULE-FORMULA-CRITERION-COMPUTED", place=cell.coordinate)
            value = cell.value
            if value is None:
                raise _no("RULE-FORMULA-CRITERION-EMPTY", condition=token.value)
            if _kind(value) not in ("number", "text"):
                raise _no("RULE-FORMULA-CRITERION", condition=token.value)
            value = str(value)
        else:
            raise _no("RULE-FORMULA-CRITERION", condition=token.value)
        match = _CRITERION.match(value)
        operator, text = match.groups() if match else ("=", value)
        if any(mark in text for mark in ("*", "?", "~")):
            raise _no("RULE-FORMULA-WILDCARD", condition=value)
        if not text:
            raise _no("RULE-FORMULA-CRITERION-EMPTY", condition=value or '""')
        return operator, text, value

    def test(self, data: _List, number: int, operator: str, text: str) -> dict[str, Any]:
        heading = data.columns[number]
        values = self.values(data, number)
        kinds = {_kind(value) for value in values}
        if len(kinds) > 1 or kinds - {"number", "text"}:
            raise _no("RULE-FORMULA-CONDITION-TYPE", column=heading)
        numeric = bool(_NUMBER.fullmatch(text))
        if kinds and (kinds == {"number"}) != numeric:
            raise _no("RULE-FORMULA-CONDITION-TYPE", column=heading)
        if not numeric:
            if operator not in ("=", "<>"):
                raise _no("RULE-FORMULA-TEXT-ORDER", column=heading)
            if text != text.strip() or any(value != value.strip() for value in values):
                raise _no("RULE-FORMULA-BLANKS", column=heading)
        literal = text if numeric else "'" + text.replace("'", "''") + "'"
        return {"ref": Ref("t", heading), "op": operator, "values": [literal]}

    # ---- figures ------------------------------------------------------------------------------------------------------

    def part(self, draft: _Draft, operation: str, heading: str, tests: list[dict[str, Any]]) -> dict[str, Any]:
        columns = (Ref("t", heading),) if heading and operation != "rows" else ()
        part = Part(operation, columns, filters=list(tests), whole=False)
        part.exact = operation == "average"
        if operation in ("sum", "smallest", "largest"):
            part.when_none = "zero_if_rows"
        draft.parts.append(part)
        words = " ".join(str(t["values"][0]).strip("'") for t in tests)
        name = _say("RULE-FORMULA-NAME-" + operation.upper().replace("_", "-"), column=heading)
        draft.names.append(f"{name} {words}".strip())
        return {"part": len(draft.parts) - 1}

    def aggregate(self, function: str, args: list[list[Any]], home: Any, draft: _Draft) -> dict[str, Any]:
        if len(args) != 1:
            raise _no("RULE-FORMULA-FUNCTION-ARGUMENTS", function=function)
        data, number, heading = self.column(args[0], home, draft)
        values = self.values(data, number) if function == "COUNTA" else self.numbers(data, number)
        operation = _AGGREGATES[function]
        if operation in ("average", "smallest", "largest") and not values:
            raise _no("RULE-FORMULA-NO-NUMBERS", column=heading, range="")
        return self.part(draft, operation, heading, [])

    def conditional(self, function: str, args: list[list[Any]], home: Any, draft: _Draft,
                    group_at: int | None) -> dict[str, Any]:
        """`group_at`: the condition (by number) that names one group for each cell of a repeated block."""
        operation = _CONDITIONAL[function]
        written = function + "()"
        if function.endswith("IFS"):
            first = 0 if function == "COUNTIFS" else 1
            if len(args) < first + 2 or (len(args) - first) % 2:
                raise _no("RULE-FORMULA-FUNCTION-ARGUMENTS", function=written)
            pairs = list(zip(args[first::2], args[first + 1::2]))
            target = args[0] if first else None
        else:
            if len(args) not in ((2,) if function == "COUNTIF" else (2, 3)):
                raise _no("RULE-FORMULA-FUNCTION-ARGUMENTS", function=written)
            pairs = [(args[0], args[1])]
            target = None if function == "COUNTIF" else args[2] if len(args) == 3 else args[0]
        figure = self.column(target, home, draft) if target is not None else None
        heading = ""
        if figure is not None:
            self.numbers(figure[0], figure[1])
            heading = figure[2]
        tests: list[dict[str, Any]] = []
        shape = None if figure is None else (figure[0].sheet.title, tuple(figure[0].rows))
        for number, (range_tokens, condition) in enumerate(pairs):
            data, column, name = self.column(range_tokens, home, draft)
            here = (data.sheet.title, tuple(data.rows))
            if shape is not None and here != shape:
                raise _no("RULE-FORMULA-RANGES-MISALIGNED")
            shape = here
            operator, text, _raw = self.criterion(condition, home)
            test = self.test(data, column, operator, text)
            if number == group_at:
                if operator != "=":
                    raise _no("RULE-FORMULA-GROUP-CONDITION")
                draft.group = name
                continue
            tests.append(test)
        columns = [t["ref"].column.casefold() for t in tests] + ([draft.group.casefold()] if draft.group else [])
        if len(set(columns)) != len(columns):
            raise _no("RULE-FORMULA-TWO-ON-ONE")
        negated = [t for t in tests if t["op"] == "<>"]
        if not negated:
            return self.part(draft, operation, heading, tests)
        # "everything but x" is counted as all minus x, so that empty cells stay counted, as Excel counts them
        if len(negated) > 1 or draft.group or operation not in ("sum", "rows", "average"):
            raise _no("RULE-FORMULA-NOT-EQUAL")
        rest = [t for t in tests if t["op"] != "<>"]
        equal = rest + [{**negated[0], "op": "="}]
        named = f"{_say('RULE-FORMULA-NAME-NOT')} {str(negated[0]['values'][0]).strip(chr(39))}"

        def less(kind: str) -> dict[str, Any]:
            whole = self.part(draft, kind, heading, rest)
            one = self.part(draft, kind, heading, equal)
            draft.names[whole["part"]] = f"{draft.names[whole['part']]} {named}"
            return {"op": "-", "left": whole, "right": one}

        if operation == "average":
            return {"op": "/", "left": less("sum"), "right": less("count_values")}
        return less(operation)

    def sumproduct(self, args: list[list[Any]], home: Any, draft: _Draft) -> dict[str, Any]:
        tests: list[dict[str, Any]] = []
        if len(args) == 2:
            found = [self.column(one, home, draft) for one in args]
        elif len(args) == 1 and len(args[0]) == 7 and args[0][0].type == "PAREN" and args[0][2].value == "=" \
                and args[0][4].type == "PAREN" and args[0][5].value == "*":
            tokens = args[0]
            data, number, _name = self.column([tokens[1]], home, draft)
            operator, text, raw = self.criterion([tokens[3]], home)
            if operator != "=" or _CRITERION.match(str(raw)):  # here "=" compares the text itself
                raise _no("RULE-FORMULA-SUMPRODUCT-SHAPE")
            tests = [self.test(data, number, "=", text)]
            found = [(data, number, _name), self.column([tokens[6]], home, draft)]
        else:
            raise _no("RULE-FORMULA-SUMPRODUCT-SHAPE")
        if (found[0][0].sheet.title, found[0][0].rows) != (found[1][0].sheet.title, found[1][0].rows):
            raise _no("RULE-FORMULA-SUMPRODUCT-ALIGNED")
        factors = found[1:] if tests else found
        for data, number, _name in factors:
            self.numbers(data, number)
        names = tuple(name for _data, _number, name in factors)
        draft.parts.append(Part("sum", tuple(Ref("t", n) for n in names), filters=tests, whole=False,
                                when_none="zero_if_rows"))
        draft.names.append(" ".join([*names, *(str(t["values"][0]).strip("'") for t in tests)]))
        return {"part": len(draft.parts) - 1}

    # ---- expressions --------------------------------------------------------------------------------------------------

    def expression(self, tokens: list[Any], home: Any, draft: _Draft, seen: tuple[tuple[str, str], ...],
                   group_at: int | None = None) -> dict[str, Any]:
        position = 0

        def atom() -> dict[str, Any]:
            nonlocal position
            if position >= len(tokens):
                raise _no("RULE-FORMULA-EXPRESSION-INCOMPLETE")
            token = tokens[position]
            if token.type == "PAREN" and token.subtype == "OPEN":
                position += 1
                value = binary(0)
                if position >= len(tokens) or tokens[position].type != "PAREN":
                    raise _no("RULE-FORMULA-PARENTHESES")
                position += 1
                return value
            if token.type == "OPERAND" and token.subtype == "RANGE":
                position += 1
                return self.follow(token.value, home, draft, seen)
            if token.type == "FUNC" and token.subtype == "OPEN":
                function = _function(token)
                args, position = _arguments(tokens, position)
                if function in _AGGREGATES:
                    return self.aggregate(function, args, home, draft)
                if function in _CONDITIONAL:
                    return self.conditional(function, args, home, draft, group_at)
                if function == "SUMPRODUCT":
                    return self.sumproduct(args, home, draft)
                raise _no("RULE-FORMULA-FUNCTION-UNSUPPORTED", function=function)
            raise _no("RULE-FORMULA-TERM-UNSUPPORTED", term=token.value)

        def binary(minimum: int) -> dict[str, Any]:
            nonlocal position
            left = atom()
            while position < len(tokens):
                token = tokens[position]
                if token.type != "OPERATOR-INFIX":
                    break
                if token.value not in _PRECEDENCE or _PRECEDENCE[token.value] < minimum:
                    break
                position += 1
                right = binary(_PRECEDENCE[token.value] + 1)
                left = {"op": token.value, "left": left, "right": right}
            return left

        tree = binary(0)
        if position != len(tokens):
            raise _no("RULE-FORMULA-TRAILING-SYNTAX")
        return tree

    def follow(self, written: str, home: Any, draft: _Draft, seen: tuple[tuple[str, str], ...]) -> dict[str, Any]:
        """A cell of the workbook used in arithmetic: its own formula, followed to the end."""
        name, address = _split_sheet(written, home.title)
        if not _CELL.match(address):
            raise _no("RULE-FORMULA-REFERENCE-CELL", place=written)
        sheet = self.sheet(name)
        cell = sheet[address.replace("$", "").upper()]
        key = (sheet.title, cell.coordinate)
        if key in seen:
            path = " -> ".join(f"{s}!{c}" for s, c in (*seen[seen.index(key):], key))
            raise _no("RULE-FORMULA-CYCLE", path=path)
        if cell.data_type != "f" or not isinstance(cell.value, str):
            raise _no("RULE-FORMULA-REFERENCE-NOT-FORMULA", place=cell.coordinate)
        self.check_shown(sheet)
        tokens = _tokens(cell.value)
        if tokens and tokens[0].type == "FUNC" and _function(tokens[0]) in ("ROUND", "IFERROR"):
            # the cell that uses it uses the rounded (or replaced) value: not the same calculation
            raise _no("RULE-FORMULA-REFERENCE-UNSUPPORTED", place=cell.coordinate, reason=_function(tokens[0]))
        return self.expression(tokens, sheet, draft, (*seen, key))

    def whole(self, formula: str, home: Any, place: str, draft: _Draft, group_at: int | None) -> tuple[dict, Combine, list]:
        """(tree, how it is shown, notes) of a cell's formula, with ROUND and IFERROR around it taken off."""
        tokens = _tokens(formula)
        digits: int | None = None
        notes: list[str] = []
        while tokens and tokens[0].type == "FUNC" and _function(tokens[0]) in ("ROUND", "IFERROR"):
            function = _function(tokens[0])
            args, end = _arguments(tokens, 0)
            if end != len(tokens):
                break
            second = args[1] if len(args) == 2 else []
            written = second[0].value if len(second) == 1 else None
            if function == "ROUND" and digits is None and written and re.fullmatch(r"-?\d+", written):
                digits = int(written)
                notes.append("round_display_only")
            elif function == "IFERROR" and written in ("0", '""') and any(t.value == "/" for t in args[0]):
                notes.append("no_value_at_zero")
            else:
                raise _no("RULE-FORMULA-UNSUPPORTED", formula=formula)
            tokens = args[0]
        tree = self.expression(tokens, home, draft, ((home.title, place),), group_at)
        if not draft.parts:
            raise _no("RULE-FORMULA-UNSUPPORTED", formula=formula)
        plain = tree == {"part": 0} and digits is None
        return tree, Combine() if plain else Combine(expression=tree, round=digits), notes


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "truth"
    if isinstance(value, (int, float, Decimal)):
        return "number"
    if isinstance(value, str):
        return "text"
    return "date"


def _overwritten(sheet: Any, place: str) -> str | None:
    """A typed number between two cells of a formula block: somebody wrote over a formula."""
    from autorag.engine.rule_excel import _relative_formula

    current = sheet[place]
    if current.data_type != "f":
        return None
    signature = _relative_formula(str(current.value), current.row, current.column)
    for line, at in ((list(sheet.iter_cols(min_col=current.column, max_col=current.column))[0], current.row),
                     (sheet[current.row], current.column)):
        same = [index for index, cell in enumerate(line, 1) if cell.data_type == "f"
                and _relative_formula(str(cell.value), cell.row, cell.column) == signature]
        for other in same:
            start, end = sorted((other, at))
            for cell in line[start:end - 1]:
                if isinstance(cell.value, (int, float, Decimal)) and not isinstance(cell.value, bool):
                    return cell.coordinate
    return None


def _moving(formula: str, down: bool) -> list[Any]:
    """The references that change from one cell of a block to the next."""
    found = []
    for token in _tokens(formula):
        if token.type != "OPERAND" or token.subtype != "RANGE" or "[" in token.value:
            continue
        address = token.value.rpartition("!")[2]
        for end in address.split(":"):
            match = re.match(r"^(\$?)[A-Z]{0,3}(\$?)\d*$", end, re.IGNORECASE)
            if match and not match.group(2 if down else 1):
                found.append(token)
                break
    return found


def _group_condition(formula: str, cells: list[Any], down: bool) -> int | None:
    """Which condition of a repeated SUMIF/COUNTIF... names the group of each cell; None: not such a block."""
    tokens = _tokens(formula)
    if not tokens or tokens[0].type != "FUNC" or _function(tokens[0]) not in _CONDITIONAL:
        return None
    args, end = _arguments(tokens, 0)
    moving = _moving(formula, down)
    if end != len(tokens) or len(moving) != 1:
        return None
    function = _function(tokens[0])
    first = 1 if function.endswith("IFS") and function != "COUNTIFS" else 0
    if function.endswith("IFS"):
        conditions = args[first + 1::2]
    else:
        conditions = args[1:2]
    for number, condition in enumerate(conditions):
        if len(condition) != 1 or condition[0].value != moving[0].value:
            continue
        match = _CELL.match(condition[0].value)
        if not match:
            return None
        from openpyxl.utils.cell import column_index_from_string

        if down and int(match.group(4)) == cells[0].row:
            return number
        if not down and column_index_from_string(match.group(2).upper()) == cells[0].column:
            return number
    return None


def _measure(unit: Any, name: str, state: str, reason: str) -> Any:
    from autorag.engine.rule_chain import Measure

    measure = Measure(name, unit.id, unit.locator, state, reason, ())
    measure.said = reason  # the page says this sentence
    return measure


def _rejected(unit: Any, reason: str) -> FormulaRule:
    return FormulaRule("not_understood", reason, _measure(unit, str(unit.name), "not_understood", reason))


def _label(sheet: Any, cell: Any) -> str:
    """The report's own words for one figure: the text directly left of it."""
    if cell.column == 1:
        return ""
    left = sheet.cell(cell.row, cell.column - 1)
    text = left.value.strip() if left.data_type != "f" and isinstance(left.value, str) else ""
    return text if re.search(r"[^\W\d_]", text) and text.casefold() not in _total_words() else ""


def _one(reader: _Reader, unit: Any, sheet: Any, cell: Any, group: tuple[int, list[Any], bool] | None,
         label: str) -> FormulaRule:
    draft = _Draft()
    formula = str(cell.value).strip()
    tree, combine, notes = reader.whole(formula, sheet, cell.coordinate, draft, group[0] if group else None)
    grouped: list[tuple[str, str, str]] = []
    if group:
        number, cells, down = group
        tokens = _tokens(formula)
        args, _end = _arguments(tokens, 0)
        function = _function(tokens[0])
        first = 1 if function.endswith("IFS") and function != "COUNTIFS" else 0
        condition = args[first + 1 + 2 * number] if function.endswith("IFS") else args[1]
        match = _CELL.match(condition[0].value)
        from openpyxl.utils.cell import column_index_from_string

        column = column_index_from_string(match.group(2).upper())
        for index, output in enumerate(cells):
            holder = sheet.cell(int(match.group(4)) + index, column) if down \
                else sheet.cell(int(match.group(4)), column + index)
            value = holder.value
            if holder.data_type == "f" or value is None or _kind(value) not in ("number", "text"):
                raise _no("RULE-FORMULA-GROUP-LABEL", place=holder.coordinate)
            text = str(value)
            if not text or text != text.strip() or _CRITERION.match(text) or any(m in text for m in "*?~"):
                raise _no("RULE-FORMULA-GROUP-LABEL", place=holder.coordinate)
            grouped.append((sheet.title, output.coordinate, text))
    if label:
        name = label
    elif group:
        name = draft.parts[0].columns[0].column if draft.parts[0].columns else draft.names[0]
    elif len(draft.names) == 1:
        name = draft.names[0]
    else:
        joiner = " {} ".format
        words = {"+": "PLUS", "-": "MINUS", "*": "TIMES", "/": "PER"}

        def said(node: dict) -> str:
            if "part" in node:
                return draft.names[node["part"]]
            return said(node["left"]) + joiner(_say("RULE-FORMULA-NAME-" + words[node["op"]])) + said(node["right"])

        name = said(tree)
    groups = [{"of": "", "alias": "t", "column": draft.group}] if draft.group else []
    measure = _measure(unit, name, "understood", "")
    measure.form = CalcForm("proposal", [], "", [], groups, [0] if groups else [], draft.parts, combine)
    measure.form.notes.extend(notes)
    measure.group_names = (draft.group,) if draft.group else ()
    measure.outputs = (name,)
    return FormulaRule("understood", "", measure, (sheet.title, cell.coordinate), tuple(grouped),
                       tuple((s, r, (h,)) for (s, r), h in draft.ranges.items()), tuple(draft.lists.items()))


def _block(reader: _Reader, unit: Any, sheet: Any, cells: list[Any], down: bool) -> list[FormulaRule]:
    """A repeated formula: one calculation with groups, one calculation for equal cells, else cell by cell."""
    first = cells[0]
    formula = str(first.value)
    moving = _moving(formula, down)
    if not moving:
        rule = _one(reader, unit, sheet, first, None, _label(sheet, first) if len(cells) == 1 else "")
        return [FormulaRule(rule.state, rule.reason, rule.measure, rule.output_place, (), rule.ranges, rule.lists,
                            tuple(cell.coordinate for cell in cells[1:]))]
    group_at = _group_condition(formula, cells, down) if len(cells) > 1 else None
    if group_at is not None:
        return [_one(reader, unit, sheet, first, (group_at, cells, down), "")]
    found: list[FormulaRule] = []
    for cell in cells:
        try:
            rule = _one(reader, unit, sheet, cell, None, _label(sheet, cell))
        except _No as refusal:  # the cells after it are of the same kind: said once
            found.append(_rejected(unit, str(refusal)))
            break
        if all(rule.measure.name != other.measure.name for other in found):
            found.append(rule)
    return found


def formula_rules(content: bytes, unit: Any) -> list[FormulaRule]:
    """Every calculation of one formula unit (a cell, or a block of one relative formula)."""
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries

    try:
        book = load_workbook(BytesIO(content), data_only=False, keep_links=False)
    except Exception:  # noqa: BLE001 - a workbook that cannot be opened has no figure
        return [_rejected(unit, _say("RULE-FORMULA-PLACE-UNREADABLE", place=unit.locator))]
    try:
        reader = _Reader(book)
        sheet_name = str(unit.locator)[len(str(unit.module)) + 1:].rpartition("!")[0] \
            if str(unit.locator).startswith(str(unit.module) + ":") else str(unit.locator).split("!", 1)[0]
        try:
            left, top, right, bottom = range_boundaries(str(unit.name))
        except ValueError:
            raise _no("RULE-FORMULA-PLACE-UNREADABLE", place=unit.locator) from None
        sheet = reader.sheet(sheet_name)
        if left != right and top != bottom:
            raise _no("RULE-FORMULA-BLOCK-COLUMNS", range=unit.name)
        reader.check_shown(sheet)
        cells = [sheet.cell(row, column) for row in range(top, bottom + 1) for column in range(left, right + 1)]
        overwritten = _overwritten(sheet, cells[0].coordinate)
        if overwritten:
            raise _no("RULE-FORMULA-TYPED-GAP", cell=overwritten)
        if cells[0].data_type != "f" or not isinstance(cells[0].value, str):
            raise _no("RULE-FORMULA-UNSUPPORTED", formula=str(unit.evidence))
        if len(cells) == 1:
            return [_one(reader, unit, sheet, cells[0], None, _label(sheet, cells[0]))]
        return _block(reader, unit, sheet, cells, left == right)
    except _No as refusal:
        return [_rejected(unit, str(refusal))]
    except RecursionError:
        return [_rejected(unit, _say("RULE-FORMULA-TOO-DEEP"))]
    except Exception:  # noqa: BLE001 - one formula never stops the page
        return [_rejected(unit, _say("RULE-FORMULA-UNSUPPORTED", formula=str(unit.evidence)))]
    finally:
        book.close()


def formula_rule(content: bytes, unit: Any) -> FormulaRule:
    """The first calculation of one formula unit."""
    return formula_rules(content, unit)[0]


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
