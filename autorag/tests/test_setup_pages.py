from types import SimpleNamespace

from autorag.ui.setup_pages import connection_result, publish_status


class Messages:
    def get_message(self, key, **values):
        text = {"UI-FLOW-CHOOSE-READING": "Which one do you mean?",
                "UI-FLOW-RESULT-MEASURE": "Measure: {value}",
                "UI-FLOW-RESULT-YOUR": "Your number: {value} {unit}",
                "UI-FLOW-RESULT-APP": "The app's number: {value} {unit}",
                "UI-FLOW-RESULT-DIFFERENCE": "Difference: {value}",
                "UI-FLOW-RESULT-READING": "How it was read",
                "UI-FLOW-RESULT-FILTERS": "Filter: {value}",
                "UI-FLOW-RESULT-PERIOD": "Period: {value}",
                "UI-FLOW-RESULT-VERSION": "Data version: {value}",
                "UI-FLOW-CHANGE-MEANING": "Change the meaning on Confirm data.",
                "UI-PUBLISH-OPENED-AT": "Published at {at}.",
                "UI-PUBLISH-OPENED-DETAIL": "Published since {at}. {users} users have rights to the data."}.get(key, key)
        return text.format(**values) if "{" in text else text


def test_connection_result_names_direct_and_ai_readings_without_claiming_free_questions() -> None:
    result = {"ok": True, "message_id": "UI-FLOW-CONNECTION-WORKS", "questions": [
        {"question": "How many sales?", "reading_question": "How many this month?", "reader": "UI-FLOW-READER-APP",
         "reading_reader": "UI-FLOW-READER-APP", "checked_figures": ({"value": "12", "unit": "items"},)}]}
    shown = connection_result(Messages(), result)
    assert "UI-FLOW-CONNECTION-WORKS" in shown
    assert "UI-FLOW-READER-APP" in shown and "12 items" in shown and "sales" in shown
    assert "How many this month?" in shown


def test_publish_status_lists_each_missing_prerequisite_once_and_disables_publish() -> None:
    steps = []
    facts = {"ai_tested": False, "data_built_read": False, "step_4a": False,
             "update_succeeded": False, "user_with_rights": False}
    shown = publish_status(Messages(), facts, steps, csrf="csrf-value")
    assert shown.count("UI-PUBLISH-NEEDS-DATA_BUILT_READ") == 1
    assert shown.count("UI-PUBLISH-NEEDS-AI_TESTED") == 1
    assert shown.count("UI-PUBLISH-NEEDS-STEP_4A") == 1
    assert shown.count("UI-PUBLISH-NEEDS-UPDATE_SUCCEEDED") == 1
    assert shown.count("UI-PUBLISH-NEEDS-USER_WITH_RIGHTS") == 1
    assert 'action="/admin/publish"' in shown and "disabled" in shown
    assert 'name="csrf_token" value="csrf-value"' in shown
    assert 'href="/admin/model"' in shown and 'href="/admin/data"' in shown
    assert 'href="/admin/setup/check"' in shown and 'href="/admin/update"' in shown
    assert 'href="/admin/users"' in shown and 'href="/admin/setup/publish"' not in shown


def test_offered_readings_are_escaped_before_rendering() -> None:
    result = {"status": "choose_reading", "choices": ("<script>no</script>",)}
    shown = connection_result(Messages(), result)
    assert "&lt;script&gt;no&lt;/script&gt;" in shown
    assert "<script>" not in shown


def test_own_number_reading_choice_keeps_the_private_comparison_on_the_admin_form() -> None:
    result = {"status": "choose_reading", "message_id": "UI-FLOW-CALC-NOT-CHECKED",
              "choices": ("Current month",)}
    shown = connection_result(Messages(), result,
                              {"question": "How many?", "known_number": "987654321", "unit": ""}, "csrf-value")
    assert 'name="known_number" value="987654321"' in shown
    assert 'name="reading_question" value="Current month"' in shown
    assert 'name="csrf_token" value="csrf-value"' in shown


