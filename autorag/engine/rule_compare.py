"""Evidence-bound comparison of saved workbook outputs and calculated rule values.

Workbook labels are evidence only. Pairing is possible only through explicit output
bindings carrying measure, group, period and filter identity for both sides.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from typing import Mapping

_SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class CompareSettings:
    name: str = "reference_compare_max_differences"
    default: int = 1000
    recommended: int = 1000
    minimum: int = 1
    maximum: int = 100000
    topic: str = "Rule comparison"


@dataclass(frozen=True)
class OutputBinding:
    measure: str
    group: str
    period: str | None
    filters: tuple[tuple[str, str], ...] = ()
    is_percent: bool = False


@dataclass(frozen=True)
class CalculatedValue:
    binding: OutputBinding
    value: object
    value_type: str


@dataclass(frozen=True)
class SavedValue:
    binding: OutputBinding
    value: object
    value_type: str
    shown_decimals: int | None
    number_format: str
    time_format: str | None
    labels: tuple[tuple[str, str], ...]
    place: str
    is_total: bool


@dataclass(frozen=True)
class Difference:
    place: str
    saved: object
    calculated: object
    difference: object


@dataclass(frozen=True)
class RuleComparison:
    measure: str
    status: str
    differences: tuple[Difference, ...] = ()
    reasons: tuple[str, ...] = ()
    possible_reasons: tuple[str, ...] = ()
    question_required: bool = False


@dataclass(frozen=True)
class WorkbookEvidence:
    values: tuple[SavedValue, ...]
    unclear_labels: tuple[tuple[str, str], ...]
    totals: tuple[str, ...]


class ComparisonInputError(ValueError):
    """An output binding or comparison setting is malformed."""


def _identity(binding: OutputBinding) -> tuple[str, str, str | None, tuple[tuple[str, str], ...]]:
    return binding.measure, binding.group, binding.period, tuple(sorted(binding.filters))


def _cell_type(value: object) -> str:
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float, Decimal)):
        return "number"
    if isinstance(value, str) and value.strip().casefold() == "no data":
        return "no_data"
    if isinstance(value, str) and value.strip() == "":
        return "empty"
    if isinstance(value, str):
        return "text"
    return type(value).__name__


def _format_info(number_format: str) -> tuple[int | None, bool, str | None]:
    from openpyxl.styles.numbers import is_date_format
    fmt = number_format or "General"
    cleaned = "".join(char for char in fmt.split(";")[0] if char not in '"\\')
    percent = "%" in cleaned
    time_format = "seconds" if is_date_format(cleaned) and any(token in cleaned.casefold() for token in ("h", "s")) else None
    if time_format:
        time_format = "hh:mm:ss" if "h" in cleaned.casefold() else "seconds"
    decimals = None
    if time_format is None and fmt != "General" and any(char in cleaned for char in "0#"):
        after = cleaned.split(".", 1)[1].split("%", 1)[0] if "." in cleaned else ""
        decimals = sum(char in "0#?" for char in after)
    return decimals, percent, time_format


def _labels(sheet, row: int, column: int, title: str) -> tuple[tuple[str, str], ...]:
    from openpyxl.utils import get_column_letter
    found: list[tuple[str, str]] = []
    for scan_row in range(row - 1, 0, -1):  # the nearest text above: numbers above are other results
        value = sheet.cell(scan_row, column).value
        if isinstance(value, str) and value.strip():
            found.append(("column_heading", str(value).strip()))
            break
    for scan_column in range(column - 1, 0, -1):
        value = sheet.cell(row, scan_column).value
        if isinstance(value, str) and value.strip():
            found.append(("row_heading", str(value).strip()))
            break
    if title:
        found.append(("title", title))
    found.append(("sheet", sheet.title))
    found.append(("cell", f"{get_column_letter(column)}{row}"))
    return tuple(found)


def read_saved_values(workbook: bytes, bindings: Mapping[tuple[str, str], OutputBinding]) -> WorkbookEvidence:
    """Read stored cell values and label evidence; never calculate workbook formulas."""
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(workbook), data_only=True, read_only=False, keep_links=False)
    formulas = load_workbook(BytesIO(workbook), data_only=False, read_only=False, keep_links=False)
    saved: list[SavedValue] = []
    unclear: list[tuple[str, str]] = []
    totals: list[str] = []
    for (sheet_name, coordinate), binding in bindings.items():
        if sheet_name not in book.sheetnames:
            unclear.append((f"{sheet_name}!{coordinate}", "worksheet_not_found"))
            continue
        sheet = book[sheet_name]
        formula_cell = formulas[sheet_name][coordinate]
        cell = sheet[coordinate]
        title = str(book.properties.title or "").strip()
        labels = _labels(sheet, cell.row, cell.column, title)
        row_label = next((value for kind, value in labels if kind == "row_heading"), "")
        column_label = next((value for kind, value in labels if kind == "column_heading"), "")
        if not row_label and not column_label:
            unclear.append((f"{sheet_name}!{coordinate}", "unclear_label"))
            continue
        decimals, formatted_percent, time_format = _format_info(cell.number_format)
        kind = _cell_type(cell.value)
        if formula_cell.data_type == "f" and cell.value is None:
            kind = "missing_saved_formula_result"
        place = coordinate
        is_total = any(word in f"{row_label} {column_label}".casefold() for word in ("total", "subtotal", "grand total"))
        if is_total:
            totals.append(place)
        saved.append(SavedValue(OutputBinding(binding.measure, binding.group, binding.period, binding.filters,
                                               binding.is_percent or formatted_percent), cell.value, kind,
                                decimals, cell.number_format, time_format, labels, place, is_total))
    book.close()
    formulas.close()
    return WorkbookEvidence(tuple(saved), tuple(unclear), tuple(totals))


def _decimal(value: object) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise InvalidOperation
    return Decimal(str(value))


def _seconds(value: object) -> Decimal:
    from datetime import datetime, time, timedelta
    if isinstance(value, timedelta):
        return Decimal(str(value.total_seconds()))
    if isinstance(value, datetime):
        return Decimal(str(value.hour * 3600 + value.minute * 60 + value.second))
    if isinstance(value, time):
        return Decimal(str(value.hour * 3600 + value.minute * 60 + value.second))
    return _decimal(value) * Decimal(_SECONDS_PER_DAY)


def _equal(saved: SavedValue, calculated: CalculatedValue) -> tuple[bool, object]:
    left_kind = saved.value_type
    right_kind = _cell_type(calculated.value)
    if left_kind == "missing_saved_formula_result":
        return False, "number_unreadable"
    if saved.time_format:
        # the sheet holds a part of a day; a calculated time is in seconds and is shown in whole seconds
        try:
            left_time = _seconds(saved.value).quantize(Decimal(1), rounding=ROUND_HALF_UP)
            right_time = _decimal(calculated.value).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            return False, "number_unreadable"
        return left_time == right_time, right_time - left_time
    if left_kind != right_kind and not (left_kind == "number" and calculated.value_type in ("count", "percent")):
        return False, "type_mismatch"
    if left_kind in {"empty", "no_data", "text", "boolean"}:
        return saved.value == calculated.value, None
    try:
        left, right = _decimal(saved.value), _decimal(calculated.value)
    except (InvalidOperation, ValueError, TypeError):
        return False, "number_unreadable"
    decimals = saved.shown_decimals
    if "%" in saved.number_format:  # the sheet holds the share; a calculated percent is made a share
        if calculated.value_type == "percent":
            right = right / 100
        decimals = None if decimals is None else decimals + 2
    elif saved.binding.is_percent != calculated.binding.is_percent:
        return False, "percent_basis_mismatch"
    if calculated.value_type == "count":
        return left == right, right - left
    if decimals is not None:
        quantum = Decimal(1).scaleb(-decimals)
        left = left.quantize(quantum, rounding=ROUND_HALF_UP)
        right = right.quantize(quantum, rounding=ROUND_HALF_UP)
    else:  # no rounding is shown: as many digits as a sheet keeps, no tolerance beyond that
        left, right = Decimal(f"{left:.12g}"), Decimal(f"{right:.12g}")
    return left == right, right - left


def compare_rule(saved_values: tuple[SavedValue, ...], calculated_values: tuple[CalculatedValue, ...],
                 settings: CompareSettings = CompareSettings(),
                 trials: Mapping[str, tuple[CalculatedValue, ...]] | None = None) -> RuleComparison:
    """Compare one measure's paired outputs; unmatched identities never pair by value.

    `trials`: {reason: the figures calculated as if that had happened}. A reason is named as POSSIBLE only when its
    figures are the saved ones; nothing is named that was not tried."""
    if not settings.minimum <= settings.default <= settings.maximum:
        raise ComparisonInputError("comparison_settings_invalid")
    measures = {value.binding.measure for value in saved_values} | {value.binding.measure for value in calculated_values}
    measure = "rule"
    if len(measures) != 1:
        return RuleComparison(measure, "can_not_be_compared", reasons=("multiple_measures",))
    if any(value.binding.period is None for value in saved_values):
        return RuleComparison(measure, "can_not_be_compared", reasons=("saved_period_unknown",), question_required=True)
    saved_scopes = {(value.binding.measure, value.binding.group, tuple(sorted(value.binding.filters)), value.binding.period)
                    for value in saved_values}
    calculated_scopes = {(value.binding.measure, value.binding.group, tuple(sorted(value.binding.filters)), value.binding.period)
                         for value in calculated_values}
    saved_without_period = {(measure, group, filters) for measure, group, filters, _ in saved_scopes}
    calculated_without_period = {(measure, group, filters) for measure, group, filters, _ in calculated_scopes}
    if saved_without_period == calculated_without_period and saved_scopes != calculated_scopes:
        return RuleComparison(measure, "can_not_be_compared", reasons=("period_mismatch",))
    saved_by_id = {_identity(value.binding): value for value in saved_values}
    calculated_by_id = {_identity(value.binding): value for value in calculated_values}
    if len(saved_by_id) != len(saved_values) or len(calculated_by_id) != len(calculated_values):
        return RuleComparison(measure, "can_not_be_compared", reasons=("duplicate_output_identity",))
    if not saved_by_id or not calculated_by_id:
        return RuleComparison(measure, "can_not_be_compared", reasons=("no_paired_outputs",))
    if set(saved_by_id) != set(calculated_by_id):
        return RuleComparison(measure, "can_not_be_compared", reasons=("output_identity_mismatch",))
    differences: list[Difference] = []
    reasons: list[str] = []
    for identity, old in saved_by_id.items():
        new = calculated_by_id[identity]
        if old.binding.period != new.binding.period:
            return RuleComparison(measure, "can_not_be_compared", reasons=("period_mismatch",))
        equal, delta = _equal(old, new)
        if delta == "type_mismatch":
            reasons.append("value_type_mismatch")
        elif delta == "percent_basis_mismatch":
            reasons.append("percent_basis_mismatch")
        elif delta == "number_unreadable":
            reasons.append("saved_value_unreadable")
        elif not equal:
            differences.append(Difference(old.place, old.value, new.value, delta))
    if reasons:
        return RuleComparison(measure, "can_not_be_compared", reasons=tuple(dict.fromkeys(reasons)))
    if len(differences) > settings.default:
        return RuleComparison(measure, "can_not_be_compared", reasons=("difference_limit_reached",))
    possible = tuple(reason for reason, tried in (trials or {}).items()
                     if differences and compare_rule(saved_values, tried, settings).status == "same_in_all")
    return RuleComparison(measure, "differs" if differences else "same_in_all", tuple(differences),
                          possible_reasons=possible)
