from autorag.engine.rule_contract import rules_payload


def test_multi_source_payload_preserves_all_units_holes_and_unread_files():
    files = {
        "calls.bas": b'Sub Run()\n q = "SELECT * FROM T"\n cn.Execute q\nEnd Sub\n',
        "rates.xlsx": b"not-a-workbook",
        "broken.cls": b'Private Declare Function X Lib "missing" ()\n',
    }
    payload = rules_payload(files, bundle_id="bundle", report_revision="r1")
    assert {unit.module for unit in payload.units} >= {"calls.bas", "rates.xlsx", "broken.cls"}
    assert any(unit.state == "unresolved" and "unreadable" in unit.limitations for unit in payload.units)
    assert payload.format_major == 1 and payload.format_minor == 1


def test_missing_declared_entry_point_is_explicit_and_manifest_gaps_are_named():
    payload = rules_payload({"bad.bas": b"Sub A()\nEnd Sub"}, entry_points=("missing",))
    missing = next(unit for unit in payload.units if unit.name == "missing")
    assert missing.state == "unresolved"
    assert "declared_entry_point_not_found" in missing.limitations
    assert payload.manifest.missing_parts == ("report_version", "input_snapshots", "finished_outputs")


def test_calls_between_separate_vba_files_are_linked_by_project_name():
    payload = rules_payload({
        "entry.bas": 'Sub Start()\n  Call Worker\nEnd Sub\n',
        "helpers.cls": 'Public Sub Worker()\nEnd Sub\n',
    })
    edge = next(edge for edge in payload.dependencies if edge.kind.startswith("call:"))
    assert edge.state == "resolved"
    assert edge.target_id in {unit.id for unit in payload.units}


def test_secret_is_absent_from_every_rules_payload_field():
    payload = rules_payload({
        "secrets.bas": b'Sub Run()\n  connection = "Server=demo;Password=NeverShowThisValue"\nEnd Sub\n'
    })
    assert "NeverShowThisValue" not in repr(payload)
    assert payload.redaction_count >= 1
