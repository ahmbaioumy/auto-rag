"""G4: the one English language file loader, and the unexplained-word check. Test data is built here, not read from the kit."""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from autorag.engine import language as lang
from autorag.engine.config import ConfigError

_RAW = {
    "version": 1,
    "latest_words": ["latest", "now"],
    "grouping_words": ["by", "per", "each"],
    "grouping_exceptions": ["cent"],
    "filler_words": ["what", "is", "the", "for"],
    "filler_signs": ["?", ","],
    "document_words": ["guide"],
    "magnitude_words": ["k"],
    "months": ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
               "december"],
    "months_capitalised_only": ["may"],
    "month_abbreviations": ["jan"],
    "day_ordinal_suffixes": ["st", "nd", "rd", "th"],
    "quarter_words": {"1": ["q1", "first quarter", "1st quarter"], "2": ["q2", "second quarter", "2nd quarter"],
                      "3": ["q3", "third quarter", "3rd quarter"], "4": ["q4", "fourth quarter", "4th quarter"]},
    "weekdays": ["monday"],
    "relative_words": ["today"],
    "relative_prefixes": ["last"],
    "relative_units": ["month"],
    "time_units": {"seconds": ["s", "second"], "minutes": ["min"]},
    "currencies": {"usd": ["$", "usd"], "eur": ["\u20ac", "eur"]},
    "range_words": {"between": ["and"], "from": ["to"]},
    "meaning_question_words": {"what does": ["mean"]},
    "measure_reference_words": ["for"],
    "definition_words": ["definition", "define", "meaning", "means"],
    "all_scope_words": ["overall"],
    "alternative_words": ["or"],
    "why_question_words": ["why"], "running_total_words": ["so far"],
    "count_nouns": ["ticket", "contact"],  # fix4: "contact" was missing, so the "per answered contact" case could never hold
    "qualifier_words": ["for"],
    "article_words": ["the"],
    "percent_words": ["percent"],
    "joiner_words": ["and"],
    "assignment_words": ["to"],
    "describing_words": ["of"],
    "english_words": ["the", "is"],
    "foreign_words": ["le", "est"],
    "foreign_marks": ["\u00bf"],
    "refusal_words": {"max_shown": 2, "max_length": 5, "cut_mark": "~"},
    "number_words": {
        "units": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                  "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"],
        "tens": ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
        "scales": ["hundred", "thousand"],
        "ambiguous": ["half", "dozen"],
    },
}


