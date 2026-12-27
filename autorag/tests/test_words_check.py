"""The one check of a question's words for a way that reads BY MEANING (`language.unused_words` with `meant`)."""

from __future__ import annotations

import types
import unittest

from autorag.engine import ask_back, language
from autorag.engine.config import get_engine_setting, get_message

_NAMES = ("total sales", "number of orders")


def _check(question: str, **kw: object) -> language.Leftovers:
    kw.setdefault("meant", ())
    return language.unused_words(question, names=kw.pop("names", _NAMES), **kw)


class ReadingByMeaningTests(unittest.TestCase):
    def test_my_and_mine_are_not_harmless_and_our_may_be_read(self) -> None:  # "our customers" narrows nothing (PM 27 Dec)
        for question, word in (("Show my total sales", "my"), ("Which total sales are mine?", "mine")):
            self.assertEqual(language.unused_words(question, names=_NAMES).words, (word,), question)
            self.assertEqual(_check(question, meant=(word,)).words, (word,), question)
        self.assertFalse(_check("What is our total sales?", meant=("our",)).words)

    def test_a_condition_word_is_never_explained_by_meaning(self) -> None:
        for word in ("late", "paid", "open", "excluding", "only", "not", "without", "approved", "between", "this"):
            question = f"What is total sales {word}?"
            self.assertEqual(_check(question, meant=(word,), also=(word,), documents=True).words, (word,), question)

    def test_a_condition_word_inside_a_name_or_a_value_is_used(self) -> None:
        self.assertFalse(_check("What is total open amount?", names=("total open amount",)))
        self.assertFalse(_check("Show number of orders Not Paid", names=("number of orders", "Not Paid")))

    def test_a_word_understood_by_meaning_counts_and_another_stays(self) -> None:
        self.assertFalse(_check("What is total revenue?", names=("total",), meant=("revenue",)))
        self.assertEqual(_check("What is total revenue abroad?", names=("total",), meant=("revenue",)).words, ("abroad",))

    def test_two_questions_in_one_are_seen(self) -> None:
        for question in ("What is total sales and what is the number of orders?",
                         "What is total sales? How many number of orders?",
                         "Show total sales, and also show number of orders"):
            out = _check(question)
            self.assertTrue(out.two, question)
            self.assertTrue(out, question)
        for question in ("What is total sales?", "In total, how many number of orders?",
                         "What is total sales and number of orders?", "What is total sales? Please."):
            self.assertFalse(_check(question).two, question)
        self.assertEqual(get_message("MSG-SEM-115"), "Please ask one question at a time.")

    def test_a_corrected_question_passes_the_same_guards(self) -> None:
        out = _check("What is total sales?", as_typed="What is my open totl sales?")
        self.assertEqual(out.words, ("my", "open"))
        out = _check("What is total sales?", as_typed="What is totl sales and what is number of orders?")
        self.assertTrue(out.two)
        self.assertFalse(_check("What is total sales?", as_typed="What is totl sales?"))


class SpellingTests(unittest.TestCase):
    def test_a_condition_word_is_never_guessed_from_or_into(self) -> None:
        reader = types.SimpleNamespace(_set=lambda key: get_engine_setting("answer", key))
        entry = types.SimpleNamespace(words=("total", "paid"), kind="measure")
        other = types.SimpleNamespace(words=("total", "price"), kind="measure")
        vocabulary = types.SimpleNamespace(entries=(entry, other), known={"total", "what", "is"})
        self.assertEqual(ask_back.AskBack._fixes(reader, "What is total pai?", vocabulary), [])  # into "paid"
        self.assertEqual(ask_back.AskBack._fixes(reader, "What is total open?", vocabulary), [])  # from "open"
        self.assertEqual([f.word for f in ask_back.AskBack._fixes(reader, "What is total pric?", vocabulary)], ["price"])


if __name__ == "__main__":
    unittest.main()
