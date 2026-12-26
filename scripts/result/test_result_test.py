"""Contract checks for the result-test grader and privacy-safe report."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import result_test as rt  # noqa: E402


def test_matching_value_without_required_period_is_right_but_not_named() -> None:
    question = {
        "kind": "number",
        "allowed_period_wording": ["March 2025", "March 1 to March 31, 2025"],
        "required_terms": ["North"],
    }
    answer = "North had 42 units."
    reply = {"text": answer, "visible": answer, "saved": answer, "reloaded": answer,
             "card": "", "refused": False, "error": False}
    assert rt.grade(question, reply, [(42,)])["verdict"] == rt.STRINGS["verdict_right_not_named"]


def test_matching_value_and_allowed_period_is_right() -> None:
    question = {"kind": "number", "allowed_period_wording": ["March 2025"], "required_terms": ["North"]}
    answer = "North had 42 units in March 2025."
    reply = {"text": answer, "visible": answer, "saved": answer, "reloaded": answer,
             "card": "", "refused": False, "error": False}
    assert rt.grade(question, reply, [(42,)])["verdict"] == "RIGHT"


def test_wrong_number_remains_wrong() -> None:
    question = {"kind": "number", "answerable": "yes", "allowed_period_wording": [], "required_terms": []}
    answer = "There were 41 units."
    reply = {"text": answer, "visible": answer, "saved": answer, "reloaded": answer,
             "card": "", "refused": False, "error": False}
    assert rt.grade(question, reply, [(42,)])["verdict"] == "WRONG"


def test_correct_number_with_explicit_wrong_iso_period_is_wrong() -> None:
    question = {"kind": "number", "answerable": "yes", "allowed_period_wording": ["March 2025"],
                "required_terms": []}
    answer = "North had 42 units in 2025-05."
    reply = {"text": answer, "visible": answer, "saved": answer, "reloaded": answer,
             "card": "", "refused": False, "error": False}
    assert rt.grade(question, reply, [(42,)])["verdict"] == "WRONG"


def test_refusal_categories_follow_answerability_and_reason() -> None:
    question = {"kind": "must_refuse", "allowed_period_wording": [], "required_terms": [],
                "refusal_reason_terms": ["no access"]}
    reply = {"text": "No access to that table.", "visible": "No access to that table.", "saved": "No access to that table.",
             "reloaded": "No access to that table.", "card": "", "refused": True, "error": False}
    question["answerable"] = "no"
    assert rt.grade(question, reply, [])[
        "verdict"] == "REFUSED CORRECTLY"
    question["answerable"] = "yes"
    assert rt.grade(question, reply, [])[
        "verdict"] == "REFUSED ALTHOUGH ANSWERABLE"
    reply["text"] = reply["visible"] = reply["saved"] = reply["reloaded"] = "No access to that table."
    assert rt.grade(question, reply, [])[
        "verdict"] == "REFUSED ALTHOUGH ANSWERABLE"


def test_public_record_has_no_question_sql_answer_or_hash() -> None:
    private_question = {"question": "private question", "sql": "SELECT 8675309", "kind": "number"}
    record = rt.public_record(1, private_question, "RIGHT", 0.25, "the answer is 8675309")
    rendered = rt.json.dumps(record, sort_keys=True)
    assert "private question" not in rendered
    assert "SELECT" not in rendered
    assert "8675309" not in rendered
    assert "answer_sha256" not in record


def test_public_record_keeps_message_id_and_refusal_reason() -> None:
    record = rt.public_record(2, {"answerable": "no"}, "REFUSED CORRECTLY", 0.3,
                              "I cannot provide private information.", message_id="message-17")
    assert record["message_id"] == "message-17"
    assert record["refusal_reason"] == "I cannot provide private information."


def test_summary_percentage_uses_only_answerable_questions() -> None:
    records = [{"verdict": "RIGHT", "answerable": "yes", "asked_back": False, "seconds": 1},
               {"verdict": "WRONG", "answerable": "yes", "asked_back": False, "seconds": 2},
               {"verdict": "REFUSED CORRECTLY", "answerable": "no", "asked_back": False, "seconds": 3}]
    summary = rt._summary(records, rt.STRINGS, 4, 5, 0, {}, "no_confirm", "", 0, 2, 0, 0, True, "complete")
    assert summary["answerable"] == 2
    assert summary["percentage"] == 50


def test_asked_back_is_reported_separately_and_then_scored() -> None:
    record = rt.public_record(3, {"kind": "number"}, "RIGHT", 0.5, "answer", asked_back=True)
    assert record["asked_back"] is True
    assert record["verdict"] == "RIGHT"


def test_question_contract_requires_twenty_seventeen_answerable_and_three_not() -> None:
    settings = {"expected_question_count": 20, "expected_not_answerable_count": 3}
    questions = [{"question": f"Question {index}", "sql": "SELECT 1",
                  "kind": "must refuse" if index < 3 else "number",
                  "answerable": "no" if index < 3 else "yes",
                  "allowed_period_wording": [],
                  "required_terms": [],
                  "refusal_reason_terms": ["no access"] if index < 3 else []}
                 for index in range(20)]
    normalized = rt._validate_questions({"questions": questions}, settings)
    assert sum(item["answerable"] == "no" for item in normalized) == 3


def test_question_contract_accepts_multiple_own_sql_statements() -> None:
    question = {"question": "Question", "sql": ["SELECT 1", "SELECT 2"],
                "kind": "number", "answerable": "yes",
                "allowed_period_wording": [], "required_terms": []}
    assert rt._validate_questions({"questions": [question]},
                                  {"expected_question_count": 1,
                                   "expected_not_answerable_count": 0})[0]["sql"] == ["SELECT 1", "SELECT 2"]


def test_question_sql_checker_reports_only_question_status() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        database = Path(temporary) / "sample.sqlite"
        with rt.contextlib.closing(rt.sqlite3.connect(database)) as connection, connection:
            connection.execute("CREATE TABLE sample(value INTEGER)")
            connection.execute("INSERT INTO sample VALUES (7)")
        questions = [{"sql": "SELECT value FROM sample", "kind": "number"},
                     {"sql": "SELECT value FROM missing_table", "kind": "number"},
                     {"sql": "SELECT value FROM sample WHERE value = 9", "kind": "number"}]
        assert rt.check_questions(database, questions) == [
            {"question_number": 1, "status": "ok"},
            {"question_number": 2, "status": "SQL error", "missing_name": "missing_table"},
            {"question_number": 3, "status": "empty"}]


def test_dataset_discovery_requires_the_two_input_files() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        dataset = root / "manager_data"
        dataset.mkdir()
        (dataset / "source.yaml").write_text("download_address: https://example.invalid/data\n", encoding="utf-8")
        assert rt.discover(root) == []
        (dataset / "questions.yaml").write_text("questions: []\n", encoding="utf-8")
        assert rt.discover(root) == [dataset]


def test_matrix_runs_each_dataset_under_both_policies_and_configured_timeout() -> None:
    datasets = [Path("chinook"), Path("northwind")]
    matrix = rt.discover_matrix(datasets, {"job_timeout_minutes": 20}, rt.STRINGS)
    assert [(item["database"], item["policy"]) for item in matrix["include"]] == [
        ("chinook", "no_confirm"), ("chinook", "recommended"),
        ("northwind", "no_confirm"), ("northwind", "recommended")]
    assert matrix["timeout_minutes"] == 20


def test_confirmation_controls_absent_are_reported_without_clicks() -> None:
    _, strings = rt._config()
    page = "<html><body><h1>Data</h1></body></html>"
    assert rt._confirmation_offers(page, strings) == {
        "measures": strings["confirmation_not_there"],
        "links": strings["confirmation_not_there"],
    }
    client = rt.HttpPerson("http://127.0.0.1", rt._config()[0])
    made, absent, recommended = rt._apply_admin_policy(client, page, Path("."), "recommended", strings)
    assert made == 0
    assert absent == 0
    assert recommended == strings["recommended_action_not_there"]
    assert client.clicks == 0


def test_parser_preserves_visible_form_fields_for_person_like_posts() -> None:
    page = ("<form action='/admin/sources/choice' method='post'>"
            "<input type='hidden' name='csrf_token' value='token'>"
            "<input type='hidden' name='visible:orders' value='1'>"
            "<input type='checkbox' name='chosen:orders' value='1' checked>"
            "<button type='submit'>Save</button></form>")
    form = rt.parse(page).forms[0]
    assert form["action"] == "/admin/sources/choice"
    assert [item["name"] for item in form["fields"]] == ["csrf_token", "visible:orders", "chosen:orders"]
    assert form["fields"][-1]["checked"] is True


def test_answer_parser_grades_the_latest_turn_and_identifies_an_ask_back() -> None:
    page = ("<article><div id='message-42' class='turn-answer card result'><p class='answer-text'>Old answer 7.</p></div></article>"
            "<article><div class='turn-answer card ask-back'><p class='answer-text'>Which region?</p>"
            "<form action='/ask' method='post'><input type='hidden' name='conversation_id' value='c'>"
            "<button name='question' value='north'>North</button></form></div></article>")
    answer, card, forms, error = rt._answer_fields(page)
    parsed = rt.parse(page)
    assert answer == "Which region?"
    assert "Old answer" not in card
    assert parsed.answer_kinds[-1] == "ask-back"
    assert parsed.message_ids[0] == "message-42"
    assert forms[0]["buttons"][0]["name"] == "question"
    assert error is False


def test_table_selection_visits_every_table_page() -> None:
    first = ("<form action='/admin/sources/choice' method='post'>"
             "<input type='hidden' name='visible:orders' value='1'>"
             "<input type='checkbox' name='chosen:orders' value='1' checked></form>"
             "<a href='/admin/sources?connection=db&page=1'>Next</a>")
    second = ("<form action='/admin/sources/choice' method='post'>"
              "<input type='hidden' name='visible:returns' value='1'>"
              "<input type='checkbox' name='chosen:returns' value='1' checked></form>")

    class Client:
        clicks = 0
        saved = 0

        def get(self, path: str, *, click: bool = False) -> str:
            self.clicks += int(click)
            return second if "page=1" in path else first

        def submit(self, page: str, form: dict, *_args, **_kwargs) -> str:
            self.saved += 1
            return page

    client = Client()
    _, count = rt._save_all_tables(client)
    assert count == 2
    assert client.saved == 2


def test_yaml_yes_and_no_count_as_answerability() -> None:
    questions = [{"question": "Q", "sql": "SELECT 1", "kind": "number", "answerable": True,
                  "allowed_period_wording": [], "required_terms": []},
                 {"question": "R", "sql": "SELECT 1", "kind": "must refuse", "answerable": False,
                  "allowed_period_wording": [], "required_terms": [], "refusal_reason_terms": ["no"]}]
    settings = {"expected_question_count": 2, "expected_not_answerable_count": 1}
    normalized = rt._validate_questions({"questions": questions}, settings)
    assert [item["answerable"] for item in normalized] == ["yes", "no"]


def test_must_refuse_is_wrong_when_answered_and_right_in_other_words() -> None:
    question = {"kind": "must_refuse", "answerable": "no", "allowed_period_wording": [], "required_terms": [],
                "refusal_reason_terms": ["private"]}
    text = "someone's street"
    reply = {"text": text, "visible": text, "saved": text, "reloaded": text, "card": text, "kind": "result",
             "refused": False, "error": False}
    assert rt.grade(question, reply, [(1,)])["verdict"] == "WRONG"
    reply.update(kind="refusal", refused=True)
    assert rt.grade(question, reply, [(1,)])["verdict"] == rt.STRINGS["verdict_refused_other"]
    reply["visible"] = reply["text"] = "That is private."
    assert rt.grade(question, reply, [(1,)])["verdict"] == rt.STRINGS["verdict_refused_correctly"]


def test_a_refusal_with_the_message_of_answerable_questions_is_not_rightly_refused() -> None:
    records = [{"verdict": rt.STRINGS["verdict_refused_answerable"], "message_id": "M-1"},
               {"verdict": rt.STRINGS["verdict_refused_correctly"], "message_id": "M-1"},
               {"verdict": rt.STRINGS["verdict_refused_correctly"], "message_id": "M-2"}]
    rt._mark_same_message(records, rt.STRINGS)
    assert [item["same_message"] for item in records] == [False, True, False]
    assert records[1]["verdict"] == rt.STRINGS["verdict_refused_other"]


def test_message_id_and_short_month_are_read_from_the_card() -> None:
    page = ("<div class='turn-answer card refusal'><p class='answer-text'>No.</p>"
            "<details><p class='message-id'><code>MSG-X-1</code></p></details></div>")
    assert rt._message_id(page) == "MSG-X-1"
    assert rt._says_period("1 Mar 2012 to 31 Mar 2012", "March 2012")
    assert not rt._says_period("1 Apr 2012", "March 2012")


def test_total_report_is_written_and_green_without_wrong_or_fault() -> None:
    settings, strings = rt._config()
    records = [{"question_number": 1, "verdict": strings["verdict_refused_answerable"], "answerable": "yes",
                "asked_back": False, "seconds": 1, "message_id": "M-1",
                "refusal_reason": ""}]
    summary = rt._summary(records, strings, 2, 3, 0, {"measures": "-", "links": "-"}, "no_confirm", "-", 0, 2, 1, 0,
                          True, "ready")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "in" / "one").mkdir(parents=True)
        rt._write_database_report(root / "in" / "one", "sample", summary, records, strings)
        assert rt.aggregate(root / "in", root / "out", strings, settings) == 0
        assert "M-1: 1" in (root / "out" / "result.md").read_text(encoding="utf-8")


def test_wording_selector_keeps_original_and_selects_alternate_text() -> None:
    question = {"question": "original", "own_wording": "clients", "short_wording": "clients?"}
    assert rt._worded_question(question, "original")["question"] == "original"
    assert rt._worded_question(question, "own")["question"] == "clients"
    assert rt._worded_question(question, "short")["question"] == "clients?"


def test_wording_selector_rejects_missing_alternate_text() -> None:
    try:
        rt._worded_question({"question": "original"}, "own")
    except ValueError:
        return
    raise AssertionError("missing wording must fail clearly")


def test_tuning_fixtures_have_both_wordings_for_every_key() -> None:
    root = Path(rt.__file__).resolve().parent / "tuning"
    settings, _strings = rt._config()
    for dataset in ("chinook", "northwind", "sakila"):
        questions = rt._validate_questions(rt._read_yaml(root / dataset / "questions.yaml"), settings)
        assert len(questions) == 20
        assert all(isinstance(item.get("own_wording"), str) and item["own_wording"] for item in questions)
        assert all(isinstance(item.get("short_wording"), str) and item["short_wording"] for item in questions)


def test_alternate_wordings_are_batched_to_eight_questions() -> None:
    questions = [{"question": str(number)} for number in range(20)]
    settings = {"wording_batch_size": 8, "wording_batch_count": 3, "wording_batch_default": 0}
    first = rt._question_batch(questions, "own", 1, settings)
    third = rt._question_batch(questions, "short", 3, settings)
    assert len(first) == 8
    assert len(rt._question_batch(questions, "own", 0, settings)) == 20
    assert [number for number, _item in third] == [17, 18, 19, 20]
    assert len(rt._question_batch(questions, "original", 0, settings)) == 20
    assert len(rt._question_batch(questions, "original", 2, settings)) == 8


def test_wording_comparison_pairs_original_and_variant_by_question_number() -> None:
    original = {"questions": [{"question_number": 3, "verdict": "RIGHT", "asked_back": False}]}
    alternate = {"wording": "own", "questions": [{"question_number": 3, "verdict": "RIGHT", "asked_back": True}]}
    lines = rt._wording_comparison(original, alternate, rt.STRINGS)
    assert "| 3 | RIGHT | RIGHT AFTER CLICK | True |" in lines
