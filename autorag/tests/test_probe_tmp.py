"""Throwaway probe: what the same question shows after the 'not used' button was clicked (meanings on, as shipped)."""
from __future__ import annotations

import unittest
from unittest import mock

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_inside_value as iv
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class Probe(iv.InsideAValue):
    def test_probe(self) -> None:
        for name, question in (("library", "How many French books are in our catalogue?"),
                               ("depot", "How many parts are in the care family?")):
            with mock.patch.object(trm, "_db", lambda path: iv._make(path, iv._WORLDS[name], True)):
                world = trm._World(self)  # noqa: SLF001
            world.hidden = ()
            auth = tr._auth(self)  # noqa: SLF001
            auth.grant_resource("analyst", [trm.SRC])
            world.build()
            for press in (0, 1):
                engine = world.engine(auth)
                for turn in ("ask", "again"):
                    card = engine.answer(question, "ann", conversation_id="c")
                    print("PROBE", name, turn, card.message_id, repr(card.message), [c.label for c in card.choices], repr(card.text), repr(card.read_note if hasattr(card, "read_note") else ""))
                    if not card.choices:
                        break
                    if turn == "ask":
                        out = engine.answer(card.choices[min(press, len(card.choices) - 2)].value, "ann", conversation_id="c")
                        print("PROBE clicked", press, out.message_id, repr(out.text))


del iv.InsideAValue
