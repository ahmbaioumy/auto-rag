"""Pure tests for grounded condition cleanup and conservative reading order.

Every fact supplied here is a typed input to the new helper. The helper's public
constructors are the producers used by an eventual caller in confirm_way.py.
"""
from __future__ import annotations

import unittest

from autorag.engine.condition_basis import (
    BasisKind,
    Condition,
    Evidence,
    PeriodEndpoint,
    ReadingFacts,
    clean_unbased_conditions,
    condition_basis,
    period_endpoint_basis,
)
from autorag.engine.reading_order import (
    CountMeaning,
    ConditionDescription,
    Reading,
    ReadingDecision,
    choose_first,
)


def located(text: str, start: int, end: int, target: str) -> Evidence:
    return Evidence.question_words(text, start, end, target)


class ConditionBasisTests(unittest.TestCase):
    def test_question_words_bind_to_their_named_condition(self) -> None:
        text = "count calls for team Cedar in year 2024"
        evidence = located(text, 16, 27, "team_id")
        item = Condition("team_id", "=", "Cedar", evidence=evidence)
        basis = condition_basis(item)
        self.assertEqual(basis.kind, BasisKind.QUESTION)
        self.assertEqual(basis.words, "team Cedar")
        self.assertEqual(basis.place, (12, 22))

    def test_unrelated_number_does_not_ground_a_status_condition(self) -> None:
        text = "count calls in year 2024"
        evidence = located(text, 20, 24, "year")
        item = Condition("call_status", "=", "closed", evidence=evidence)
        self.assertEqual(condition_basis(item).kind, BasisKind.NONE)

    def test_target_mismatch_is_none_even_when_words_are_located(self) -> None:
        text = "show parcels from district North"
        evidence = located(text, 18, 32, "district_id")
        item = Condition("parcel_state", "=", "delivered", evidence=evidence)
        self.assertEqual(condition_basis(item).kind, BasisKind.NONE)

    def test_confirmed_chat_context_is_a_basis(self) -> None:
        evidence = Evidence.confirmed_context("the user confirmed active only", "course_status")
        item = Condition("course_status", "=", "active", evidence=evidence)
        basis = condition_basis(item)
        self.assertEqual((basis.kind, basis.target), (BasisKind.CONTEXT, "course_status"))

    def test_approved_business_definition_is_a_basis(self) -> None:
        evidence = Evidence.approved_definition("open means not closed", "repair_state", "repair-open")
        item = Condition("repair_state", "!=", "closed", evidence=evidence)
        basis = condition_basis(item)
        self.assertEqual((basis.kind, basis.reference), (BasisKind.DEFINITION, "repair-open"))

    def test_missing_evidence_is_none(self) -> None:
        item = Condition("parcel_zone", "=", "West")
        self.assertEqual(condition_basis(item).kind, BasisKind.NONE)

    def test_period_start_and_end_each_need_own_evidence(self) -> None:
        text = "calls between March 3 and March 9"
        start = PeriodEndpoint("start", "2024-03-03", located(text, 14, 21, "period.start"))
        end = PeriodEndpoint("end", "2024-03-09", located(text, 27, 34, "period.end"))
        self.assertEqual(period_endpoint_basis(start).kind, BasisKind.QUESTION)
        self.assertEqual(period_endpoint_basis(end).kind, BasisKind.QUESTION)
        self.assertEqual(period_endpoint_basis(PeriodEndpoint("end", "2024-03-09")).kind, BasisKind.NONE)

    def test_year_context_does_not_bind_to_another_question_period(self) -> None:
        question = "count repairs by technician"
        previous = Evidence.confirmed_context("prior question used 2022", "period.year")
        reading = ReadingFacts(question, periods=(PeriodEndpoint("year", "2022", previous),))
        self.assertEqual(period_endpoint_basis(reading.periods[0]).kind, BasisKind.CONTEXT)

    def test_cleanup_drops_only_none_conditions_when_all_said_conditions_remain(self) -> None:
        text = "calls for team Cedar"
        team = Condition("team_id", "=", "Cedar", evidence=located(text, 10, 20, "team_id"))
        invented = Condition("call_status", "=", "closed")
        facts = ReadingFacts(text, conditions=(team, invented))
        result = clean_unbased_conditions(facts)
        self.assertTrue(result.cleaned)
        self.assertEqual(result.facts.conditions, (team,))
        self.assertEqual(result.removed, (invented,))

    def test_cleanup_preserves_every_condition_with_a_basis(self) -> None:
        text = "parcels for district North"
        district = Condition("district_id", "=", "North", evidence=located(text, 12, 26, "district_id"))
        facts = ReadingFacts(text, conditions=(district,))
        result = clean_unbased_conditions(facts)
        self.assertTrue(result.cleaned)
        self.assertEqual(result.facts.conditions, (district,))
        self.assertFalse(result.removed)

    def test_cleanup_marks_protected_negative_condition_unresolved(self) -> None:
        text = "courses without inactive status"
        negated = Condition("course_status", "!=", "inactive", protected_words=("without",))
        result = clean_unbased_conditions(ReadingFacts(text, conditions=(negated,)))
        self.assertFalse(result.cleaned)
        self.assertIn("without", result.reason)
        self.assertEqual(result.facts.conditions, (negated,))

    def test_only_is_never_lost_by_cleaning(self) -> None:
        item = Condition("repair_state", "=", "ready", protected_words=("only",))
        result = clean_unbased_conditions(ReadingFacts("only ready repairs", conditions=(item,)))
        self.assertFalse(result.cleaned)
        self.assertEqual(result.facts.conditions, (item,))

    def test_not_and_free_of_are_preserved(self) -> None:
        for word in ("not", "free of"):
            with self.subTest(word=word):
                item = Condition("parcel_flag", "=", "hazmat", protected_words=(word,))
                result = clean_unbased_conditions(ReadingFacts(word + " hazmat parcels", conditions=(item,)))
                self.assertFalse(result.cleaned)
                self.assertIn(word, result.reason)

    def test_period_endpoint_without_basis_prevents_cleaning(self) -> None:
        item = Condition("call_status", "=", "open")
        facts = ReadingFacts("calls", conditions=(item,), periods=(PeriodEndpoint("end", "2024-12-31"),))
        result = clean_unbased_conditions(facts)
        self.assertFalse(result.cleaned)
        self.assertIn("period end", result.reason)

    def test_conditions_are_immutable_records(self) -> None:
        item = Condition("repair_kind", "=", "boiler")
        with self.assertRaises((AttributeError, TypeError)):
            item.value = "roof"  # type: ignore[misc]


