"""FLOW checks use confirmed layer entries and the ordinary answer service."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

from autorag.engine.flow_checks import FlowChecks
from autorag.ui.server import step_states
from autorag.ui.setup_pages import connection_result
from autorag.engine.publish_state import PublishState


class Service:
    def engine_setting(self, _section: str, key: str) -> int:
        return {"benchmark_question_count": 3}[key]

    def get_message(self, key: str, **values: object) -> str:
        return {"UI-FLOW-QUESTION": "What is {measure}?", "UI-FLOW-TABLE-QUESTION": "How many rows are in {table}?",
                "UI-FLOW-CONNECTION-WORKS": "The connection works.", "UI-FLOW-READER-AI": "The AI read this question.",
                "UI-FLOW-READER-APP": "The app read this question directly."}.get(
            key, key).format(**values)


def _figure(displayed: str, unit: str = "items") -> SimpleNamespace:
    return SimpleNamespace(label="confirmed measure", displayed=displayed, unit=unit)


def _three_confirmed():
    return [("sales", [{"proposal": SimpleNamespace(name=f"measure {index}", column=f"m{index}"), "choice": "sum"}
                       for index in range(3)])]


def _checks(tmp_path, answer: object, *, tables=None, table_sizes=()):
    proposal = SimpleNamespace(name="confirmed measure", column="measure")
    knowledge = Mock()
    knowledge.columns.return_value = {"tables": tables if tables is not None else [("sales", [{"proposal": proposal, "choice": "sum"}])],
                                      "table_sizes": table_sizes, "protected": [], "pack_dropped": False}
    answers = Mock()
    answers.ask.side_effect = lambda *_args, **_kwargs: answer
    model = Mock()
    model.snapshot.return_value = {"selected": {"source": "local", "model_file": "chosen.gguf"}}
    model.test_choice.return_value = True
    state = PublishState(tmp_path / "publish.json")
    return FlowChecks(Service(), answers, lambda: knowledge, state, model), answers, state


def test_three_layer_questions_require_ai_and_calculator_checked_answers(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("12"),),
                             source_lines=(SimpleNamespace(read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, state = _checks(tmp_path, answer, tables=_three_confirmed())
    result = checks.benchmark("admin")
    assert result["ok"] and result["message_id"] == "UI-FLOW-CONNECTION-WORKS"
    assert answers.ask.call_count == 3
    assert all(call.args[2].startswith("What is ") for call in answers.ask.call_args_list)
    assert state.step_passed("step_4a")
    assert result["ai_tested"] and result["questions"][0]["reader"] == "The AI read this question."
    assert result["questions"][0]["checked_figures"] == ({"name": "measure 0", "value": "12", "unit": "items"},)


def test_benchmark_refusal_does_not_claim_that_free_questions_were_understood(tmp_path) -> None:
    answer = SimpleNamespace(message_id="MSG-SEM-09", ai_steps=1, checked_figures=(), source_lines=())
    checks, _answers, state = _checks(tmp_path, answer)
    result = checks.benchmark("admin")
    assert not result["ok"] and result["message_id"] == "MSG-SEM-09"
    assert not state.step_passed("step_4a")


def test_benchmark_requires_real_model_test_even_when_calculator_works(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12"),),
                             source_lines=(SimpleNamespace(read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, state = _checks(tmp_path, answer, tables=_three_confirmed())
    checks.model_service.test_choice.return_value = False
    result = checks.benchmark("admin")
    assert not result["ok"] and result["message_id"] == "UI-FLOW-AI-TEST-FAILED"
    answers.ask.assert_not_called()
    assert not state.step_passed("step_4a")


def test_benchmark_keeps_definition_check_across_data_versions(tmp_path) -> None:
    first = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("12"),),
                            source_lines=(SimpleNamespace(read_at="read version"),),
                            handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    second = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("13"),),
                             source_lines=(SimpleNamespace(read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=2)))
    checks, answers, state = _checks(tmp_path, first, tables=_three_confirmed())
    answers.ask.side_effect = [first, first, second]
    result = checks.benchmark("admin")
    assert result["ok"] and state.step_passed("step_4a")


def test_own_number_stays_local_and_compares_at_the_answer_display_precision(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("12.50"),),
                             source_lines=(SimpleNamespace(measure="confirmed measure", filters="region west",
                                                           period="current month", read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, answer)
    result = checks.own_number("admin", "What is confirmed measure?", Decimal("12.504"), "items")
    assert result["status"] == "same"
    assert result["expected"] == "12.50" and result["calculated"] == "12.50"
    assert result["reading"][0]["measure"] == "confirmed measure"
    assert result["reading"][0]["filters"] == "region west"
    assert result["reading"][0]["period"] == "current month"
    assert result["reading"][0]["data_version"] == "1"
    assert Decimal("12.504") not in answers.ask.call_args.args
    assert Decimal("12.504") not in answers.ask.call_args.kwargs.values()
    assert "12.504" not in str(answers.ask.call_args)


def test_own_number_can_choose_an_app_offered_reading_without_learning(tmp_path) -> None:
    offered = SimpleNamespace(message_id="MSG-ASK-BACK", choices=(
        SimpleNamespace(value="Use the current month"), SimpleNamespace(value="Use the previous month")),
        checked_figures=(), source_lines=())
    final = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12.50"),),
                            source_lines=(SimpleNamespace(measure="confirmed measure", filters="all",
                                                          period="current month", read_at="read version"),),
                            handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, final)
    answers.ask.side_effect = [offered, final]
    first = checks.own_number("admin", "How many?", Decimal("12.5"), "")
    assert first["status"] == "choose_reading"
    assert first["choices"] == ("Use the current month", "Use the previous month")
    result = checks.own_number("admin", "How many?", Decimal("12.5"), "", reading_question="Use the current month")
    assert result["status"] == "same" and result["unit"] == result["calculated_unit"] == "items"
    assert all(call.args[1] == "" for call in answers.ask.call_args_list)
    assert all(call.kwargs["learn"] is False for call in answers.ask.call_args_list)
    assert answers.ask.call_args_list[-1].args[2] == "Use the current month"


def test_own_number_asks_the_apps_own_reading_when_the_ai_statement_can_not_be_calculated(tmp_path) -> None:
    refused = SimpleNamespace(message_id="CONFIRM-UNSUPPORTED", choices=(), checked_figures=(), source_lines=())
    own = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12.50"),),
                          source_lines=(SimpleNamespace(measure="confirmed measure", filters="all",
                                                        period="current month", read_at="read version"),),
                          handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, own)
    answers.ask.side_effect = [refused, own]
    result = checks.own_number("admin", "How many?", Decimal("12.5"), "")
    assert result["status"] == "same"
    assert answers.ask.call_args_list[-1].kwargs == {"learn": False, "without_ai": True}


def test_three_questions_do_not_create_conversation_or_learn_from_offered_readings(tmp_path) -> None:
    direct = SimpleNamespace(message_id="MSG-ASK-BACK", ai_steps=0,
                             choices=(SimpleNamespace(value="Read the current month"),), checked_figures=(), source_lines=())
    final = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12"),),
                            source_lines=(SimpleNamespace(read_at="read version"),),
                            handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, final, tables=_three_confirmed())
    answers.ask.side_effect = [direct, final, final, final, final, final]
    result = checks.benchmark("admin")
    assert result["ok"]
    assert all(call.args[1] == "" for call in answers.ask.call_args_list)
    assert all(call.kwargs["learn"] is False for call in answers.ask.call_args_list)
    assert result["questions"][0]["reading_question"] == "Read the current month"


def test_own_number_refuses_blank_unreadable_and_multiple_figures_with_next_action(tmp_path) -> None:
    checks, answers, _state = _checks(tmp_path, object())
    blank = checks.own_number("admin", "How many?", "", "")
    unreadable = checks.own_number("admin", "How many?", "not a number", "")
    assert blank["message_id"] == unreadable["message_id"] == "UI-FLOW-NUMBER-ENTER"
    answers.ask.assert_not_called()
    many = SimpleNamespace(message_id=None, checked_figures=(_figure("2"), _figure("3")),
                           source_lines=(SimpleNamespace(read_at="read"),),
                           handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, many)
    result = checks.own_number("admin", "How many?", "5", "items")
    assert result["message_id"] == "UI-FLOW-NUMBER-ONE-FIGURE"
    assert answers.ask.call_args.kwargs["learn"] is False


def test_direct_answer_is_valid_and_rare_number_is_not_written(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12.50"),),
                             source_lines=(SimpleNamespace(measure="confirmed measure", filters="all", period="year",
                                                           read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, state = _checks(tmp_path, answer)
    rare = Decimal("987654321.0123")
    result = checks.own_number("admin", "How many confirmed measures?", rare, "items")
    assert result["status"] == "different" and result["reader"] == "The app read this question directly."
    assert str(rare) not in str(answers.ask.call_args)
    assert str(rare) not in state.path.read_text(encoding="utf-8")
    blocked = checks.own_number("admin", f"How many, compared with {rare}?", rare, "items")
    assert blocked["message_id"] == "UI-FLOW-OWN-NUMBER-QUESTION-ONLY"
    assert answers.ask.call_count == 1


def test_no_open_table_or_confirmed_measure_returns_the_actual_reason(tmp_path) -> None:
    checks, answers, state = _checks(tmp_path, object(), tables=[], table_sizes=())
    result = checks.benchmark("admin")
    assert not result["ok"] and result["message_id"] == "UI-FLOW-NO-OPEN-TABLES"
    answers.ask.assert_not_called()
    assert not state.step_passed("step_4a")


def test_partial_confirmations_use_largest_open_tables_and_follow_app_reading(tmp_path) -> None:
    measure = SimpleNamespace(name="one figure", column="one")
    small, large = SimpleNamespace(name="Small", column="id"), SimpleNamespace(name="Large", column="id")
    tables = [("figure_table", [{"proposal": measure, "choice": "sum"}]),
              ("small_table", [{"proposal": small, "choice": ""}]),
              ("large_table", [{"proposal": large, "choice": ""}])]
    direct = SimpleNamespace(message_id="MSG-ASK-BACK", ai_steps=0, choices=(SimpleNamespace(value="How many Large?"),),
                             checked_figures=(), source_lines=())
    final = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("4"),),
                            source_lines=(SimpleNamespace(read_at="read version"),),
                            handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, answers, _state = _checks(tmp_path, final, tables=tables,
                                     table_sizes=(("small_table", 2), ("large_table", 20)))
    answers.ask.side_effect = [final, direct, final, final]
    result = checks.benchmark("admin")
    assert result["ok"] and result["questions"][0]["reader"] == "The app read this question directly."
    assert result["questions"][1]["followed_reading"]
    assert result["questions"][1]["reader"] == "The app read this question directly."
    assert result["questions"][1]["reading_reader"] == "The app read this question directly."
    assert answers.ask.call_args_list[1].args[2] == "How many rows are in large_table?"
    assert answers.ask.call_args_list[2].args[2] == "How many Large?"
    assert checks.model_service.test_choice.call_count == 1


def test_own_number_difference_returns_the_difference_and_reading(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("12.50"),),
                             source_lines=(SimpleNamespace(measure="confirmed measure", filters="all", period="year",
                                                           read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=2)))
    checks, _answers, _state = _checks(tmp_path, answer)
    result = checks.own_number("admin", "What is confirmed measure?", Decimal("13"), "items")
    assert result["status"] == "different"
    assert result["difference"] == "0.50"
    assert result["reading"][0]["read_at"] == "read version"
    assert result["reading"][0]["data_version"] == "2"


def test_no_own_number_reports_connected_without_comparing(tmp_path) -> None:
    checks, answers, state = _checks(tmp_path, object())
    state.record_step("step_4a", True)
    result = checks.own_number("admin", "What is confirmed measure?", None, "items")
    assert result["status"] == "not_checked"
    answers.ask.assert_not_called()


def test_only_figure_decisions_are_asked_as_measures(tmp_path) -> None:
    def column(name, choice):
        return {"proposal": SimpleNamespace(name=name, column=name), "choice": choice}
    answer = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("4"),),
                             source_lines=(SimpleNamespace(read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    tables = [("stock", [column("depot id", "use"), column("remark", "hidden"), column("units", "last")]),
              ("depot", [column("opened", "use")])]
    checks, answers, _state = _checks(tmp_path, answer, tables=tables, table_sizes=(("depot", 12), ("stock", 900)))
    assert checks.benchmark("admin")["ok"]
    assert [call.args[2] for call in answers.ask.call_args_list] == ["What is units?", "How many rows are in depot?"]


def test_no_rights_result_leads_to_users_and_rights() -> None:
    from autorag.ui.setup_pages import connection_result
    html = connection_result(Service(), {"status": "no_rights", "message_id": "UI-FLOW-OWN-NO-RIGHTS"})
    assert 'class="button-link" href="/admin/users#my-account"' in html


def test_the_loaded_model_is_tested_and_no_second_copy_is_started(tmp_path) -> None:
    answer = SimpleNamespace(message_id=None, ai_steps=1, checked_figures=(_figure("12"),),
                             source_lines=(SimpleNamespace(read_at="read version"),),
                             handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    checks, _answers, _state = _checks(tmp_path, answer, tables=_three_confirmed())
    checks.model_service.test_running.return_value = True
    assert checks.benchmark("admin")["ok"]
    checks.model_service.test_choice.assert_not_called()


def test_every_question_is_shown_with_the_apps_own_reason(tmp_path) -> None:
    good = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("12"),),
                           source_lines=(SimpleNamespace(read_at="read version"),),
                           handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    bad = SimpleNamespace(message_id="PLAN-SAY-NOT-FOUND", message="Nothing in the data is called that.",
                          text="", choices=(), ai_steps=0, checked_figures=(), source_lines=())
    checks, answers, state = _checks(tmp_path, good, tables=_three_confirmed())
    answers.ask.side_effect = [good, bad, good]
    result = checks.benchmark("admin")
    assert not result["ok"] and result["message_id"] == "PLAN-SAY-NOT-FOUND" and not state.step_passed("step_4a")
    assert [reading["ok"] for reading in result["questions"]] == [True, False, True]
    assert result["questions"][1]["answer"] == "Nothing in the data is called that."
    shown = connection_result(Service(), result)
    assert shown.count("<li>") == 3 and "Nothing in the data is called that." in shown and 'href="/admin/data"' in shown


def test_the_update_step_is_open_while_the_check_before_it_is_not_done() -> None:
    states = {state["step"]: state["state"] for state in step_states({
        "ai": {"done": True}, "data": {"done": True}, "build": {"done": True}, "check": {"done": False},
        "updates": {"done": True, "free": True}, "publish": {"done": False}})}
    assert states["check"] == "open" and states["updates"] == "done" and states["publish"] == "locked"


def test_a_question_the_app_can_not_calculate_is_replaced_by_another(tmp_path) -> None:
    good = SimpleNamespace(message_id=None, ai_steps=0, checked_figures=(_figure("4"),),
                           source_lines=(SimpleNamespace(read_at="read version"),),
                           handoff=SimpleNamespace(pin=SimpleNamespace(generation=1)))
    refused = SimpleNamespace(message_id="CAT-REFUSE-OPERATION", message="no sum for this column", ai_steps=0,
                              choices=(), checked_figures=(), source_lines=(), text="")
    checks, answers, state = _checks(tmp_path, good, tables=_three_confirmed(), table_sizes=(("depot", 12),))
    answers.ask.side_effect = [refused, good, good, good]
    result = checks.benchmark("admin")
    assert result["ok"] and len(result["questions"]) == 3 and state.step_passed("step_4a")
    assert answers.ask.call_args_list[-1].args[2] == "How many rows are in depot?"
    answers.ask.side_effect = [refused, good, good, refused]
    assert not checks.benchmark("admin")["ok"] and not state.step_passed("step_4a")
