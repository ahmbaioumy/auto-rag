"""From the rules of a report to figures: holes answered, forms read, figures calculated and compared with saved ones.

Glue only: rule_contract reads, rule_bind binds, rule_query reads the calculation, rule_compare compares. The figures
themselves are made by the caller's `calculate(part text) -> {group labels: value}` (the app: sql_notation.translate and
the answer engine). Nothing of a macro is ever run. Nothing here is connected to the app yet.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
import re
from typing import Any, Callable, Mapping

from autorag.engine.rule_bind import RuleBinding, UnitBinding
from autorag.engine.rule_compare import CalculatedValue, OutputBinding, RuleComparison, compare_rule, read_saved_values
from autorag.engine.rule_contract import RuleBundle
from autorag.engine.rule_query import analyze

UNDERSTOOD = "understood"
_MARK = re.compile(r"(')?\{\{\s*cell\s*:\s*([^{}]*?)\s*\}\}(')?")


@dataclass
class Measure:
    name: str
    unit_id: str
    place: str
    state: str  # understood, or why it is not calculated
    reason: str = ""
    names: tuple[str, ...] = ()  # the missing or unclear names, or the holes without an answer
    form: Any = None
    outputs: tuple[str, ...] = ()  # the column names of the query's result
    group_names: tuple[str, ...] = ()
    period: str = "all"  # the answered values that limit the days


@dataclass
class Saved:
    """The saved figures of one measure in one sheet, and what each of them stands for."""

    sheet: str
    bindings: dict[tuple[str, str], OutputBinding] = field(default_factory=dict)


def catalog_of(packages) -> dict[str, dict[str, Any]]:
    """Column types and keys of the layer's tables, as the reader of queries wants them."""
    found: dict[str, dict[str, Any]] = {}
    for package in packages:
        payload = package.payload
        columns = {column.resource.id: column for column in payload.columns}
        entry = {"columns": {c.resource.name: c.type.native_name for c in columns.values()},
                 "keys": [[columns[i].resource.name for i in key.columns if i in columns] for key in payload.keys]}
        if payload.schema_name:
            found[f"{payload.schema_name}.{payload.table.name}"] = entry
        found.setdefault(payload.table.name, entry)
    return found


