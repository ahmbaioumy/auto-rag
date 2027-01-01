"""laysearch: the short list from a large layer. The vectors here are a small deterministic stand-in that only proves the
plumbing; the real embedding models are measured by scripts/bench/layer_search_measure.py."""

from __future__ import annotations

import dataclasses
import hashlib
import tempfile
import unittest
from pathlib import Path

from autorag.engine import doc_index, doc_ingest, layer_search as ls
from autorag.tests.test_g6_docs import _config, _gate_doc


def _embed(texts):
    out = []
    for text in texts:
        vector = [0.0] * 64
        for word in text.casefold().split():
            vector[int(hashlib.sha256(word.strip(".?!,").encode()).hexdigest(), 16) % 64] += 1.0
        norm = sum(x * x for x in vector) ** 0.5 or 1.0
        out.append([x / norm for x in vector])
    return out


def _figure(ident, name, meaning="", *words, needs=None, unit="number"):
    return ls.Entry(ls.FIGURE, ident, "shop", (name, meaning, *words, unit), needs or (f"shop/{ident}",))


def _value(column, value, needs=None):
    return ls.Entry(ls.VALUE, f"{column}={value}", "shop", (value,), needs or (f"shop/{column}",), "t", column)


FIGURES = [
    _figure("loaves", "Loaves baked", "How many loaves came out of the oven"),
    _figure("refunds", "Refunded tickets", "Tickets paid back to the buyer"),
    _figure("harvest", "Harvest weight", "Tonnes brought in from the field"),
    _figure("salary", "Salary paid", "Money paid to staff", needs=("shop/salary",)),
    _figure("rain", "Rain measured", "Millimetres of rain"),
]
VALUES = [_value("town", "Alderby"), _value("depot", "Alderby"), _value("town", "Brackwell"),
          _value("staff", "Brackwell Secret", needs=("shop/staff",))]
CLOSED = {"shop/salary", "shop/staff"}


def everything(needs):
    return True


def limited(needs):
    return not CLOSED & set(needs)


def _layer(entries, **kw):
    return ls.Layer(lambda generation: entries, lambda: 1, **kw)


def _ids(result, kind=ls.FIGURE):
    return [h.ident for h in result.of(kind)]


class TestRights(unittest.TestCase):
    def test_closed_never_comes_out_not_even_as_a_count(self):
        layer = _layer(FIGURES + VALUES, embed=_embed)
        for way in ls.WAYS:
            turns = ["salary paid to Brackwell Secret staff"]
            open_user = layer.search(turns, everything, way=way, limit=2)
            closed_user = layer.search(turns, limited, way=way, limit=2, keep=("salary",))
            self.assertIn("salary", _ids(open_user), way)
            self.assertEqual(open_user.left_out, {ls.FIGURE: 3, ls.VALUE: 2}, way)
            self.assertNotIn("salary", _ids(closed_user), way)
            self.assertNotIn("staff=Brackwell Secret", _ids(closed_user, ls.VALUE), way)
            self.assertEqual(closed_user.left_out, {ls.FIGURE: 2, ls.VALUE: 1}, way)

    def test_closed_entries_do_not_move_the_order_of_the_open_ones(self):
        turns = ["money paid to the buyer"]
        with_closed = _layer(FIGURES, embed=_embed).search(turns, limited, limit=10)
        without = _layer([e for e in FIGURES if limited(e.needs)], embed=_embed).search(turns, limited, limit=10)
        self.assertEqual(_ids(with_closed), _ids(without))

    def test_an_entry_without_rights_is_closed(self):
        layer = _layer([ls.Entry(ls.FIGURE, "x", "shop", ("Loaves",), ())])
        result = layer.search(["loaves"], everything)
        self.assertEqual((list(result.hits), result.left_out), ([], {}))


