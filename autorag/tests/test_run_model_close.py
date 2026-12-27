"""person6: the link to a table of persons however its identifiers are stored, a total that starts again each period in a table
without a date, and the model that may close a column and never opens one. Invented data (a fencing salle)."""

from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import column_model as cm
from autorag.engine import discovery
from autorag.engine import person_evidence as pe
from autorag.engine.config import ConfigService

_N = 40
_MAIL = [f"f{i}@salle.example" for i in range(_N)]
_BORN = [(dt.date(1950, 1, 1) + dt.timedelta(days=400 * i)).isoformat() for i in range(_N)]
_NICK = [f"{'abcdefgh'[i % 8]}{'klmnopqr'[i // 8 % 8]}zu{i}" for i in range(_N)]  # with digits: no rule takes it for an account


def _table(name: str, columns: dict[str, tuple[str, list[Any]]], key: str = ""):
    rows = max(len(v) for _, v in columns.values())
    cols = [discovery.ColumnInfo(name=c, type_name=kind, nullable=True, ordinal=i, distinct_count=len(set(map(str, v))),
                                 fill_rate=1.0, min_value=min(v) if kind != "TEXT" else None,
                                 max_value=max(v) if kind != "TEXT" else None)
            for i, (c, (kind, v)) in enumerate(columns.items())]
    info = discovery.TableInfo(schema_name="main", name=name, columns=cols, row_count=rows,
                               primary_key=(key,) if key else ())
    return info, {("main", name, c): list(v) for c, (_, v) in columns.items()}


def _judge(*tables: Any, top: int = 0) -> dict[str, discovery.ColumnInfo]:
    infos = [t for t, _ in tables]
    values = {k: v[: top or None] for _, held in tables for k, v in held.items()}
    full = {k: v for _, held in tables for k, v in held.items()}

    def read(t: Any, wanted: list[str], most: int) -> list[dict[str, Any]]:
        return [{c: full[("main", t.name, c)][i] for c in wanted} for i in range(min(t.row_count, most))]

    pe.judge(infos, values, [], ConfigService(), read)
    return {f"{t.name}.{c.name}": c for t in infos for c in t.columns}


def _fencers(ref: str = "fencer_ref", kind: str = "INTEGER", ids: list[Any] | None = None, key: str = "fencer_ref"):
    return _table("fencers", {ref: (kind, ids or list(range(100, 100 + _N))), "contact_email": ("TEXT", _MAIL),
                              "born_on": ("DATE", _BORN)}, key)


def _elsewhere(ids: list[Any], kind: str = "INTEGER", ref: str = "fencer_ref"):
    return _table("fencer_elsewhere", {ref: (kind, ids), "piste_board_shown": ("TEXT", [n[:4] + "qq" + n[:1] for n in _NICK[: len(ids)]]),
                                       "blade_kind": ("TEXT", [("foil", "epee", "sabre")[i % 3] for i in range(len(ids))])})


class LinkTest(unittest.TestCase):
    """The handle of a person in a table that says so only by a same-named identifier."""

    def assert_found(self, *tables: Any, **more: Any) -> None:
        found = _judge(*tables, **more)
        self.assertEqual("account", found["fencer_elsewhere.piste_board_shown"].person)
        self.assertFalse(found["fencer_elsewhere.blade_kind"].person)

    def test_numbers(self) -> None:
        self.assert_found(_fencers(), _elsewhere(list(range(100, 100 + _N))))

    def test_text_identifier_without_a_key_capitals_and_blanks(self) -> None:
        self.assert_found(_fencers(kind="TEXT", ids=[f"FX-{i}  " for i in range(_N)], key=""),
                          _elsewhere([f" fx-{i}" for i in range(_N)], "TEXT"))

    def test_number_there_text_here(self) -> None:
        self.assert_found(_fencers(), _elsewhere([f"{100 + i}.0" for i in range(_N)], "TEXT"))

    def test_more_persons_than_one_look_reads(self) -> None:
        service = ConfigService.engine_setting
        with mock.patch.object(ConfigService, "engine_setting",
                               lambda self, s, k: 15 if k == "person_compare_rows" else service(self, s, k)):
            self.assert_found(_fencers(), _elsewhere(list(range(139, 99, -1))))

    def test_bare_id_named_by_its_table(self) -> None:
        self.assert_found(_fencers(ref="id", key="id"), _elsewhere(list(range(100, 100 + _N))))


