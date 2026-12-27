"""clicks36: fewer clicks without opening more. Columns of one kind that are never added up stand in ONE question that names
each of them, each with its own way out. A sum, a column nothing explains and a personal column never join it, and a Yes counts
only for what the page showed."""
from __future__ import annotations

import random
import sqlite3
import unittest
from typing import Any

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up
from autorag.ui import understood_view as uv

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

RATES = {"review.total_score", "answer.score"}
PERSONAL = {"staff.salary", "staff.health_score"}


def _make(conn: sqlite3.Connection) -> None:
    number = random.Random(36)
    conn.execute("CREATE TABLE staff (staff_id INTEGER PRIMARY KEY, name TEXT, salary REAL, health_score INTEGER)")
    conn.executemany("INSERT INTO staff VALUES (?,?,?,?)",
                     [(i, f"Person {i}", 2000.0 + i * 7, i % 9) for i in range(1, 61)])
    conn.execute("CREATE TABLE review (review_id INTEGER PRIMARY KEY, total_score INTEGER, pieces INTEGER)")
    conn.executemany("INSERT INTO review VALUES (?,?,?)",
                     [(i, number.randint(1, 100), number.randint(1, 30)) for i in range(1, 301)])
    conn.execute("CREATE TABLE answer (answer_id INTEGER PRIMARY KEY, score INTEGER, zorb REAL)")
    conn.executemany("INSERT INTO answer VALUES (?,?,?)",
                     [(i, number.randint(1, 10), round(number.uniform(1, 99), 2)) for i in range(1, 401)])


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        world = self.world = trm._World(self)  # noqa: SLF001
        world.db = world.root / "kinds.sqlite"
        with sqlite3.connect(world.db) as conn:
            _make(conn)
        conn.close()
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        world.build()
        self.admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)

    def data(self) -> dict[str, Any]:
        return up.collect(self.admin, "admin")

    def group(self) -> dict[str, Any]:
        return next(d for d in self.data()["doubts"] if d["cause"] == "kind" and "items" in d)

    def fields(self, group: dict[str, Any], ticked: set[str]) -> dict[str, str]:
        out = {"key": group["key"], "choice": "yes"}
        for n, item in enumerate(group["items"]):
            out.update({f"s_{n}": item["subject"], f"m_{n}": item["mark"]})
            if item["subject"] in ticked:
                out[f"t_{n}"] = "1"
        return out

    def stored(self) -> dict[str, str]:
        return {p.subject: p.decision for p in gm.list_proposals(self.world.model()) if p.decision}

    def page(self) -> str:
        from autorag.ui.server import _text

        return uv.page(self.data(), lambda key, **values: _text(self.world.svc, key, **values), "")


class OneQuestionTest(_Case):
    def test_one_yes_names_every_column_of_the_group(self) -> None:
        group = self.group()
        self.assertEqual({i["subject"] for i in group["items"]}, RATES)
        card = self.page().split('data-doubt="{}"'.format(group["key"]))[1].split("</article>")[0]
        for item in group["items"]:
            self.assertIn(f'value="{item["subject"]}"', card)
            self.assertIn(self.data()["entries"][item["subject"]].column.replace("_", " "), card.split("<form")[0] + card)
        self.assertEqual(up.answer_sums(self.admin, "admin", self.fields(group, RATES)), "saved")
        self.assertEqual(self.stored(), {s: gm.AVG for s in RATES})  # averages, never a sum

    def test_a_column_taken_out_stays_closed(self) -> None:
        self.assertEqual(up.answer_sums(self.admin, "admin", self.fields(self.group(), {"answer.score"})), "saved")
        self.assertEqual(set(self.stored()), {"answer.score"})
        self.assertNotEqual(self.data()["entries"]["review.total_score"].state, kl.CONFIRMED)

    def test_what_the_page_did_not_show_is_not_confirmed(self) -> None:
        group = self.group()
        sent = self.fields(group, RATES)
        stale = {k: ("x" if k.startswith("m_") else v) for k, v in sent.items()}
        self.assertEqual(up.answer_sums(self.admin, "admin", stale), "UI-LINKS-CHANGED")
        self.assertEqual(self.stored(), {})
        only_one = {k: v for k, v in sent.items() if not k.endswith("_1")}
        self.assertEqual(up.answer_sums(self.admin, "admin", only_one), "saved+new")
        self.assertEqual(len(self.stored()), 1)


class ProtectionTest(_Case):
    def test_a_personal_column_is_in_no_group_and_no_bulk_step(self) -> None:
        kinds = {p.subject: p.kind for p in gm.list_proposals(self.world.model())}
        self.assertEqual({kinds[s] for s in PERSONAL}, {gm.P_PERSONAL})
        grouped = {i["subject"] for d in self.data()["doubts"] for i in d.get("items", ())}
        self.assertFalse(grouped & PERSONAL)
        offered = self.admin.recommendation()
        self.assertIsInstance(self.admin.accept_all(str(self.world.store.active_generation()), offered["shown"], by="admin"), int)
        self.assertFalse(set(self.stored()) & PERSONAL)

    def test_a_sum_not_proven_keeps_its_own_yes(self) -> None:
        offered = self.admin.recommendation()
        self.admin.accept_all(str(self.world.store.active_generation()), offered["shown"], by="admin")
        self.assertNotIn("answer.zorb", self.stored())
        for doubt in self.data()["doubts"]:
            if "items" in doubt and doubt["cause"] == "kind":
                self.assertNotIn("answer.zorb", [i["subject"] for i in doubt["items"]])
                self.assertFalse([i for i in doubt["items"] if i["yes"]["choice"] in (gm.SUM, gm.LAST)])

    def test_only_kinds_whose_name_says_they_are_never_added_up_are_grouped(self) -> None:
        data = self.data()
        proposal = data["proposals"]["answer.score"]
        for kind in (gm.P_PERSONAL, gm.P_UNKNOWN, gm.P_AMOUNT, gm.P_CURRENCY, gm.P_KIND_CHANGED, gm.P_NAMES, gm.P_FEW_VALUES):
            singles = [{"key": f"kind|{s}", "cause": "kind", "subject": s, "yes": {"choice": gm.USE}, "no": None}
                       for s in sorted(RATES)]
            changed = {**data, "proposals": {s: proposal.__class__(**{**_fields(proposal), "kind": kind}) for s in RATES}}
            self.assertEqual(up._same_kind(changed, singles), singles, kind)  # noqa: SLF001


def _fields(proposal: Any) -> dict[str, Any]:
    import dataclasses

    return {f.name: getattr(proposal, f.name) for f in dataclasses.fields(proposal)}


if __name__ == "__main__":
    unittest.main()
