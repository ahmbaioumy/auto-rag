"""Adapter tests use small files passed through the existing readers."""

from __future__ import annotations

from pathlib import Path

import pytest

from autorag.engine.config import ConfigService
from autorag.engine.file_package_adapter import FilePackageContext, ingest_file
from autorag.engine.source_package import Rights


class RegistryFixture:
    def __init__(self):
        self.values = {}

    def get_id(self, kind: str, path: tuple[str, ...]) -> str:
        key = (kind, path)
        if key not in self.values:
            self.values[key] = f"registered-{len(self.values)}"
        return self.values[key]


def _context():
    svc = ConfigService()
    return FilePackageContext(
        config=svc.load(), svc=svc,
        rights=Rights(policy_id="policy", revision="a" * 64, resource_ids=(), row_scope_id="row-scope",
                      allowed_roles=("analyst",), deny_roles=(), admin_only=False),
        max_rows=1000, max_columns=100, max_bytes=1000000, preview_rows=5, total_words=(),
    )


def test_markdown_spans_are_exact_slices_of_gated_retained_text(tmp_path: Path):
    path = tmp_path / "brief.md"
    path.write_text("# North\nRevenue is stable.\n\n## Costs\nCosts are lower.", encoding="utf-8")
    result = ingest_file(path, registry=RegistryFixture(), context=_context())
    package = result.packages[0]
    artifact = result.artifacts[0].text
    assert package.payload_kind == "TEXT"
    assert package.payload.spans
    assert all(artifact[span.start:span.end] == span.text for span in package.payload.spans)
    assert all(span.heading_path for span in package.payload.spans)


def test_csv_quoted_newline_trailing_empty_and_short_record_are_covered(tmp_path: Path):
    path = tmp_path / "calls.csv"
    path.write_text('Name,Note,Amount\nA,"two\nlines",\nB,last\n', encoding="utf-8")
    context = _context()
    result = ingest_file(path, registry=RegistryFixture(), context=context, confirmed_tables=("calls",))
    assert any(package.payload_kind == "TABLE" for package in result.packages)
    assert any("short_csv_record" in reason for reason in result.coverage.reasons)
    assert result.packages[0].coverage.copy_complete is False


def test_excel_lists_hidden_sheet_and_uncached_formula(tmp_path: Path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "workbook.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Visible"
    sheet.append(("Title", None))
    sheet.append(("Calls", "Formula"))
    sheet.append(("North", "=1+2"))
    hidden = book.create_sheet("Archive")
    hidden.sheet_state = "hidden"
    hidden.append(("Not selected",))
    book.save(path)
    result = ingest_file(path, registry=RegistryFixture(), context=_context(), confirmed_tables=("Visible",))
    assert any(unit.state == "excluded" and unit.locator.sheet == "Archive" for unit in result.coverage.units)
    assert any("uncached_formula" in reason for reason in result.coverage.reasons)


def test_pdf_unread_page_is_not_omitted_from_coverage(tmp_path: Path):
    from autorag.tests.fixtures.g6.builders import make_pdf_streams

    path = make_pdf_streams(tmp_path / "mixed.pdf", streams=[
        "BT /F1 12 Tf 72 720 Td (Readable page) Tj ET", "0 0 100 100 re f", "",
    ])
    result = ingest_file(path, registry=RegistryFixture(), context=_context())
    assert all(package.payload_kind == "TEXT" for package in result.packages)
    assert any(unit.state == "unreadable" and unit.locator.page == 2 for unit in result.coverage.units)


def test_invalid_csv_encoding_returns_incomplete_coverage(tmp_path: Path):
    path = tmp_path / "bad.csv"
    path.write_bytes(b"name,value\nA,\xff\n")
    result = ingest_file(path, registry=RegistryFixture(), context=_context())
    assert not result.packages
    assert not result.coverage.inventory_complete
    assert any("encoding_uncertain" in reason for reason in result.coverage.reasons)