class TestFinding(unittest.TestCase):
    def test_typing_mistakes(self):
        layer = _layer(FIGURES, embed=_embed)
        self.assertEqual(_ids(layer.search(["refnded tikets"], everything, way="words", limit=1)), ["refunds"])
        # joined: the stand-in vectors know nothing of misspelled words, so only "within two" is asked
        self.assertIn("refunds", _ids(layer.search(["refnded tikets"], everything, way="joined", limit=2)))

    def test_follow_up_keeps_the_earlier_figure(self):
        layer = _layer(FIGURES, embed=_embed)
        for way in ls.WAYS:
            got = _ids(layer.search(["harvest weight from the field", "and the month before?"], limited, way=way, limit=2))
            self.assertIn("harvest", got, way)

    def test_newest_turn_is_not_buried_by_earlier_ones(self):
        layer = _layer(FIGURES, embed=_embed)
        turns = ["harvest weight", "salary paid", "rain measured", "loaves baked"]
        self.assertIn("loaves", _ids(layer.search(turns, everything, limit=2)))

    def test_kept_figures_stay(self):
        result = _layer(FIGURES).search(["loaves"], everything, limit=1, keep=("rain",))
        self.assertEqual(_ids(result), ["rain"])
        self.assertEqual(result.left_out[ls.FIGURE], 4)

    def test_kept_values_stay(self):
        layer = _layer(FIGURES + VALUES)
        got = layer.search(["loaves"], everything, limit=1, keep=("town=Brackwell",))
        self.assertEqual(_ids(got, ls.VALUE), ["town=Brackwell"])

    def test_an_earlier_turn_is_not_embedded_again(self):
        embedded = []

        def embed(texts):
            embedded.extend(texts)
            return _embed(texts)

        layer = _layer(FIGURES, embed=embed)
        turns = ["harvest weight", "salary paid", "rain measured", "loaves baked"]
        layer.search(turns, everything)
        del embedded[:]
        layer.search([*turns, "and then?"], everything)
        self.assertEqual(embedded, ["and then?"])

    def test_a_value_in_two_columns_brings_both(self):
        layer = _layer(FIGURES + VALUES, embed=_embed)
        for way in ls.WAYS:
            hits = layer.search(["loaves in alderby"], everything, way=way, limit=2).of(ls.VALUE)
            self.assertEqual({(h.column, h.text) for h in hits}, {("town", "Alderby"), ("depot", "Alderby")}, way)

    def test_admins_other_words_are_searched(self):
        layer = _layer([_figure("a", "Alpha"), _figure("b", "Beta", "", "takings")])
        self.assertEqual(_ids(layer.search(["takings"], everything, limit=1)), ["b"])

    def test_very_short_and_empty_texts(self):
        layer = _layer(FIGURES + VALUES, embed=_embed)
        for way in ls.WAYS:
            for turns in ([], [""], ["?"], ["a"], ["ok", ""], ["42"], ['"rain" OR (NOT *']):
                result = layer.search(turns, everything, way=way, limit=3)
                self.assertEqual(len(result.of(ls.FIGURE)), 3, (way, turns))

    def test_long_texts(self):
        class Short:
            max_seq_length = 8

            def count_query_tokens(self, text):
                return len(text.split())

            def embed(self, texts):
                assert all(len(t.split()) <= self.max_seq_length for t in texts), "too long for the model"
                return _embed(texts)

        layer = _layer(FIGURES, embed=Short())
        long = " ".join(f"word{n}" for n in range(3000))
        for turns in ([long + " harvest weight"], [long, "harvest weight"]):
            self.assertIn("harvest", _ids(layer.search(turns, everything, limit=2)))

    def test_a_thousand_figures(self):
        many = [_figure(f"f{n}", f"Thing number {n} counted", f"Count of item kind {n}") for n in range(1000)]
        result = _layer(many + FIGURES, embed=_embed).search(["refunded tickets"], everything, limit=20)
        self.assertEqual(len(result.of(ls.FIGURE)), 20)
        self.assertEqual(result.left_out[ls.FIGURE], 985)
        self.assertEqual(_ids(result)[0], "refunds")

    def test_without_a_meaning_model_the_result_says_words(self):
        layer = _layer(FIGURES)
        self.assertEqual(layer.search(["rain"], everything).way, "words")
        with self.assertRaises(ValueError):
            layer.search(["rain"], everything, way="meaning")