def test_own_number_without_table_rights_explains_the_gap_and_links_to_own_account() -> None:
    shown = connection_result(Messages(), {"status": "no_rights", "message_id": "UI-FLOW-OWN-NO-RIGHTS"})
    assert "UI-FLOW-OWN-NO-RIGHTS" in shown
    assert 'href="/admin/users#my-account"' in shown
    assert "action=\"/admin/setup/own-number\"" not in shown


def test_results_name_each_number_and_reading_part_once() -> None:
    result = {"status": "different", "message_id": "UI-FLOW-NUMBER-DIFFERENT", "reader": "UI-FLOW-READER-APP",
              "expected": "12", "calculated": "11", "difference": "1", "unit": "items",
              "calculated_unit": "items", "reading": [{"measure": "Invoices", "filters": "Canada",
              "period": "year", "data_version": "generation", "read_at": "now"}]}
    shown = connection_result(Messages(), result)
    for key in ("Your number: 12 items", "The app&#x27;s number: 11 items", "Difference: 1",
                "How it was read", "Measure: Invoices", "Filter: Canada", "Period: year", "Data version: generation"):
        assert key in shown
    assert 'href="/admin/data"' in shown and "Change the meaning on Confirm data." in shown
    assert shown.count("UI-FLOW-READER-APP") == 1
    assert shown.count("UI-FLOW-NUMBER-DIFFERENT") == 1


def test_ambiguous_reading_uses_plain_choice_prompt_and_safe_single_number_reasons() -> None:
    chosen = connection_result(Messages(), {"status": "choose_reading", "message_id": "UI-FLOW-CHOOSE-READING",
                                             "choices": ("Current month",)})
    assert "Which one do you mean?" in chosen and "UI-FLOW-CALC-NOT-CHECKED" not in chosen
    for reason in ("UI-FLOW-NUMBER-ENTER", "UI-FLOW-NUMBER-ONE-FIGURE"):
        shown = connection_result(Messages(), {"message_id": reason})
        assert reason in shown


