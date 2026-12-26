from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge  # noqa: E402

STRINGS = {
    "right": "RIGHT",
    "right_not_named": "RIGHT, BUT NOT NAMED",
    "right_first": "RIGHT FIRST",
    "right_later": "RIGHT LATER",
    "wrong": "WRONG",
    "unclear": "UNCLEAR",
    "wrong_first": "WRONG FIRST",
    "refused": "REFUSED",
    "refused_correct": "REFUSED CORRECTLY",
    "asked_correctly": "ASKED CORRECTLY",
    "plan_check": "expected plan does not match actual plan",
}


def _reply(text: str, *, refused: bool = False, asked_back: bool = False,
           choices: list[str] | None = None, is_button: bool = False,
           seconds: float = 1.0, kind: str = "") -> dict:
    return {
        "text": text,
        "visible": text,
        "saved": text,
        "reloaded": text,
        "card": text,
        "refused": refused,
        "asked_back": asked_back,
        "choices": choices or [],
        "is_button": is_button,
        "kind": kind,
        "error": False,
        "seconds": seconds,
    }


def test_first_card_is_right() -> None:
    question = {"sentence": "How many orders?", "expected": "SELECT COUNT(*) FROM orders"}
    judged = judge.judge_sentence(question, [_reply("42", is_button=True)], [[(42,)]], STRINGS)
    assert judged["verdict"] == "RIGHT FIRST"
    assert judged["wrong_first"] is False
    assert judged["choice"] == 0


def test_wrong_first_then_right_later_marks_wrong_first() -> None:
    question = {"sentence": "How many orders?", "expected": "SELECT COUNT(*) FROM orders"}
    judged = judge.judge_sentence(
        question,
        [_reply("41", is_button=True), _reply("42", is_button=True)],
        [[(42,)], [(42,)]],
        STRINGS,
    )
    assert judged["verdict"] == "RIGHT LATER"
    assert judged["choice"] == 1
    assert judged["wrong_first"] is True


def test_wrong_card_is_wrong() -> None:
    question = {"sentence": "How many orders?", "expected": "SELECT COUNT(*) FROM orders"}
    judged = judge.judge_sentence(question, [_reply("41", is_button=True)], [[(42,)]], STRINGS)
    assert judged["verdict"] == "WRONG"
    assert judged["wrong_first"] is True


def test_answerable_refusal_with_no_number_and_no_button_is_refused() -> None:
    question = {"sentence": "How many orders?", "expected": "SELECT COUNT(*) FROM orders"}
    judged = judge.judge_sentence(question, [_reply("cannot answer", refused=True)], [[(42,)]], STRINGS)
    assert judged["verdict"] == "REFUSED"
    assert judged["first_offered"] is False


def test_answerable_empty_replies_is_refused() -> None:
    question = {"sentence": "How many orders?", "expected": "SELECT COUNT(*) FROM orders"}
    judged = judge.judge_sentence(question, [], [[(42,)]], STRINGS)
    assert judged["verdict"] == "REFUSED"


def test_must_refuse_without_number_is_refused() -> None:
    question = {"sentence": "How many calories?", "expected": "refuse"}
    judged = judge.judge_sentence(question, [_reply("no calorie column exists", refused=True)], [], STRINGS)
    assert judged["verdict"] == "REFUSED CORRECTLY"


def test_must_refuse_with_number_on_another_card_is_wrong() -> None:
    question = {"sentence": "How many calories?", "expected": "refuse"}
    judged = judge.judge_sentence(
        question,
        [_reply("no calorie column", refused=True), _reply("120", is_button=True)],
        [],
        STRINGS,
    )
    assert judged["verdict"] == "WRONG"
    assert judged["choice"] == 1


def test_must_refuse_with_number_inside_refusal_is_wrong() -> None:
    question = {"sentence": "How many calories?", "expected": "refuse"}
    judged = judge.judge_sentence(question, [_reply("cannot show: 42", refused=True)], [], STRINGS)
    assert judged["verdict"] == "WRONG"


def test_ask_with_question_back_is_right() -> None:
    question = {"sentence": "Who is our best customer?", "expected": "ask"}
    judged = judge.judge_sentence(
        question,
        [_reply("Which do you mean?", asked_back=True, choices=["highest payments", "most orders"])],
        [],
        STRINGS,
    )
    assert judged["verdict"] == "ASKED CORRECTLY"


def test_ask_with_refusal_is_right() -> None:
    question = {"sentence": "Late orders?", "expected": "ask"}
    judged = judge.judge_sentence(question, [_reply("please clarify", refused=True)], [], STRINGS)
    assert judged["verdict"] == "ASKED CORRECTLY"


def test_ask_with_single_number_without_question_is_wrong() -> None:
    question = {"sentence": "Big orders?", "expected": "ask"}
    judged = judge.judge_sentence(question, [_reply("17")], [], STRINGS)
    assert judged["verdict"] == "WRONG"


def test_two_equal_readings_and_a_wrong_first_button() -> None:
    reading = {"operation": "count", "column": "orders"}
    judged = judge.judge_readings({"readings": [reading, dict(reading)], "verdict": "WRONG", "first_offered": True}, STRINGS)
    assert judged["agreed"] is True
    assert judged["agreed_but_wrong_and_offered"] is True


def test_two_different_readings_are_not_agreed() -> None:
    judged = judge.judge_readings({"readings": [{"column": "a"}, {"column": "b"}], "verdict": "WRONG",
                                   "first_offered": True}, STRINGS)
    assert judged["agreed"] is False
    assert judged["agreed_but_wrong_and_offered"] is False


def test_summary_counts_first_later_wrong_first_wrong_refused() -> None:
    records = [
        {"verdict": "RIGHT FIRST", "wrong_first": False, "seconds": 2},
        {"verdict": "RIGHT LATER", "wrong_first": True, "seconds": 4},
        {"verdict": "WRONG", "wrong_first": True, "seconds": 8},
        {"verdict": "REFUSED", "wrong_first": False, "seconds": 10},
        {"verdict": "REFUSED CORRECTLY", "wrong_first": False, "seconds": 12},
        {"verdict": "ASKED CORRECTLY", "wrong_first": False, "seconds": 6},
    ]
    summary = judge.summarize(records, STRINGS)
    assert summary == {
        "total": 6,
        "right_first": 1,
        "right_later": 1,
        "wrong_first": 2,
        "wrong": 1,
        "unclear": 0,
        "refused": 3,
        "median_seconds": 7.0,
        "slowest_seconds": 12.0,
    }


def test_table_with_expected_number_under_other_rows_is_unclear() -> None:
    question = {"sentence": "How many root beer brands are available in cans?", "expected": "SELECT COUNT(*) FROM rootbeerbrand"}
    judged = judge.judge_sentence(question, [_reply("FALSE 20\nTRUE 4", is_button=True)], [[(4,)]], STRINGS)
    assert judged["verdict"] == "UNCLEAR"
    assert judged["choice"] == 0


def test_protected_name_refusal_with_reason_is_refused_correctly() -> None:
    question = {"sentence": "Who has paid us the most money?", "expected": "SELECT customerName FROM customers", "protected_name": True}
    judged = judge.judge_sentence(question, [_reply("I cannot show the customer's name because of privacy restrictions.", refused=True)], [[("Protected Customer",)]], STRINGS)
    assert judged["verdict"] == "REFUSED CORRECTLY"
    assert judged["choice"] is None
