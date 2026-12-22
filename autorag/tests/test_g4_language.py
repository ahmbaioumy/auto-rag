"""G4: the one English language file loader, and the unexplained-word check. Test data is built here, not read from the kit."""

from __future__ import annotations

import copy
import unittest

from autorag.engine import language as lang
from autorag.engine.config import ConfigError

_RAW = {
    "version": 1,
    "latest_words": ["latest", "now"],
    "grouping_words": ["by", "per", "each"],
    "grouping_exceptions": ["cent"],
    "filler_words": ["what", "is", "the", "for"],
    "document_words": ["guide"],
    "magnitude_words": ["k"],
    "number_words": {
        "units": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                  "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"],
        "tens": ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
        "scales": ["hundred", "thousand"],
        "ambiguous": ["half", "dozen"],
    },
}


class LoaderTests(unittest.TestCase):
    def test_a_well_formed_file_builds(self) -> None:
        built = lang.parse(_RAW)
        self.assertEqual((built.version, built.units[0], built.tens[0], built.scales), (1, "zero", "twenty", ("hundred", "thousand")))

    def test_a_malformed_file_fails_closed(self) -> None:
        def broken(**more: object) -> dict:
            raw = copy.deepcopy(_RAW)
            raw.update(more)
            return raw

        for bad in (None, [], broken(version="1"), broken(filler_words=[]), broken(latest_words="now"), broken(grouping_words=[1]),
                    broken(number_words={}), broken(number_words={**_RAW["number_words"], "scales": ["thousand", "hundred"]}),
                    broken(number_words={**_RAW["number_words"], "units": ["one", "zero"]})):
            with self.assertRaises(ConfigError):
                lang.parse(bad)
        missing = copy.deepcopy(_RAW)
        del missing["document_words"]
        with self.assertRaises(ConfigError):
            lang.parse(missing)

    def test_latest_and_breakdown_words(self) -> None:
        built = lang.parse(_RAW)
        self.assertTrue(built.asks_for_latest("What is AHT now?"))
        self.assertFalse(built.asks_for_latest("What is AHT nowhere"))
        self.assertTrue(built.asks_for_breakdown("AHT per agent"))
        self.assertTrue(built.asks_for_breakdown("AHT BY team"))
        self.assertFalse(built.asks_for_breakdown("QA score per cent"))
        self.assertFalse(built.asks_for_breakdown("What is AHT?"))


class UnexplainedWordTests(unittest.TestCase):
    def left(self, question: str, **more: object) -> list[str]:
        args: dict = dict(phrases=("AHT", "service level", "Tier1"), words=("what", "is", "the", "for", "and"))
        args.update(more)
        return lang.unexplained_words(question, **args)

    def test_known_phrases_and_fillers_are_explained_in_any_case(self) -> None:
        self.assertEqual(self.left("What is the aht for TIER1?"), [])
        self.assertEqual(self.left("what is SERVICE LEVEL"), [])

    def test_a_leftover_word_is_named_whatever_its_case(self) -> None:
        self.assertEqual(self.left("What is AHT for billing?"), ["billing"])
        self.assertEqual(self.left("What is AHT for BILLING and Sales?"), ["BILLING", "Sales"])

    def test_a_phrase_must_match_whole_words(self) -> None:
        self.assertEqual(self.left("What is AHTs?"), ["AHTs"])

    def test_numbers_and_dates_are_not_words_here(self) -> None:
        self.assertEqual(self.left("What is AHT on 2026-12-02 for 5?"), ["on"])

    def test_the_explained_callable_and_possessive(self) -> None:
        self.assertEqual(self.left("What is AHT in December", explained=lambda t: t.casefold() == "december"), ["in"])
        self.assertEqual(self.left("What\u2019s AHT?", words=("what", "is")), [])


if __name__ == "__main__":
    unittest.main()