def test_pages_use_real_server_for_admin_and_deny_signed_in_user_and_do_not_add_chat(tmp_path) -> None:
    from fastapi.testclient import TestClient
    from unittest.mock import Mock
    from autorag.engine.publish_state import PublishState
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    auth, sessions = Auth(), Sessions()
    auth.admin = True
    missing_facts = {"ai_tested": False, "data_built_read": False, "step_4a": False,
                     "update_succeeded": False, "user_with_rights": False}
    app = create_app(Config(), auth, sessions, Answers(), publish_state=PublishState(tmp_path / "publish.json"),
                     publish_readiness=lambda: missing_facts)
    app.state.bound_port = 8000
    app.state.publish_readiness = lambda: missing_facts
    app.state.flow_checks = SimpleNamespace(
        benchmark=lambda _admin: {"ok": True, "message_id": "UI-FLOW-CONNECTION-WORKS", "questions": [
            {"question": "How many?", "reading_question": "How many?", "reader": "UI-FLOW-READER-APP",
             "reading_reader": "UI-FLOW-READER-APP", "checked_figures": ({"name": "Invoices", "value": "4",
             "unit": "items"},)}]},
        own_number=Mock(side_effect=[{"status": "choose_reading", "message_id": "UI-FLOW-CHOOSE-READING",
                                      "choices": ("Use this period",)},
                                     {"status": "same", "message_id": "UI-FLOW-NUMBER-SAME", "reader": "UI-FLOW-READER-APP",
                                      "expected": "4", "calculated": "4", "difference": "0", "unit": "items",
                                      "calculated_unit": "items", "reading": [{"measure": "Invoices", "filters": "Canada",
                                      "period": "year", "data_version": "generation"}]},
                                     {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ENTER"},
                                     {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ONE-FIGURE"}]))
    admin = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                       client=("127.0.0.1", 50123))
    headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
    admin.get("/login", headers=headers)
    admin.post("/login", data={"username": "alice", "password": "correct password",
                               "csrf_token": admin.cookies["csrf"]}, headers=headers)
    page = admin.get("/admin/setup/check", headers=headers)
    assert page.status_code == 200
    for text in ("Test the connection", "A number you know", "Your question", "The number you know",
                 "Unit (optional)", "Compare", "Run the three questions"):
        assert text in page.text
    for ident in ("setup-question", "known-number", "known-unit"):
        assert f'for="{ident}"' in page.text and f'id="{ident}"' in page.text
    check = admin.post("/admin/setup/check", data={"csrf_token": admin.cookies["csrf"]}, headers=headers)
    assert check.status_code == 200 and "Invoices" in check.text
    offered = admin.post("/admin/setup/own-number", data={"csrf_token": admin.cookies["csrf"],
                          "question": "How many?", "known_number": "4", "unit": "items"}, headers=headers)
    assert offered.status_code == 200 and "Which one do you mean?" in offered.text
    picked = admin.post("/admin/setup/own-number", data={"csrf_token": admin.cookies["csrf"],
                         "question": "How many?", "known_number": "4", "unit": "items",
                         "reading_question": "Use this period"}, headers=headers)
    assert picked.status_code == 200 and "Your number: 4 items" in picked.text
    assert "The app&#x27;s number: 4 items" in picked.text and "Difference: 0" in picked.text
    assert "Filter: Canada" in picked.text and picked.text.count("The app read this question directly.") == 1
    blank = admin.post("/admin/setup/own-number", data={"csrf_token": admin.cookies["csrf"],
                        "question": "How many?", "known_number": "", "unit": ""}, headers=headers)
    assert "Enter a readable number you know" in blank.text
    multiple = admin.post("/admin/setup/own-number", data={"csrf_token": admin.cookies["csrf"],
                           "question": "How many?", "known_number": "4", "unit": ""}, headers=headers)
    assert "Ask a question that returns one checked figure" in multiple.text
    publish = admin.get("/admin/setup/publish", headers=headers)
    assert publish.status_code == 200 and "disabled" in publish.text
    refused = admin.post("/admin/publish", data={"csrf_token": admin.cookies["csrf"]}, headers=headers)
    assert refused.status_code == 409 and not app.state.publish_state.is_open()
    missing_facts.update({"ai_tested": True, "data_built_read": True, "step_4a": True,
                          "update_succeeded": True, "user_with_rights": True})
    opened = admin.post("/admin/publish", data={"csrf_token": admin.cookies["csrf"]}, headers=headers)
    assert opened.status_code == 303 and app.state.publish_state.is_open()
    published = admin.get("/admin/setup/publish", headers=headers)
    assert "Published since " in published.text and 'href="/admin/users"' in published.text
    assert 'action="/admin/publish"' not in published.text
    assert not app.state.history.for_principal("alice")
    user_auth = Auth()
    user_app = create_app(Config(), user_auth, Sessions(), Answers(), publish_state=PublishState(tmp_path / "user-publish.json"))
    user_app.state.bound_port = 8000
    user = TestClient(user_app, base_url="http://127.0.0.1:8000", follow_redirects=False)
    user.get("/login", headers=headers)
    user.post("/login", data={"username": "alice", "password": "correct password", "csrf_token": user.cookies["csrf"]}, headers=headers)
    assert user.get("/admin/setup/check", headers=headers).status_code == 403
    assert user.get("/admin/setup/publish", headers=headers).status_code == 403


def test_real_answer_engine_setup_checks_leave_meanings_pending_and_history_unchanged(tmp_path) -> None:
    import html
    import re
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from autorag.engine.flow_checks import FlowChecks
    from autorag.engine.publish_state import PublishState
    from autorag.tests.test_meanings31 import QUESTION, _Case
    from autorag.tests.test_web_ui import Auth, Config, Sessions
    from autorag.ui.server import create_app

    case = _Case("runTest")
    case.setUp()
    try:
        class LiveAnswers:
            def ask(_self, principal_id, conversation_id, question, *, learn=True):
                return case.engine.answer(question, "ann", conversation_id=conversation_id, learn=learn)

        class Readiness:
            def engine_setting(_self, _section, key):
                return {"benchmark_question_count": 3}[key]

            @staticmethod
            def get_message(key, **values):
                text = {"UI-FLOW-TABLE-QUESTION": "How many rows are in {table}?",
                        "UI-FLOW-READER-AI": "AI read", "UI-FLOW-READER-APP": "App read"}.get(key, key)
                return text.format(**values)

        knowledge = SimpleNamespace(columns=lambda _principal: {"tables": [("invoices", [])],
                                                               "table_sizes": [("invoices", 20)]})
        model = SimpleNamespace(snapshot=lambda: {"selected": {"source": "local", "model_file": "ready.gguf"}},
                                test_choice=lambda **_values: True)
        before = case.store.own("ann")
        state = PublishState(case.world.root / "setup-publish.json")
        api = LiveAnswers()
        checks = FlowChecks(Readiness(), api, lambda: knowledge, state, model)
        auth, sessions = Auth(), Sessions()
        auth.admin = True
        app = create_app(Config(), auth, sessions, api, publish_state=state)
        app.state.bound_port = 8000
        app.state.flow_checks = checks
        headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
        with TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                        client=("127.0.0.1", 50123)) as client:  # admin pages answer this computer only
            client.get("/login", headers=headers)
            client.post("/login", data={"username": "alice", "password": "correct password",
                                        "csrf_token": client.cookies["csrf"]}, headers=headers)
            connection = client.post("/admin/setup/check", data={"csrf_token": client.cookies["csrf"]}, headers=headers)
            assert connection.status_code == 200, connection.text
            offered = client.post("/admin/setup/own-number", data={"csrf_token": client.cookies["csrf"],
                "question": QUESTION, "known_number": "20", "unit": "invoices"}, headers=headers)
            assert "Which one do you mean?" in offered.text
            selected = html.unescape(re.search(r'name="reading_question" value="([^"]+)"', offered.text).group(1))
            result = client.post("/admin/setup/own-number", data={"csrf_token": client.cookies["csrf"],
                "question": QUESTION, "known_number": "20", "unit": "invoices", "reading_question": selected},
                headers=headers)
            assert result.status_code == 200, result.text
        assert case.store.own("ann") == before
        assert not any(not conversation for _principal, conversation in case.way._pending)
        assert app.state.history.for_principal("alice") == []
    finally:
        case.doCleanups()


def test_the_step_menu_reads_the_knowledge_built_after_the_app_started(tmp_path) -> None:
    from unittest.mock import patch
    from autorag.engine.publish_state import PublishState
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    app = create_app(Config(), Auth(), Sessions(), Answers(), publish_state=PublishState(tmp_path / "publish.json"))
    built = object()
    app.state.admin_context.knowledge = built  # as the first Build does
    with patch("autorag.ui.server._step_facts", return_value={}) as facts:
        app.state.admin_context.step_state_provider()
    assert facts.call_args.args[2] is built


def test_published_page_shows_time_and_hides_publish_action() -> None:
    shown = publish_status(Messages(), {"ai_tested": True, "data_built_read": True, "step_4a": True,
                                        "update_succeeded": True, "user_with_rights": True}, [],
                           published=True, published_at="published time", users_with_rights=2)
    assert "Published since published time. 2 users have rights to the data." in shown
    assert 'href="/admin/users"' in shown
    assert 'action="/admin/publish"' not in shown


def test_server_registers_setup_check_and_publish_pages_with_existing_admin_guard(tmp_path) -> None:
    from autorag.engine.publish_state import PublishState
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    app = create_app(Config(), Auth(), Sessions(), Answers(), publish_state=PublishState(tmp_path / "publish.json"))
    paths = {route.path for route in app.routes}
    assert {"/admin/setup/check", "/admin/setup/own-number", "/admin/setup/publish"} <= paths


def test_a_reader_given_as_a_sentence_is_shown_without_a_lookup(caplog):
    from autorag.ui import setup_pages

    class Unknown:
        def get_message(self, key, **_values):
            raise KeyError(key)

    page = setup_pages.connection_result(Unknown(), {"status": "different", "expected": "4",
                                                "reader": "The app read this question directly."})
    assert "The app read this question directly." in page
    assert "key=The app" not in caplog.text
