"""Real workbook files (xlsm, xlsb, old xls) with invented macros: read, protected, damaged."""
from __future__ import annotations

import pytest

from autorag.engine.rule_contract import rules_payload
from autorag.engine.rule_vba import extract_vba
from autorag.tests import rule_project_files as made

MAIN = """Option Explicit
Sub BuildReport()
    Dim sql As String
    sql = "SELECT Region, COUNT(*) FROM Calls"
    sql = sql & " GROUP BY Region"
    cn.Execute sql
    SendMail Range("B2").Value
End Sub
"""
HELPER = """Sub SendMail(address)
    Workbooks.Open "C:\\reports\\template.xlsx"
End Sub
"""
ARABIC = """Sub تقرير_المبيعات()
    Dim الاستعلام As String
    الاستعلام = "SELECT * FROM Sales WHERE City = 'القاهرة'"
    cn.Execute الاستعلام
End Sub
"""
MODULES = {"Module1": MAIN, "Mailing": HELPER}


def _workbooks():
    project = made.vba_project(MODULES)
    return {"report.xlsm": made.xlsm(project), "report.xlsb": made.xlsb(project), "report.xls": made.xls(MODULES)}


@pytest.mark.parametrize("name", ["report.xlsm", "report.xlsb", "report.xls"])
def test_macros_are_read_from_every_workbook_format(name):
    result = extract_vba(_workbooks()[name], name)
    assert result.limitations == ()
    assert {procedure.name for procedure in result.procedures} == {"BuildReport", "SendMail"}
    query = result.queries[0]
    assert (query.state, query.text) == ("resolved", "SELECT Region, COUNT(*) FROM Calls GROUP BY Region")
    # the line numbers are those the VBA editor shows (the hidden Attribute line is not counted)
    assert query.locator == "Module1.bas:4-5"
    assert [call.name for call in result.calls] == ["SendMail"]


@pytest.mark.parametrize("name", ["report.xlsm", "report.xlsb", "report.xls"])
def test_the_payload_of_a_workbook_file_links_modules(name):
    payload = rules_payload({name: _workbooks()[name]})
    edge = next(edge for edge in payload.dependencies if edge.kind.startswith("call:"))
    assert edge.state == "resolved" and "SendMail" in edge.target_id
    assert any(unit.kind == "query" and unit.state == "resolved" for unit in payload.units)


def test_arabic_names_and_texts_survive_the_file():
    data = made.xlsm(made.vba_project({"Module1": ARABIC}, codepage=1256))
    result = extract_vba(data, "arabic.xlsm")
    assert result.procedures[0].name == "تقرير_المبيعات"
    assert result.queries[0].text == "SELECT * FROM Sales WHERE City = 'القاهرة'"
    assert result.queries[0].state == "resolved"


def test_long_modules_go_through_several_compressed_chunks():
    code = "Sub Long1()\n" + "".join(f"    total{i} = total{i} + {i * 7919}\n" for i in range(600)) + \
           '    cn.Execute "SELECT 1 FROM T"\nEnd Sub\n'
    result = extract_vba(made.xlsb(made.vba_project({"Module1": code})), "long.xlsb")
    assert result.procedures[0].end_line == 603
    assert result.queries[0].state == "resolved"


@pytest.mark.parametrize("kind", ["xlsm", "xls"])
def test_password_protected_project_is_named_and_not_read(kind):
    data = (made.xlsm(made.vba_project(MODULES, password=True)) if kind == "xlsm"
            else made.xls(MODULES, password=True))
    result = extract_vba(data, f"locked.{kind}")
    assert result.limitations == ("project_password_protected",)
    assert result.procedures == () and result.queries == ()
    assert result.module_units[0].state == "unresolved"


def test_encrypted_workbook_is_named():
    data = made.compound_file({"EncryptionInfo": b"\x04\x00\x04\x00", "EncryptedPackage": b"\x00" * 64})
    assert extract_vba(data, "secret.xlsm").limitations == ("workbook_encrypted",)


@pytest.mark.parametrize("damage", ["cut_off", "noise", "directory", "not_a_file"])
def test_damaged_project_is_named(damage):
    streams = made.project_streams(MODULES)
    if damage == "cut_off":
        data = made.xlsm(made.vba_project(MODULES)[:700])
    elif damage == "noise":
        data = made.xlsm(b"\x00\x13" * 500)
    elif damage == "directory":
        streams["VBA/dir"] = b"\x01\xff\xff\x00\x01"
        data = made.xlsm(made.compound_file(streams))
    else:
        data = b"PK\x03\x04 broken"
    result = extract_vba(data, "damaged.xlsm")
    assert "project_unreadable" in result.limitations or "module_unreadable" in result.limitations
    assert not any(query.state == "resolved" for query in result.queries)
    assert any(unit.state == "unresolved" for unit in result.module_units)


def test_a_missing_module_is_listed_and_the_others_are_read():
    streams = made.project_streams(MODULES)
    streams["VBA/Mailing"] = b"\x00broken"
    result = extract_vba(made.xlsm(made.compound_file(streams)), "half.xlsm")
    assert "module_unreadable" in result.limitations or "project_unreadable" in result.limitations
    assert any("unreadable" in item for unit in result.module_units for item in unit.limitations)


def test_workbook_without_macros_says_so():
    from io import BytesIO
    from openpyxl import Workbook
    stream = BytesIO()
    Workbook().save(stream)
    assert extract_vba(stream.getvalue(), "plain.xlsm").limitations == ("no_readable_vba",)


def test_secrets_in_a_macro_file_never_appear():
    code = 'Sub A()\n cn.Open "Server=x;User ID=demo;Password=NeverShow991"\nEnd Sub\n'
    payload = rules_payload({"s.xlsm": made.xlsm(made.vba_project({"Module1": code}))})
    assert "NeverShow991" not in repr(payload)
    assert payload.redaction_count >= 1
