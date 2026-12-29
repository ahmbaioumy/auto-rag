"""Difficult files (made here) and whole-domain checks of the package format.

Rule for every file: complete, or named as not complete with the true reason; never silently less.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import random
import shutil
import time
from pathlib import Path

import pytest

from autorag.engine.file_package_adapter import ingest_file
from autorag.engine.source_package import (
    SET_LIKE_TUPLE_FIELDS, CoverageUnit, Decision, Dependency, Evidence, Key, Link, Model, PackageError, Profile,
    Span, assembly_inventory_hash, package_hash, read_package, recombine_packages, split_package,
)
from autorag.tests.test_file_package_adapter import RegistryFixture, _context
from autorag.tests.test_source_package_contract import HASH, _locator, _package, _text_package


def _ingest(path, *tables, registry=None, **limits):
    context = dataclasses.replace(_context(), **limits)
    return ingest_file(path, registry=registry or RegistryFixture(), context=context, confirmed_tables=tables)


def _tables(result):
    return [package for package in result.packages if package.payload_kind == "TABLE"]


def _names(package):
    return [column.resource.name for column in package.payload.columns]


def _round_trip(result):
    for package in result.packages:
        assert read_package(package.model_dump_json().encode("utf-8")) == package


def _csv(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / f"{name}.csv"
    path.write_bytes(text.encode(encoding))
    return path


# ---- workbooks

def test_workbook_with_four_difficult_sheets(tmp_path: Path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    side = book.active
    side.title = "Side"
    for row in (("Queue", "Calls", None, "Agent", "Hours"), ("North", 4, None, "A1", 7), ("South", 5, None, "A2", 8)):
        side.append(row)
    merged = book.create_sheet("Merged")
    for row in (("Queue", "Calls", None), (None, "In", "Out"), ("North", 4, 1), ("South", 5, 2), ("Total", 9, 3)):
        merged.append(row)
    merged.merge_cells("A1:A2")
    merged.merge_cells("B1:C1")
    formula = book.create_sheet("Formula")
    for row in (("Queue", "Calls"), ("North", "=1+2"), ("South", 5)):
        formula.append(row)
    hidden = book.create_sheet("Archive")
    hidden.sheet_state = "hidden"
    hidden.append(("Queue", "Calls"))
    path = tmp_path / "four.xlsx"
    book.save(path)

    result = _ingest(path, "Side", "Merged", "Formula")
    units = {(unit.locator.sheet, unit.state, unit.reason) for unit in result.coverage.units}
    assert ("Archive", "excluded", "hidden_sheet_not_included_until_chosen") in units
    assert ("Side", "unreadable", "separated_regions_read_as_one_table") in units
    assert ("Merged", "unsupported", "merged_header_cells_not_readable") in units
    assert ("Formula", "unreadable", "uncached_formula_has_no_value") in units
    assert not result.coverage.schema_complete and not result.coverage.copy_complete
    for reason in ("separated_regions_read_as_one_table", "merged_header_cells_not_readable", "uncached_formula_has_no_value"):
        assert reason in result.coverage.reasons
    _round_trip(result)


def test_totals_line_and_two_line_header_without_merge_are_named(tmp_path: Path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    totals = book.active
    totals.title = "Totals"
    for row in (("Queue", "Calls"), ("North", 4), ("South", 5), ("Total", "=SUM(B2:B3)")):
        totals.append(row)
    grouped = book.create_sheet("Grouped")
    for row in ((None, "Inbound", None, "Outbound"), ("Queue", "Calls", "Hours", "Calls"), ("North", 4, 1, 2)):
        grouped.append(row)
    unnamed = book.create_sheet("Unnamed")
    for row in ((None, "Inbound", "Outbound"), ("Queue", "Calls", "Calls"), ("North", 4, 1)):
        unnamed.append(row)
    path = tmp_path / "lines.xlsx"
    book.save(path)

    result = _ingest(path, "Totals", "Grouped", "Unnamed")
    assert any("total_rows" in reason for reason in result.coverage.reasons)
    assert "header_has_more_than_one_line" in result.coverage.reasons
    assert "repeated_column_names" in result.coverage.reasons
    assert "column_without_a_name" in result.coverage.reasons


def test_wide_sheet_keeps_every_column_or_says_why(tmp_path: Path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Wide"
    sheet.append([f"Measure {index}" for index in range(2105)])
    sheet.append(list(range(2105)))
    path = tmp_path / "wide.xlsx"
    book.save(path)

    refused = _ingest(path, "Wide", max_columns=100)
    assert not refused.packages and refused.coverage.reasons == ("size_limit_exceeded",)

    started = time.perf_counter()
    result = _ingest(path, "Wide", max_columns=3000, max_bytes=10_000_000)
    package = _tables(result)[0]
    parts = split_package(package, {"max_columns": 40})
    assert package_hash(recombine_packages(parts)) == package.package_hash
    print(f"SECONDS 2105 columns: {time.perf_counter() - started:.2f}")
    assert _names(package) == [f"Measure {index}" for index in range(2105)]
    assert len(parts) == 53


def test_two_megabytes_of_text_are_all_retained(tmp_path: Path):
    path = tmp_path / "long.md"
    lines = [f"word{index} alpha beta gamma delta epsilon zeta eta theta iota." for index in range(36000)]
    path.write_text("# Long\n" + "\n".join(lines), encoding="utf-8")
    assert path.stat().st_size > 2_000_000
    started = time.perf_counter()
    result = _ingest(path)
    print(f"SECONDS 2 MB text: {time.perf_counter() - started:.2f}")
    kept = " ".join(artifact.text for artifact in result.artifacts).split()
    assert kept == path.read_text(encoding="utf-8").split()
    _round_trip(result)


# ---- CSV

def test_csv_quoted_line_breaks_are_one_record(tmp_path: Path):
    result = _ingest(_csv(tmp_path, "notes", 'Queue,Note,Calls\nNorth,"a\nb\nc",4\nSouth,"d\ne",5\n\n'), "notes")
    assert _names(_tables(result)[0]) == ["Queue", "Note", "Calls"]
    assert result.coverage.schema_complete
    assert not any(unit.state == "unreadable" for unit in result.coverage.units)


def test_csv_semicolons_and_comma_decimals(tmp_path: Path):
    result = _ingest(_csv(tmp_path, "money", "Queue;Cost;Calls\nNorth;1,50;4\nSouth;2,25;5\n"), "money")
    package = _tables(result)[0]
    assert _names(package) == ["Queue", "Cost", "Calls"]
    assert [column.type.kind for column in package.payload.columns] == ["text", "decimal", "decimal"]
    assert "number_or_date_format_needs_confirmation" in result.coverage.reasons


@pytest.mark.parametrize("text", [
    "Queue,Note,Calls\nNorth,a,4\nSouth,b\n",
    "Queue,Calls\n" + "North,4\n" * 30 + "South\n",
])
def test_csv_short_record_is_named(tmp_path: Path, text: str):
    result = _ingest(_csv(tmp_path, "short", text), "short")
    assert "short_csv_record_error" in result.coverage.reasons
    assert any(unit.state == "unreadable" and unit.locator.row for unit in result.coverage.units)
    assert not result.coverage.schema_complete


def test_csv_utf16_with_mark_is_read_and_other_encodings_are_refused(tmp_path: Path):
    text = "الفرع,Calls\nالشمال,4\nالجنوب,5\n"
    read = _ingest(_csv(tmp_path, "wide_chars", text, "utf-16"), "wide_chars")
    assert _names(_tables(read)[0]) == ["الفرع", "Calls"]
    for name, encoding, body in (("arabic", "cp1256", text), ("no_mark", "utf-16-le", "Queue,Calls\nNorth,4\n")):
        refused = _ingest(_csv(tmp_path, name, body, encoding), name)
        assert not refused.packages and refused.coverage.reasons == ("encoding_uncertain",), name
        assert not refused.coverage.inventory_complete


def test_csv_over_the_row_limit_is_refused_not_cut(tmp_path: Path):
    result = _ingest(_csv(tmp_path, "many", "Queue,Calls\n" + "North,4\n" * 20), "many", max_rows=10)
    assert not result.packages and result.coverage.reasons == ("size_limit_exceeded",)


# ---- documents

def test_markdown_with_a_table_keeps_every_word_and_says_the_table_is_not_typed(tmp_path: Path):
    source = "# Report\nBefore.\n\n| Queue | Calls |\n|---|---|\n| North | 4 |\n| South | 5 |\n\nAfter."
    path = tmp_path / "report.md"
    path.write_text(source, encoding="utf-8")
    result = _ingest(path)
    kept = " ".join(artifact.text for artifact in result.artifacts)
    assert all(word in kept for word in ("Before.", "Queue", "North", "South", "After."))
    assert "structured_table_cells_not_returned_as_typed_table_by_document_reader" in result.coverage.reasons
    assert not result.coverage.schema_complete
    _round_trip(result)


@pytest.mark.parametrize("second, state, reason", [
    ("0 0 100 100 re f", "unreadable", "pdf_page_has_no_readable_text"),
    ("", "complete", "pdf_page_is_blank"),
])
def test_pdf_of_three_pages_lists_all_three(tmp_path: Path, second: str, state: str, reason: str):
    from autorag.tests.fixtures.g6.builders import make_pdf_streams

    text = "BT /F1 12 Tf 72 720 Td ({}) Tj ET"
    path = make_pdf_streams(tmp_path / "three.pdf", streams=[text.format("First page"), second, text.format("Third page")])
    result = _ingest(path)
    pages = {unit.locator.page: (unit.state, unit.reason) for unit in result.coverage.units}
    assert pages == {1: ("complete", None), 2: (state, reason), 3: ("complete", None)}
    assert len(result.coverage.units) == 3
    assert (reason in result.coverage.reasons) == (state == "unreadable")
    kept = " ".join(artifact.text for artifact in result.artifacts)
    assert "First page" in kept and "Third page" in kept
    assert [span.locator.page for package in result.packages for span in package.payload.spans] == [1, 3]


# ---- the same file again

def test_renamed_file_gives_the_same_content(tmp_path: Path):
    first = _csv(tmp_path, "january", "Queue,Calls,Phone\nNorth,4,555-0198\nSouth,5,555-0199\n")
    second = tmp_path / "copy of january.csv"
    shutil.copy(first, second)
    registry = RegistryFixture()
    left = _tables(_ingest(first, "january", registry=registry))[0]
    right = _tables(_ingest(second, "copy of january", registry=registry))[0]
    assert left.content_fingerprint == right.content_fingerprint
    assert _names(left) == _names(right)
    assert left.resource_id != right.resource_id  # continuity is for the registry to establish

    changed = _csv(tmp_path, "february", "Queue,Calls,Phone\nNorth,4,555-0198\nSouth,6,555-0199\n")
    assert _tables(_ingest(changed, "february"))[0].content_fingerprint != left.content_fingerprint
    private = _csv(tmp_path, "march", "Queue,Calls,Phone\nNorth,4,555-0000\nSouth,5,555-0001\n")
    other = _tables(_ingest(private, "march"))[0]
    assert other.content_fingerprint == left.content_fingerprint
    assert "555-0198" not in left.model_dump_json()


# ---- whole-domain checks, fixed seed (hypothesis is not in the test environment)

def _rebuilt(package, payload, **changes):
    part = package.part.model_copy(update={
        "column_ids": tuple(column.resource.id for column in payload.columns),
        "inventory_hash": assembly_inventory_hash("TABLE", payload)})
    package = package.model_copy(update={"payload": payload, "part": part, **changes})
    return package.model_copy(update={"package_hash": package_hash(package)})


def _rich_package(columns=3):
    package = _package(columns)
    ids = [column.resource.id for column in package.payload.columns]
    evidence = tuple(Evidence(content_id=f"e{index}", content_hash=HASH, locator=_locator(row=index + 1), quote="q")
                     for index in range(2))
    decision = Decision(id="d", state="approved", actor_id="a", decided_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                        answer_verbatim="yes", proposal_hash=HASH, evidence=evidence,
                        dependencies=(Dependency(kind="source", id="s", revision=HASH), Dependency(kind="schema", id="t", revision=HASH)))
    profiles = tuple(Profile(column_id=column_id, scope_hash=HASH, method="sample", examined_rows=2, population_rows=9,
                             truncated=True, null_count=0, distinct_count=2, minimum=None, maximum=None, examples=(),
                             limitations=("one", "two")) for column_id in ids)
    payload = package.payload.model_copy(update={"profiles": profiles,
        "keys": tuple(Key(id=f"k{index}", columns=(ids[index], ids[0]), kind="candidate", origin="observed", validated=False,
                          evidence=evidence) for index in range(min(2, len(ids)))),
        "links": (Link(id="l", left_columns=(ids[0],), right_columns=(ids[-1],), kind="candidate_join", matched_rows=1,
                       examined_rows=2, decision=decision),)})
    units = tuple(CoverageUnit(resource_id="table", locator=_locator(column=column), selected=True, state="complete",
                               reason=None, exclusion_decision_id=None) for column in (1, 2, 3))
    coverage = package.coverage.model_copy(update={"units": units, "reasons": ("r1", "r2")})
    rights = package.rights.model_copy(update={"allowed_roles": ("x", "y"), "deny_roles": ("v", "w")})
    return _rebuilt(package, payload, coverage=coverage, rights=rights, related_resource_ids=("other", "more"),
                    dependencies=decision.dependencies)


def test_split_and_recombine_gives_the_package_back():
    randomness = random.Random(1)
    for _ in range(40):
        package = _rich_package(randomness.randint(1, 30))
        parts = list(split_package(package, {"max_columns": randomness.randint(1, 12)}))
        randomness.shuffle(parts)
        assert package_hash(recombine_packages(parts)) == package.package_hash
        words = tuple("w" * randomness.randint(1, 9) for _index in range(randomness.randint(1, 20)))
        text = _text_package(words)
        pieces = list(split_package(text, {"max_spans": randomness.randint(1, 6), "max_chars": randomness.randint(9, 40)}))
        randomness.shuffle(pieces)
        assert recombine_packages(pieces) == text


def test_a_part_is_not_split_again():
    part = split_package(_package(5), {"max_columns": 2})[0]
    with pytest.raises(PackageError, match="already_split"):
        split_package(part, {"max_columns": 1})


def _shuffled(value, randomness):
    if not isinstance(value, Model):
        return value
    changes = {}
    for name in type(value).model_fields:
        child = getattr(value, name)
        if isinstance(child, tuple):
            items = [_shuffled(item, randomness) for item in child]
            if f"{type(value).__name__}.{name}" in SET_LIKE_TUPLE_FIELDS:
                randomness.shuffle(items)
            changes[name] = tuple(items)
        elif isinstance(child, Model):
            changes[name] = _shuffled(child, randomness)
    return value.model_copy(update=changes)


def test_order_of_set_like_fields_never_changes_the_hash():
    package = _rich_package(6)
    randomness = random.Random(2)
    for _ in range(50):
        assert package_hash(_shuffled(package, randomness)) == package.package_hash


def _changed(value, path=""):
    """Every variant of the model that differs in exactly one value."""
    for name in type(value).model_fields:
        child = getattr(value, name)
        where = f"{path}.{name}"
        if isinstance(child, Model):
            variants = _changed(child, where)
        elif isinstance(child, tuple):
            variants = [(where + "-", child[1:])] if child else []
            for index, item in enumerate(child):
                inner = _changed(item, f"{where}[{index}]") if isinstance(item, Model) else _leaf(item, f"{where}[{index}]")
                variants += [(label, child[:index] + (new,) + child[index + 1:]) for label, new in inner]
        else:
            variants = _leaf(child, where)
        for label, new in variants:
            yield label, value.model_copy(update={name: new})


def _leaf(value, label):
    if isinstance(value, bool):
        return [(label, not value)]
    if isinstance(value, int):
        return [(label, value + 1)]
    if isinstance(value, str):
        return [(label, value + "0")]
    if isinstance(value, dt.datetime):
        return [(label, value + dt.timedelta(seconds=1))]
    return [(label, "0")] if value is None else []


@pytest.mark.filterwarnings("ignore::UserWarning")  # the changed values are deliberately not all valid
def test_every_single_changed_value_changes_the_hash():
    for package in (_rich_package(2), _text_package(("alpha", "beta"))):
        unchanged = [label for label, variant in _changed(package)
                     if label != ".package_hash" and package_hash(variant) == package.package_hash]
        assert unchanged == []