def hole_questions(binding: RuleBinding) -> list[dict[str, Any]]:
    """One question per cell a rule takes a value from: what it is used as and what it says today."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for unit in binding.units:
        source = unit.locator.split("/")[0].split(":")[0]
        for hole in unit.holes:
            item = found.setdefault((source, hole.name.casefold()), {
                "source": source, "name": hole.name.casefold(), "kind": hole.kind, "value": hole.value,
                "value_state": hole.value_state, "places": []})
            item["places"].append(hole.locator)
    return list(found.values())


def _written(value: str, quoted: bool) -> str:
    value = re.sub(r"T00:00:00$", "", value)
    if quoted:
        return value.replace("'", "''")
    return value if re.fullmatch(r"-?\d+(\.\d+)?", value) else "'" + value.replace("'", "''") + "'"


def fill(text: str, source: str, answers: Mapping[tuple[str, str], str]) -> tuple[str, list[str], list[str]]:
    """(text with the admin's answers, the values put in, holes without an answer)."""
    used: list[str] = []
    open_holes: list[str] = []

    def put(match: re.Match) -> str:
        before, name, after = match.group(1) or "", match.group(2), match.group(3) or ""
        value = answers.get((source, name.casefold()))
        if value is None:
            open_holes.append(name)
            return match.group(0)
        used.append(re.sub(r"T00:00:00$", "", value))
        if before and after:
            return "'" + _written(value, True) + "'"
        return before + _written(value, False) + after

    return _MARK.sub(put, text), used, open_holes


def measures(bundle: RuleBundle, binding: RuleBinding, answers: Mapping[tuple[str, str], str],
             catalog: Mapping[str, Any], *, dialect: str = "tsql") -> tuple[list[Measure], list[UnitBinding]]:
    """(every figure of every query with its state, the parts that are not a query: unreadable ones and formulas)."""
    units = {unit.id: unit for unit in bundle.units}
    contradicting = {conflict.measure_name for conflict in binding.conflicts}
    found: list[Measure] = []
    others: list[UnitBinding] = []
    for bound in binding.units:
        unit = units[bound.unit_id]
        if unit.kind != "query":
            others.append(bound)
            continue
        if bound.private:  # neither its text nor its names go on
            found.append(Measure("", unit.id, unit.locator, "closed", bound.reason))
            continue
        source = unit.locator.split("/")[0].split(":")[0]
        text, used, open_holes = fill(unit.evidence, source, answers)
        report = analyze(text, dialect=dialect, catalog=catalog)
        if bound.missing:
            state, reason, names = "not_in_your_data", bound.reason, bound.missing
        elif bound.unclear:
            state, reason, names = "needs_answer", bound.reason, bound.unclear
        elif open_holes:
            state, reason, names = "needs_answer", "parameter_answer_required", tuple(open_holes)
        elif bound.state == "cannot_be_used" or bound.reason == "dependency_changed_check_again":
            state, reason, names = bound.state, bound.reason, ()
        else:
            state, reason, names = "", "", ()
        if not report.measures:
            found.append(Measure(unit.name, unit.id, unit.locator, state or "cannot_be_used",
                                 reason or (report.reason_keys[0] if report.reason_keys else "no_measure_detected"), names))
            continue
        outputs = _outputs(text)
        for item in report.measures:
            measure = Measure(item.name, unit.id, unit.locator, state, reason, names, item.form, outputs,
                              period="..".join(used) or "all")
            if not state:
                if item.name.casefold() in contradicting:
                    measure.state, measure.reason = "contradiction", "conflicting_calculations_require_admin"
                elif item.form is None:
                    measure.state, measure.reason = "not_understood", item.reason
                else:
                    measure.state = UNDERSTOOD
            if item.form is not None:
                measure.group_names = tuple(outputs[at] for at in item.form.group_columns
                                            if at is not None and at < len(outputs))
                if measure.state == UNDERSTOOD and len(measure.group_names) != len(item.form.groups):
                    measure.state, measure.reason = "not_understood", "group_not_selected"
            found.append(measure)
    return found, others


def _outputs(query: str) -> tuple[str, ...]:
    import sqlglot

    try:
        tree = sqlglot.parse_one(query, read="tsql")
    except Exception:  # noqa: BLE001 - a query that cannot be read has no figure either
        return ()
    return tuple(item.alias_or_name for item in getattr(tree, "expressions", ()))


# ----- calculating -----------------------------------------------------------------------------------------------------

def part_text(text: str) -> str:
    """The text of one part without the report's own names for its columns; a change of type keeps the average exact."""
    text = re.sub(r" AS \[(?:g\d+|value)\]", "", text)
    return re.sub(r"CAST\(((?:\[[^\]]*\]\.)*\[[^\]]*\]) AS FLOAT\)", r"\1", text)


def calculate(form, part_values: Callable[[str], Mapping[tuple[str, ...], Any]]) -> dict[tuple[str, ...], Any]:
    """{group labels: figure} of one form. `part_values` returns what the app calculates for one part."""
    parts = [(part, dict(part_values(part_text(part.text)))) for part in form.parts]
    keys = list(dict.fromkeys(key for _, values in parts for key in values))
    if not form.groups and not keys:
        keys = [()]
    found = {}
    for key in keys:
        values = []
        for part, answers in parts:
            value = answers.get(key)
            counted = part.operation in ("rows", "count_values", "different")
            if value is None and (counted and part.when_none != "null_if_none"
                                  or part.when_none.startswith("zero") or part.null_to_zero):
                value = 0
            if value is not None:
                value = Decimal(str(value))
                if part.operation == "average" and part.whole:  # SQL Server cuts the average of whole numbers
                    value = Decimal(int(value))
                if part.times:
                    value *= Decimal(part.times)
            values.append(value)
        found[key] = _combined(form.combine, values)
    return found


def _combined(rule, values: list):
    if rule.expression is not None:
        def arithmetic(tree):
            if "part" in tree:
                return values[tree["part"]]
            if "const" in tree:  # a number written in the formula
                return Decimal(tree["const"])
            left, right = arithmetic(tree["left"]), arithmetic(tree["right"])
            if left is None or right is None:
                return None
            if tree["op"] == "+":
                return left + right
            if tree["op"] == "-":
                return left - right
            if tree["op"] == "*":
                return left * right
            return None if right == 0 else left / right

        value = arithmetic(rule.expression)
        if value is None and rule.when_null:
            value = Decimal(0)
        if value is not None and rule.round is not None:
            value = value.quantize(Decimal(1).scaleb(-rule.round), rounding=ROUND_HALF_UP)
        return value
    value = values[0]
    if value is not None and rule.before:
        value *= Decimal(rule.before)
    if rule.divide:
        below = values[1] if rule.divide == "part" else Decimal(rule.divide)
        if value is None or below is None or below == 0:  # a zero divisor gives no figure, never a number
            value = None
        else:
            value /= below
            if rule.whole:
                value = Decimal(int(value))
    if value is not None and rule.after:
        value *= Decimal(rule.after)
    if value is None and rule.when_null:
        value = Decimal(0)
    if value is not None and rule.round is not None:
        value = value.quantize(Decimal(1).scaleb(-rule.round), rounding=ROUND_HALF_UP)
    return value


# ----- the saved figures -----------------------------------------------------------------------------------------------

def group_label(values) -> str:
    return "|".join(str(value).strip().casefold() for value in values)


def saved_places(workbook: bytes, wanted: list[Measure]) -> dict[int, Saved | str]:
    """For each measure (by its number in `wanted`): where its figures are saved, or why that is not known.

    Evidence: one sheet whose first row holds exactly the column names of the query's result. Never equal numbers."""
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(workbook), data_only=True, keep_links=False)
    heads = {sheet.title: tuple(str(cell.value).strip().casefold() for cell in sheet[1] if cell.value is not None)
             for sheet in book.worksheets}
    found: dict[int, Saved | str] = {}
    for number, measure in enumerate(wanted):
        names = tuple(name.casefold() for name in measure.outputs)
        sheets = [title for title, head in heads.items() if sorted(head) == sorted(names)]
        if len(sheets) != 1:
            found[number] = "saved_sheet_not_found" if not sheets else "saved_sheet_not_unique"
            continue
        sheet = book[sheets[0]]
        columns = {str(cell.value).strip().casefold(): cell.column for cell in sheet[1] if cell.value is not None}
        place = Saved(sheet.title)
        for row in range(2, sheet.max_row + 1):
            labels = [sheet.cell(row, columns[name.casefold()]).value for name in measure.group_names]
            if measure.group_names and all(label is None for label in labels):
                continue
            cell = sheet.cell(row, columns[measure.name.casefold()])
            if not measure.group_names and row > 2:
                break
            place.bindings[(sheet.title, cell.coordinate)] = OutputBinding(
                measure.name, group_label(labels), measure.period)
        found[number] = place
    book.close()
    return found