class RestartTest(unittest.TestCase):
    def test_a_total_per_season_and_round_without_a_date_waits(self) -> None:
        rows = [(m, season, turn) for m in range(12) for season in (1, 2, 3) for turn in (1, 2, 3, 4)]
        found = _judge(_table("bout_tally", {
            "fencer_ref": ("INTEGER", [m for m, _, _ in rows]), "season_no": ("INTEGER", [s for _, s, _ in rows]),
            "round_no": ("INTEGER", [t for _, _, t in rows]),
            "hits_total": ("INTEGER", [t * (3 + m % 3) + s % 2 for m, s, t in rows]),
            "hits_scored": ("INTEGER", [(7 * m + 5 * s + 3 * t * t) % 11 for m, s, t in rows])}))
        self.assertTrue(found["bout_tally.hits_total"].cumulative)
        self.assertFalse(found["bout_tally.hits_scored"].cumulative)


class ShortListTest(unittest.TestCase):
    def test_a_category_of_a_short_list_of_products_stays_open(self) -> None:
        found = _judge(_table("Products", {"product": ("TEXT", ["Apple", "Pear", "Carrot", "Potato", "Bread"]),
                                           "category": ("TEXT", ["Fruits", "Fruits", "Vegetables", "Vegetables", "Bakery"]),
                                           "unit_price": ("REAL", [2.5, 3.0, 1.25, 1.0, 4.0])}))
        self.assertFalse(found["Products.category"].person)


class _Model:
    def __init__(self, answers: dict[str, str]) -> None:
        self.answers, self.prompts = answers, []

    def complete_json(self, prompt: str, keys: set[str], **more: Any) -> dict[str, Any]:
        self.prompts.append(prompt)
        return {"parsed": {k: {"reason": "x", "answer": self.answers.get(k, "shared_group")} for k in keys}}


class ModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp()) / "closed.json"
        self.addCleanup(cm.set_provider, None)

    def _salle(self):  # the handle table names its owner by a word the link does not know
        words = [f"{w} {i}" for i, w in enumerate(["lamp", "rope", "mask", "bell"] * 10)]
        return (_fencers(), _elsewhere(list(range(100, 100 + _N))),
                _table("kit_shelf", {"shelf_no": ("INTEGER", list(range(_N))), "kit_label": ("TEXT", words),
                                     "kept_by_shown": ("TEXT", _NICK)}, "shelf_no"))

    def test_closes_never_opens_and_keeps_what_it_closed(self) -> None:
        model = _Model({"kept_by_shown": cm.ONE_PERSON, "kit_label": cm.UNSURE, "contact_email": cm.THING})
        cm.set_provider(lambda: model, self.folder)
        found = _judge(*self._salle())
        self.assertEqual(cm.CLOSED, found["kit_shelf.kept_by_shown"].person)
        self.assertFalse(found["kit_shelf.kit_label"].person)  # unsure in a table that points at nobody
        self.assertTrue(found["fencers.contact_email"].person)  # never asked, never opened
        self.assertNotIn(_NICK[3], "".join(model.prompts))
        cm.set_provider(lambda: None, self.folder)  # an update while the model does not answer
        self.assertEqual(cm.CLOSED, _judge(*self._salle())["kit_shelf.kept_by_shown"].person)

    def test_the_second_build_asks_nothing_and_says_the_same(self) -> None:
        model = _Model({"kept_by_shown": cm.ONE_PERSON})
        cm.set_provider(lambda: model, self.folder)
        first = {k: c.person for k, c in _judge(*self._salle()).items()}
        asked = len(model.prompts)
        model.answers = {"kit_label": cm.ONE_PERSON}  # a model that would say otherwise the second time
        self.assertEqual(first, {k: c.person for k, c in _judge(*self._salle()).items()})
        self.assertEqual(asked, len(model.prompts))

    def test_unsure_is_closed_where_the_table_points_at_persons(self) -> None:
        cm.set_provider(lambda: _Model({"note_kind": cm.UNSURE}), self.folder)
        ids = list(range(100, 100 + _N))
        found = _judge(_fencers(), _table("fencer_marks", {
            "fencer_ref": ("INTEGER", ids), "note_kind": ("TEXT", [f"m{i} k" for i in range(_N)])}))
        self.assertEqual(cm.DOUBTED, found["fencer_marks.note_kind"].person)


if __name__ == "__main__":
    unittest.main()