class LoaderTests(unittest.TestCase):
    def test_the_real_kit_file_loads_and_is_not_empty(self) -> None:
        built = lang.load()
        self.assertEqual((built.months[0], built.months[-1], built.units[0], built.scales), ("january", "december", "zero", ("hundred", "thousand")))
        for name in ("latest_words", "grouping_words", "filler_words", "document_words", "relative_words", "english_words",
                     "foreign_words", "count_nouns", "ambiguous"):
            self.assertTrue(getattr(built, name), name)
        self.assertEqual(built.time_unit_of["mins"], "minutes")
        self.assertEqual(built.currency_of["\u20ac"], "eur")
        self.assertIn("on", built.filler_words)  # a bare "on" in the file would have been read as a truth value

    def test_a_missing_file_stops_with_the_catalogue_message_never_an_empty_list(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            with self.assertRaises(ConfigError) as caught:
                lang.load(str(Path(folder) / "language.en.yaml"))
            self.assertIn("language", str(caught.exception))
            broken = Path(folder) / "broken.yaml"
            broken.write_text("- just\n- a list\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                lang.load(str(broken))
            half = Path(folder) / "half.yaml"
            half.write_text("version: 1\nlatest_words: []\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                lang.load(str(half))

    def test_show_words_limits_masks_cuts_and_escapes(self) -> None:
        built = lang.parse(_RAW)
        mask = lambda text: text.replace("secret", "***")  # noqa: E731
        self.assertEqual(built.show_words(["a", "b"], mask), "a, b")
        self.assertEqual(built.show_words(["a", "b", "c"], mask), "a, b~")  # at most max_shown, then the cut mark
        self.assertEqual(built.show_words(["abcdefgh"], mask), "abcde~")  # cut to max_length
        self.assertEqual(built.show_words(["<b>x"], mask), "bx")  # markup characters dropped, never written as &lt;
        self.assertEqual(built.show_words(["se\x00cret"], mask), "***")  # control characters dropped, then masked

    def test_a_well_formed_file_builds(self) -> None:
        built = lang.parse(_RAW)
        self.assertEqual((built.version, built.units[0], built.tens[0], built.scales), (1, "zero", "twenty", ("hundred", "thousand")))

    def test_a_malformed_file_fails_closed(self) -> None:
        def broken(**more: object) -> dict:
            raw = copy.deepcopy(_RAW)
            raw.update(more)
            return raw

        for bad in (None, [], broken(version="1"), broken(version=True), broken(months=["march"]), broken(refusal_words={}),
                    broken(refusal_words={"max_shown": 0, "max_length": 5, "cut_mark": "~"}), broken(time_units={}), broken(filler_words=[]), broken(latest_words="now"), broken(grouping_words=[1]),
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

    def test_count_noun_exception_does_not_hide_dimension_breakdowns(self) -> None:
        built = lang.parse(_RAW)
        for question in ("AHT by team contacts", "AHT per queue call"):
            self.assertTrue(built.asks_for_breakdown(question, ("team", "queue")), question)
        self.assertFalse(built.asks_for_breakdown("cost per answered contact", ("team", "queue")))

    def test_m5_no_made_up_word_form_hides_a_breakdown(self) -> None:
        """fix4 M5: only the configured forms count. "contacts" is not a configured count noun (the file lists "contact"), so "per
        answered contacts" is a breakdown (fail closed); fix3 cut a trailing "s" and called it no breakdown."""
        built = lang.parse(_RAW)
        self.assertTrue(built.asks_for_breakdown("cost per answered contacts", ("team", "queue")))
        self.assertFalse(built.asks_for_breakdown("cost per answered contact", ("team", "queue")))

    def test_number_word_lists_follow_the_g1_config_value(self) -> None:
        """fix4 M7: the expected list length is owned by g1_config: with another configured length the same file is refused, and a
        list of that length is accepted (a length derived from the list itself, or written in code, could not do this)."""
        from unittest import mock
        counts = {"unit_word_count": 21, "tens_word_count": 8}
        with mock.patch.object(lang, "get_engine_setting", side_effect=lambda section, key: counts[key]):
            with self.assertRaises(ConfigError):
                lang.parse(copy.deepcopy(_RAW))  # 20 unit words, 21 configured
            longer = copy.deepcopy(_RAW)
            longer["number_words"]["units"].insert(1, "extra")
            self.assertEqual(len(lang.parse(longer).units), 21)

    def test_number_word_lists_must_match_configured_counts(self) -> None:
        for key in ("units", "tens"):
            for change in (-1, 1):
                raw = copy.deepcopy(_RAW)
                words = raw["number_words"][key]
                raw["number_words"][key] = words[:-1] if change < 0 else [*words, "extra"]
                with self.assertRaises(ConfigError, msg=f"{key} list length change {change}"):
                    lang.parse(raw)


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


class RestRuleTests(unittest.TestCase):
    """fix4 M2+M4: one rest rule for every class; consumption is by position, never by erasing text."""

    def rest(self, text: str) -> lang.Leftovers:
        return lang.rest_of(text, words=("what", "is", "for", "the"), signs=("?", ","))

    def test_every_class_is_left_over(self) -> None:
        cases = {
            "what is twenty?": ("words", "twenty"), "what is two weeks": ("words", "two"), "what is 9am?": ("words", "9am"),
            "what is 9:00?": ("numbers", "9"), "what is 90%?": ("numbers", "90"), "what is %": ("signs", "%"),
            "what is 2025-2026": ("numbers", "2025-2026"), "what is 01/12/2026": ("signs", "/"), "what is\u200b": ("signs", "\u200b"),
            "what is the \uff05": ("signs", "\uff05"),
        }
        for text, (kind, item) in cases.items():
            self.assertIn(item, getattr(self.rest(text), kind), text)
        self.assertFalse(self.rest("What is the, for?"))  # filler words and filler signs only

    def test_phrases_are_consumed_by_position_once_each(self) -> None:
        text = "concurrency 1 and concurrency 2"
        spans = lang.phrase_spans(text, ("concurrency",))
        self.assertEqual(spans, [(0, 11), (18, 29)])  # two occurrences, two spans
        self.assertEqual(lang.blank(text, spans[:1]), " " * 11 + " 1 and concurrency 2")  # positions never move
        self.assertEqual(lang.phrase_spans("Team 2026 Team", ("Team 2026", "Team")), [(0, 9), (10, 14)])  # longest first, no overlap

    def test_no_meaning_word_is_a_filler_in_the_kit_file(self) -> None:
        """The words that change the meaning are never fillers (top PM ruling M2); fix3's file had "over" as a filler."""
        built = lang.load()
        for word in ("not", "except", "without", "only", "over", "under", "more", "than", "top", "last", "compared"):
            self.assertNotIn(word, built.filler_words, word)
        self.assertNotIn("%", built.filler_signs)


if __name__ == "__main__":
    unittest.main()