def compare(workbook: bytes, measure: Measure, place: Saved,
            calculated: Mapping[tuple[str, ...], Any]) -> tuple[RuleComparison, int]:
    """(the comparison of one measure, how many saved figures it was compared with)."""
    saved = read_saved_values(workbook, place.bindings)
    if saved.unclear_labels or len(saved.values) != len(place.bindings):
        return RuleComparison(measure.name, "can_not_be_compared", reasons=("unclear_label",)), 0
    kind = "count" if measure.form.combine.divide == "" and "'/'" not in str(measure.form.combine.expression) and all(
        part.operation in ("rows", "count_values", "different") for part in measure.form.parts) else "decimal"
    formula_output_cells = getattr(measure, "formula_output_cells", {})
    figures = []
    for key, value in calculated.items():
        label = group_label(key)
        places = formula_output_cells.get(label, ())
        if places:
            figures.extend(CalculatedValue(OutputBinding(measure.name, label, measure.period,
                                                         (("output_place", cell),),
                                                         is_percent=_is_percent(saved.values)), value, kind)
                           for cell in places)
        else:
            figures.append(CalculatedValue(OutputBinding(measure.name, label, measure.period,
                                                         is_percent=_is_percent(saved.values)), value, kind))
    return compare_rule(saved.values, tuple(figures)), len(saved.values)


def _is_percent(values) -> bool:
    return any(value.binding.is_percent for value in values)
