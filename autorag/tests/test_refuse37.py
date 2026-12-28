"""refuse37: a saved meaning is used and shown only when its values pass the rule for enough people; the AI is never given
a value too few people hold. Invented data (the database of test_refuse36)."""

from __future__ import annotations

import json
import unittest
from typing import Any

from autorag.engine import answer_loop as al
from autorag.engine import meanings
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_refuse36 as r36

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class _Captured:
    """SCRIPTED MODEL: keeps everything it is given."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def next_step(self, system: str, transcript: str, *, deadline: float | None, **offer: Any) -> dict[str, str]:
        self.seen.append(f"{system}\n{transcript}\n{offer}")
        return {"thought": "look", "tool": "find", "args": json.dumps({"text": "city customers qazvin kerman"})}


class TooFewPeople(unittest.TestCase):
    engine = r36.AOnePersonValue.engine

    def setUp(self) -> None:
        self.ann = self.engine(r36._ONE)  # noqa: SLF001

    def mark(self) -> str:
        return self.ann._gate.rights_mark("ann")  # noqa: SLF001

    def saved(self, phrase: str, value: str) -> tuple[Any, Any]:
        """A reading ann confirmed while `value` was still held by enough people."""
        way = self.ann._plan_way  # noqa: SLF001
        catalogue, everything = way._now()  # noqa: SLF001
        form = {"operation": "rows", "column": "customers", "split": [], "year": 0, "month": 0, "top": 0,
                "filters": [{"column": "customers.city", "value": value}]}
        target = meanings.reading_target(phrase, phrase, form)
        self.ann._meanings.save("ann", phrase, meanings.READING, target, meanings.version_of(target, everything), rights=self.mark())  # noqa: SLF001
        return catalogue, everything

    def test_a_saved_meaning_is_shown_and_used_only_for_enough_people(self) -> None:
        way = self.ann._plan_way  # noqa: SLF001
        for value in ("Qazvin", "Kerman", "Atlantis"):
            self.saved(f"customers of my {value[0]} town", value)
        shown = {row["phrase"]: row for row in way.saved("ann")}
        self.assertIn("Kerman", shown["customers of my k town"]["means"])
        for phrase in ("customers of my q town", "customers of my a town"):  # one person; does not exist: the same
            self.assertNotIn(phrase, shown)  # join10: an entry this person may not be shown is left out whole
        self.assertNotIn("Qazvin", str(way.pairs("ann")))
        self.assertIsNotNone(way.known("customers of my K town", "ann", "k"))
        for phrase in ("customers of my Q town", "customers of my A town"):
            self.assertIsNone(way.known(phrase, "ann", "q"), phrase)

    def test_a_saved_word_for_a_value(self) -> None:
        way = self.ann._plan_way  # noqa: SLF001
        catalogue, everything = way._now()  # noqa: SLF001
        for word, value in (("homeone", "Qazvin"), ("homemany", "Kerman")):
            target = {"entry": "customers.city", "value": value}
            self.ann._meanings.save("ann", word, meanings.WORD, target, meanings.version_of(target, everything), rights=self.mark())  # noqa: SLF001
        entries = way._listing(catalogue, "ann")  # noqa: SLF001
        for word, required in (("homeone", []), ("homemany", [("customers.city", "Kerman")])):
            question, _, got = way._saved_words(f"customers in {word}", "ann", catalogue, entries)  # noqa: SLF001
            self.assertEqual(got, required, question)
        self.assertNotIn("Qazvin", str(way.saved("ann")))

    def test_the_model_is_never_given_it(self) -> None:
        for question, named in (("how many customers by city", False), ("how many customers from qazv", False),
                                ("how many customers from Qazvin", True)):
            with self.subTest(question=question):
                model = _Captured()
                al.AnswerLoop(self.ann, model).answer(question, "ann", question)
                given = "\\n".join(model.seen)
                self.assertIn("Kerman", given)
                self.assertEqual("Qazvin" in given, named, given[:600])
                self.assertNotIn("Lakeside", given)


if __name__ == "__main__":
    unittest.main()
