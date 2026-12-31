"""Columns with names of persons are closed for the Build, told by their content, not by their name alone; names of
products, places and teams stay open."""

from autorag.engine import person_evidence as pe

_PEOPLE = ["Aylin Marsh", "Bram Kuster", "Chidi Okafor", "Delia Voss", "Emre Tan", "Farah Idris"]


def _rules_and_settings():
    from autorag.tests import test_app3_build as tb
    from autorag.engine import generated_measures as gm
    import tempfile
    from pathlib import Path

    service = tb._service(Path(tempfile.mkdtemp()) / "none.sqlite")  # only its settings are read
    return pe._Rules(service), gm.Settings.read(service)


def test_names_are_told_by_their_content_and_things_stay_open():
    rules, settings = _rules_and_settings()
    held = lambda column, values: pe._names_by_content(column, "visits", values, rules, settings)
    assert held("zx", _PEOPLE) and held("seen_by", _PEOPLE)
    for column, values in (("product", ["Garden Hose", "Steel Bucket", "Glass Panel"]),
                           ("town", ["Port Said", "New Cairo", "Santa Rosa"]),
                           ("team", ["Night Owls", "Early Birds", "Blue Hawks"]),
                           ("unit", ["North Team", "South Team", "East Team", "West Team"]),
                           ("zx", ["Repair", "Fitting", "Cleaning"])):
        assert not held(column, values), column
