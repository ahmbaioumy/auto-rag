"""Which reader takes which file, the limits as settings, and files that were renamed, changed or locked."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from autorag.engine.config import ConfigService
from autorag.engine.reader_registry import LIMIT_KEYS, check_file, load_limits, reader_for, setting_specs
from autorag.engine.source_rows import ReadError

UI = Path(__file__).resolve().parents[1] / "ui"


def test_readers_by_file_kind():
    assert [reader_for(name) for name in ("a.CSV", "b.xlsx", "c.pdf", "d.md")] == ["delimited", "workbook", "pdf", "text"]
    for name, reason in (("a.xls", "old_excel_format"), ("a.zip", "file_kind_not_supported")):
        with pytest.raises(ReadError, match=reason):
            reader_for(name)


def test_every_limit_is_a_setting_with_default_range_and_help():
    words = yaml.safe_load((UI / "strings.proposal.yaml").read_text(encoding="utf-8"))
    page = yaml.safe_load((UI / "settings.proposal.yaml").read_text(encoding="utf-8"))
    for key, spec in setting_specs().items():
        assert {"default", "recommended", "range"} <= set(spec), key
        shown = [group[key] for group in page.values() if isinstance(group, dict) and key in group]
        if key == "excel_total_words":  # a word list; not on the settings page
            continue
        assert shown and shown[0]["help"] in words, key
        assert shown[0]["default"] == spec["default"], key


def test_limits_are_read_and_a_value_outside_the_range_is_refused():
    svc = ConfigService()
    limits = load_limits(svc)
    assert set(limits) == set(LIMIT_KEYS) and limits["web_enabled"] is False
    assert load_limits(svc, {"web_max_pages": 3})["web_max_pages"] == 3
    for chosen in ({"web_max_pages": 0}, {"web_enabled": "yes"}, {"unknown": 1}):
        with pytest.raises(ReadError):
            load_limits(svc, chosen)


def test_renamed_changed_copied_and_locked(tmp_path: Path, monkeypatch):
    first = tmp_path / "may.csv"
    first.write_bytes(b"a,b\n1,2\n")
    new = check_file(first, {}, 1000)
    assert new.status == "new"
    known = {new.state.path: new.state}
    assert check_file(first, known, 1000).status == "unchanged"
    copy = tmp_path / "may-copy.csv"
    copy.write_bytes(first.read_bytes())
    assert check_file(copy, known, 1000).status == "copy"
    copy.unlink()
    renamed = tmp_path / "may-final.csv"
    first.rename(renamed)
    seen = check_file(renamed, known, 1000)
    assert seen.status == "renamed" and seen.previous == new.state
    renamed.rename(first)
    first.write_bytes(b"a,b\n1,3\n")
    assert check_file(first, known, 1000).status == "changed"

    def locked(self):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "read_bytes", locked)
    kept = check_file(first, known, 1000)
    assert (kept.status, kept.reason, kept.state) == ("kept_old", "source_locked", new.state)


def test_changed_while_reading_keeps_the_old_state(tmp_path: Path, monkeypatch):
    path = tmp_path / "f.csv"
    path.write_bytes(b"a\n1\n")
    old = check_file(path, {}, 1000).state
    original = Path.read_bytes

    def growing(self):
        data = original(self)
        with self.open("ab") as handle:
            handle.write(b"2\n")
        return data

    monkeypatch.setattr(Path, "read_bytes", growing)
    check = check_file(path, {old.path: old}, 1000)
    assert (check.status, check.reason, check.state) == ("kept_old", "source_changed_during_read", old)