class TestGeneration(unittest.TestCase):
    def test_a_new_generation_is_seen_at_once(self):
        layers = {1: [_figure("old", "Old figure")], 2: [_figure("new", "New figure")]}
        now, embedded = [1], []

        def embed(texts):
            embedded.extend(texts)
            return _embed(texts)

        layer = ls.Layer(layers.__getitem__, lambda: now[0], embed=embed)
        self.assertEqual(_ids(layer.search(["figure"], everything)), ["old"])
        now[0] = 2
        result = layer.search(["figure"], everything)
        self.assertEqual((_ids(result), result.generation), (["new"], 2))

    def test_unchanged_texts_are_not_prepared_again(self):
        now, embedded = [1], []

        def embed(texts):
            embedded.extend(texts)
            return _embed(texts)

        layer = ls.Layer(lambda generation: FIGURES, lambda: now[0], embed=embed)
        self.assertEqual(layer.prepare(), 1)
        first = len(embedded)
        now[0] = 2
        self.assertEqual(layer.prepare(), 2)
        self.assertEqual(len(embedded), first)


class TestSettings(unittest.TestCase):
    def test_every_value_is_a_setting_in_its_range(self):
        for name, entry in ls.entries().items():
            self.assertTrue({"default", "recommended", "range", "topic", "name"} <= set(entry), name)
        with self.assertRaises(ValueError):
            _layer(FIGURES, settings={"list_length": 0})
        with self.assertRaises(ValueError):
            _layer(FIGURES, settings={"nothing_like_it": 1})


class TestPassages(unittest.TestCase):
    def test_passages_come_from_the_document_index_with_its_rights(self):
        with tempfile.TemporaryDirectory() as folder:
            svc, cfg = _config(Path(folder), documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})
            index = doc_index.DocIndex(":memory:", svc=svc)
            try:
                for ident, text in (("d1", "refund rule of the shop"), ("d2", "refund rule for the night")):
                    doc = doc_ingest.ExtractedDocument(
                        source_path=Path(folder) / f"{ident}.md", format_name="md",
                        sections=(doc_ingest.ExtractedSection(label="S", text=text),), text=text, raw_sha256="1" * 64)
                    index.add_passages_and_pieces(doc_ingest.cut_passages_and_pieces(
                        _gate_doc(doc, svc=svc), doc_id=ident, folder="pub", config=cfg, svc=svc), config=cfg)
                layer = _layer(FIGURES)
                analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
                nobody = doc_index.Principal(user="b", roles=frozenset(), is_admin=False)
                result = layer.search(["refund rule"], everything, limit=1, documents=(index, analyst))
                self.assertEqual([(h.kind, h.source) for h in result.of(ls.PASSAGE)], [(ls.PASSAGE, "d1")])
                self.assertEqual(result.left_out[ls.PASSAGE], 1)
                none = layer.search(["refund rule"], everything, documents=(index, nobody))
                self.assertEqual((none.of(ls.PASSAGE), ls.PASSAGE in none.left_out), ([], False))
            finally:
                index.close()

    def test_a_long_chat_with_the_meaning_model(self):
        """The document index refuses a query longer than its passage size, so a long chat is asked in parts."""

        class Model:
            model_hash, max_seq_length = "m1", 512

            def count_query_tokens(self, text):
                return len(text.split())

            def embed(self, texts):
                return _embed(texts)

        with tempfile.TemporaryDirectory() as folder:
            svc, cfg = _config(Path(folder), documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})
            index = doc_index.DocIndex(":memory:", svc=svc)
            try:
                text = "refund rule of the shop"
                doc = doc_ingest.ExtractedDocument(
                    source_path=Path(folder) / "d.md", format_name="md",
                    sections=(doc_ingest.ExtractedSection(label="S", text=text),), text=text, raw_sha256="1" * 64)
                cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=svc), doc_id="d", folder="pub", config=cfg,
                                                         svc=svc)
                index.add_passages_and_pieces(dataclasses.replace(cut, mode="tokens"), vectors=_embed([text]),
                                              model_hash="m1", config=cfg)
                analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
                turns = [" ".join(f"w{n}x{at}" for at in range(30)) for n in range(9)] + ["refund rule"]
                turns[3] = " ".join(f"long{at}" for at in range(400))  # one turn alone above the passage size
                model = Model()
                result = _layer(FIGURES, embed=model).search(turns, everything, documents=(index, analyst, model))
                self.assertEqual([h.source for h in result.of(ls.PASSAGE)], ["d"])
            finally:
                index.close()


if __name__ == "__main__":
    unittest.main()