class ReadingOrderTests(unittest.TestCase):
    @staticmethod
    def reading(name: str, *, contradicts: tuple[str, ...] = (), unbased: tuple[str, ...] = (),
                target: str = "entity", grain: str = "entity", measure: str = "count", link: tuple[str, ...] = (),
                date: str = "", groups: tuple[str, ...] = (),
                count_meaning: CountMeaning = CountMeaning.OTHER, quantity_confirmed: bool = False) -> Reading:
        conditions = tuple(ConditionDescription(item, "=", "unspecified", False) for item in unbased)
        return Reading(name, target, grain, measure, link, date, conditions, groups, contradicts, unbased,
                       count_meaning, quantity_confirmed)

    def test_drop_contradiction_before_considering_condition_cleanup(self) -> None:
        stated = self.reading("stated", contradicts=("question requires distinct parcels",), unbased=("region",))
        plausible = self.reading("plausible")
        result = choose_first((stated, plausible))
        self.assertEqual(result.first, plausible)
        self.assertEqual(result.reason, "The other reading contradicts a stated requirement.")

    def test_prefer_same_reading_without_unbased_condition(self) -> None:
        clean = self.reading("clean")
        restricted = self.reading("restricted", unbased=("status",))
        result = choose_first((restricted, clean))
        self.assertEqual(result.first, clean)
        self.assertIn("only by removing", result.reason)

    def test_tie_returns_no_first(self) -> None:
        one = self.reading("one", target="calls", grain="row")
        two = self.reading("two", target="calls", grain="row")
        result = choose_first((one, two))
        self.assertIsNone(result.first)
        self.assertEqual(result.decision, ReadingDecision.TIE)
        self.assertTrue(result.reason)

    def test_how_many_call_entities_prefers_distinct_entities_above_events(self) -> None:
        entities = self.reading("different customers", target="customers", grain="entity", link=("call.customer",),
                                count_meaning=CountMeaning.ENTITY_ABOVE_ROWS)
        events = self.reading("call rows", target="calls", grain="row", link=("call",),
                              count_meaning=CountMeaning.TABLE_ROW)
        self.assertEqual(choose_first((events, entities), wording="how many customers did calls reach",
                                      requested_count_meaning=CountMeaning.ENTITY_ABOVE_ROWS).first, entities)

    def test_how_many_parcels_that_are_rows_prefers_rows(self) -> None:
        rows = self.reading("parcel rows", target="parcels", grain="row", link=("parcel",),
                            count_meaning=CountMeaning.TABLE_ROW)
        entities = self.reading("parcel identities", target="parcel_id", grain="entity",
                                count_meaning=CountMeaning.ENTITY_ABOVE_ROWS)
        self.assertEqual(choose_first((entities, rows), wording="how many parcel rows arrived",
                                      requested_count_meaning=CountMeaning.TABLE_ROW).first, rows)

    def test_quantity_meaning_prefers_approved_quantity_measure(self) -> None:
        pieces = self.reading("pieces", target="parcels", grain="quantity", measure="confirmed_quantity",
                              count_meaning=CountMeaning.CONFIRMED_QUANTITY, quantity_confirmed=True)
        distinct = self.reading("parcel identities", target="parcel_id", grain="entity",
                                count_meaning=CountMeaning.ENTITY_ABOVE_ROWS)
        self.assertEqual(choose_first((distinct, pieces), wording="how many pieces",
                                      requested_count_meaning=CountMeaning.CONFIRMED_QUANTITY).first, pieces)

    def test_order_lines_are_not_silently_ranked_as_orders(self) -> None:
        orders = self.reading("orders", target="order", grain="entity")
        lines = self.reading("order lines", target="order_line", grain="row")
        self.assertIsNone(choose_first((orders, lines)).first)

    def test_customers_are_not_silently_ranked_as_items(self) -> None:
        customers = self.reading("customers", target="customer", grain="entity")
        items = self.reading("items", target="item", grain="entity")
        self.assertIsNone(choose_first((customers, items)).first)

    def test_inherited_year_is_not_dropped_as_unbased_when_context_confirms_it(self) -> None:
        inherited = self.reading("year 2022", date="2022", unbased=())
        all_years = self.reading("all years", date="")
        result = choose_first((all_years, inherited), confirmed_context=("period.year=2022",))
        self.assertIsNone(result.first)
        self.assertEqual(result.decision, ReadingDecision.TIE)

    def test_confirmed_context_blocks_removal_of_matching_condition(self) -> None:
        plain = self.reading("all repairs")
        constrained = self.reading("ready repairs", unbased=("repair_state",))
        result = choose_first((plain, constrained), confirmed_context=("repair_state=ready",))
        self.assertIsNone(result.first)
        self.assertEqual(result.decision, ReadingDecision.TIE)

    def test_date_difference_without_context_is_not_a_license_to_drop_period(self) -> None:
        dated = self.reading("year 2024", date="2024")
        undated = self.reading("all years", date="")
        self.assertIsNone(choose_first((dated, undated)).first)

    def test_measure_or_link_difference_is_not_just_condition_removal(self) -> None:
        repairs = self.reading("repair count", target="repair", measure="count")
        hours = self.reading("hours", target="repair", measure="sum_hours")
        self.assertIsNone(choose_first((repairs, hours)).first)

    def test_group_difference_is_not_just_condition_removal(self) -> None:
        grouped = self.reading("courses by campus", groups=("campus",))
        total = self.reading("all courses")
        self.assertIsNone(choose_first((grouped, total)).first)

    def test_explanation_is_present_for_every_decision(self) -> None:
        examples = (
            (self.reading("a"),),
            (self.reading("a"), self.reading("b")),
            (self.reading("a", contradicts=("required thing",)), self.reading("b")),
            (self.reading("a", unbased=("status",)), self.reading("b")),
        )
        for readings in examples:
            with self.subTest(count=len(readings)):
                self.assertTrue(choose_first(readings).reason)


if __name__ == "__main__":
    unittest.main()
