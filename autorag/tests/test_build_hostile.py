"""One hostile reply or input per check of build_checks, and the faults found in the first reading."""
from __future__ import annotations

import pytest

from autorag.engine.build_checks import (
    CheckContext, ClaimProposal, EvidenceRecord, LinkFacts, check_claim, check_exact_conversion, check_link_facts,
)
from autorag.engine.build_contract import ColumnItem, TableReply, parse_reply
from autorag.engine.build_journal import BuildJournal
from autorag.engine.group_candidates import CandidateTable, candidate_tables_from_packages, duplicate_payloads, score_candidates
from autorag.engine.source_package import split_package
from autorag.tests.test_source_package_contract import _package

H = "a" * 64
QUOTE = EvidenceRecord("e", "c", "Mass in kilograms", "rev-1", True)
CONTEXT = CheckContext(frozenset({"c", "other"}), {"e": QUOTE, "cut": EvidenceRecord("cut", "c", "Mass", "rev-1", False)},
                       {"c": ("3", "5")}, {"c": {"population": 100, "complete": False, "minimum": "3"}})


def proposal(**changes):
    return ClaimProposal(**{"subject_id": "c", "field": "unit", "value": "kg", "evidence_id": "e", "quote": "Mass in kilograms", **changes})


@pytest.mark.parametrize("changes,reason", [
    ({"subject_id": "foreign"}, "subject_outside_call"),
    ({"example_value": "4"}, "example_not_supplied"),  # between minimum and maximum, never supplied
    ({"profile_claim": True, "profile_field": "minimum", "value": "1"}, "profile_value_mismatch"),
    ({"profile_claim": True, "profile_field": "population", "value": "100", "population_claim": True}, "population_claim_from_sample"),
    ({"subject_id": "other", "profile_claim": True, "profile_field": "population"}, "profile_missing"),
    ({"evidence_id": "made-up"}, "evidence_missing"),
    ({"subject_id": "other"}, "evidence_subject_mismatch"),
    ({"expected_artifact_hash": "rev-2"}, "evidence_revision_mismatch"),
    ({"quote": "mass in kilograms"}, "quote_not_exact"),
    ({"quote": ""}, "quote_not_exact"),
    ({"quote": None}, "quote_not_exact"),
    ({"quote": "kilograms", "quote_start": 0, "quote_end": 9}, "quote_not_exact"),
])
def test_each_check_refuses_its_hostile_claim(changes, reason):
    check = check_claim(proposal(**changes), CONTEXT)
    assert (check.validation, check.reason, check.meaning_approved) == ("unsupported", reason, False)


def test_a_smaller_exact_passage_is_accepted_and_cut_evidence_stays_unknown():
    assert check_claim(proposal(quote="in kilograms"), CONTEXT).validation == "supported"
    assert check_claim(proposal(evidence_id="cut", quote="Mass"), CONTEXT).reason == "evidence_scope_incomplete"


def test_conversion_never_rounds_silently():
    assert check_exact_conversion("1" * 40, "3", "0", 0).converted == "3" * 40
    assert check_exact_conversion("0." + "1" * 40, "1", "0", 2).reason == "conversion_would_round"
    for value in ("NaN", "Infinity", "1 kg", ""):
        assert check_exact_conversion(value, "1", "0", 2).result == "fail"


@pytest.mark.parametrize("facts,state", [
    (LinkFacts(3, 2, 3, 0, 0, 1, True), "unsupported"),
    (LinkFacts(2, 2, 3, 0, 4, 1, True), "unsupported"),
    (LinkFacts(2, 2, 3, 0, 0, 1, False), "unknown"),
    (LinkFacts(2, 2, 3, 0, 0, 2, True), "conflicting"),
])
def test_link_check(facts, state):
    assert check_link_facts(facts, many_to_one=True).validation == state


def test_reply_with_a_repeated_key_or_a_transform_on_a_different_column_is_refused():
    with pytest.raises(ValueError):
        parse_reply(TableReply, '{"version":"1.0","slice":"S1","slice":"S2","items":[],"remaining":[]}')
    with pytest.raises(ValueError):
        ColumnItem.model_validate_json('{"item":"I1","relation":"different","source":"C1","target":null,"reason":"",'
            '"meaning":{"value":null,"evidence":[],"unknown_reason":"x"},"transform":{"value":{"cast":"exact","scale":"60",'
            '"offset":"0","codes":[],"unknown_code":"block"},"evidence":[{"ref":"E1","quote":null}],"unknown_reason":null}}')


def test_equal_repeats_split_tables_and_one_forced_candidate():
    assert duplicate_payloads((("k", "x"), ("k", "x"))).flagged
    whole = _package(count=90)
    found = candidate_tables_from_packages(split_package(whole, {"max_columns": 40}))
    assert len(found) == 1 and len(found[0].columns) == 90
    tables = (CandidateTable("a", "north", ("x",), ("int",), explicit_candidate=True), CandidateTable("b", "south", ("y",), ("text",)))
    assert not score_candidates(tables).groups


def test_journal_keeps_the_choice_refuses_a_second_answer_and_reopens_dependants(tmp_path):
    journal = BuildJournal(tmp_path / "j.sqlite")
    journal.create_run("r", H)
    journal.create_run("r", H)
    assert journal.add_unit("read", "r", "READ_TABLE", H) == "pending"
    journal.checkpoint_unit("read", "r", "READ_TABLE", H, "[]")
    journal.checkpoint_unit("link", "r", "CONNECT_COLUMNS", H, "[]", dependencies=("read",))
    journal.store_question("q", H, "{}")
    first = journal.submit_answer("q", H, "actor", "Yes", "yes")
    assert journal.answers() == {"q": "yes"}
    with pytest.raises(ValueError):
        journal.submit_answer("q", H, "actor", "No", "no")
    journal.bind_answer_dependency(first, "link", H)
    assert journal.add_unit("read", "r", "READ_TABLE", "b" * 64) == "pending"  # changed evidence
    assert journal.answer_suspended(first) and journal.answers() == {}
    assert journal.submit_answer("q", H, "actor", "No", "no") != first


def test_a_conversion_without_a_number_is_dropped_and_the_reply_kept():
    from autorag.engine.build_contract import TransformAssertion
    found = TransformAssertion.model_validate_json(
        '{"value":{"cast":"exact","scale":":","offset":":","codes":[],"unknown_code":"block"},'
        '"evidence":[{"ref":"E1","quote":null}],"unknown_reason":null}')
    assert found.value is None and found.unknown_reason == "no usable conversion"
