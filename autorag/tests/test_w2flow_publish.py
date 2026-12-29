"""Stored publish-state and request-boundary checks for the FLOW lane."""

from pathlib import Path

from autorag.engine.publish_state import PublishState


def test_new_publish_state_is_closed_and_reopens_only_the_named_step(tmp_path: Path) -> None:
    state = PublishState(tmp_path / "publish-state.json")
    assert not state.is_open()
    assert not state.publish({"ai_tested": True})
    assert state.snapshot()["reason"]
    assert state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                          "update_succeeded": True, "user_with_rights": True})
    assert state.is_open()
    assert state.snapshot()["published_at"]
    state.reopen("UI-PUBLISH-STEP-4")
    assert state.is_open()
    assert state.snapshot()["reopen_step"] == "UI-PUBLISH-STEP-4"
    assert not state.step_passed("step_4a")


def test_each_publish_prerequisite_has_its_own_missing_reason(tmp_path: Path) -> None:
    reasons = {"ai_tested": "UI-PUBLISH-NEEDS-AI_TESTED",
               "data_built_read": "UI-PUBLISH-NEEDS-DATA_BUILT_READ",
               "step_4a": "UI-PUBLISH-NEEDS-STEP_4A",
               "update_succeeded": "UI-PUBLISH-NEEDS-UPDATE_SUCCEEDED",
               "user_with_rights": "UI-PUBLISH-NEEDS-USER_WITH_RIGHTS"}
    for missing, expected_reason in reasons.items():
        state = PublishState(tmp_path / (missing + ".json"))
        facts = {key: True for key in reasons}
        facts[missing] = False
        assert not state.publish(facts)
        assert state.snapshot()["reason"] == expected_reason


def test_publish_state_survives_restart_and_corrupt_state_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "publish-state.json"
    state = PublishState(path)
    state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                   "update_succeeded": True, "user_with_rights": True})
    assert PublishState(path).is_open()
    path.write_text("{bad", encoding="utf-8")
    assert not PublishState(path).is_open()


def test_step_check_remains_valid_across_data_only_refresh(tmp_path: Path) -> None:
    state = PublishState(tmp_path / "publish-state.json")
    state.record_step("step_4a", True)
    assert state.step_passed("step_4a")


def test_unbuilt_source_replacement_blocks_publish_without_closing_last_good_app(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    state = PublishState(tmp_path / "publish-state.json", initial_open=True)
    state.record_step("step_4a", True)
    source = SimpleNamespace(pending_source_change=True)
    ready = {"ai_tested": True, "data_built_read": True, "step_4a": True,
             "update_succeeded": True, "user_with_rights": True}
    app = create_app(Config(), Auth(), Sessions(), Answers(), sources=source,
                     publish_state=state, publish_readiness=lambda: ready)
    assert app.state.publish_readiness()["data_built_read"] is False
    assert state.is_open()
    source.pending_source_change = False
    assert app.state.publish_readiness()["data_built_read"] is True


def test_published_user_can_still_ask_after_data_generation_changes(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    auth, sessions, answers = Auth(), Sessions(), Answers()
    state = PublishState(tmp_path / "publish-state.json")
    state.record_step("step_4a", True)
    assert state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                          "update_succeeded": True, "user_with_rights": True})
    state.record_step("data_generation", True, "new generation")
    app = create_app(Config(), auth, sessions, answers, publish_state=state)
    app.state.bound_port = 8000
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), follow_redirects=False)
    headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
    client.get("/login", headers=headers)
    client.post("/login", data={"username": "alice", "password": "correct password",
                                "csrf_token": client.cookies["csrf"]}, headers=headers)
    response = client.post("/ask", data={"csrf_token": client.cookies["csrf"], "question": "a figure"}, headers=headers)
    assert response.status_code == 200 and "<script>" not in response.text
    assert answers.principal_ids == ["alice"]


def test_already_open_publish_reports_missing_step_and_write_failure_stays_closed(tmp_path: Path) -> None:
    state = PublishState(tmp_path / "publish-state.json", initial_open=True)
    assert state.publish({"ai_tested": True})
    assert state.snapshot()["reason"] == "UI-PUBLISH-NEEDS-DATA_BUILT_READ"
    assert state.snapshot()["reopen_step"] == "UI-PUBLISH-NEEDS-DATA_BUILT_READ"
    assert state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                          "update_succeeded": True, "user_with_rights": True})
    assert not state.snapshot()["reason"]
    assert state.is_open()
    closed = PublishState(tmp_path / "other-publish-state.json")
    closed._write = lambda: (_ for _ in ()).throw(OSError("disk full"))
    assert not closed.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                               "update_succeeded": True, "user_with_rights": True})
    assert not closed.is_open()
    opened = PublishState(tmp_path / "third-publish-state.json", initial_open=True)
    opened._write = lambda: (_ for _ in ()).throw(OSError("disk full"))
    assert not opened.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                               "update_succeeded": True, "user_with_rights": True})
    assert opened.is_open()


def test_server_checks_publish_state_for_chat_own_history_and_files(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    auth, sessions, answers = Auth(), Sessions(), Answers()
    state = PublishState(tmp_path / "publish-state.json")
    app = create_app(Config(), auth, sessions, answers, publish_state=state)
    app.state.bound_port = 8000
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), follow_redirects=False)
    headers = {"Host": "127.0.0.1:8000"}
    for path in ("/chat", "/wording", "/words", "/files"):
        assert client.get(path, headers=headers).status_code == 503
    client.cookies.set("session", "old-session")
    assert client.get("/chat", headers=headers).status_code == 503
    client.cookies.clear()
    second = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
    second.cookies.set("session", "second-user")
    assert second.get("/chat", headers=headers).status_code == 503
    assert client.get("/admin/users", headers=headers).status_code != 503
    assert client.get("/admin/publish/state", headers=headers).status_code != 503
    assert client.get("/login", headers=headers).status_code == 200
    assert client.get("/password-change", headers=headers).status_code != 503
    assert client.post("/logout", headers=headers).status_code != 503
    state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                   "update_succeeded": True, "user_with_rights": True})
    assert client.get("/chat", headers=headers).status_code != 503


def test_admin_can_open_chat_before_publish(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    auth, sessions = Auth(), Sessions()
    auth.is_admin = lambda _principal: True
    state = PublishState(tmp_path / "publish-state.json")
    app = create_app(Config(), auth, sessions, Answers(), publish_state=state)
    app.state.bound_port = 8000
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), follow_redirects=False)
    client.cookies.set("session", "valid-token-admin")
    assert client.get("/chat", headers={"Host": "127.0.0.1:8000"}).status_code != 503


def test_own_number_exception_logs_only_kind_and_returns_reason(tmp_path: Path) -> None:
    import unittest
    from fastapi.testclient import TestClient
    from unittest.mock import Mock
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app

    auth, sessions, answers = Auth(), Sessions(), Answers()
    auth.is_admin = lambda _principal: True
    answers.ask = Mock(side_effect=ValueError("private number and question"))
    state = PublishState(tmp_path / "publish-state.json")
    app = create_app(Config(), auth, sessions, answers, publish_state=state)
    app.state.bound_port = 8000
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), follow_redirects=False)
    headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
    client.get("/login", headers=headers)
    client.post("/login", data={"username": "alice", "password": "correct password",
                                "csrf_token": client.cookies["csrf"]}, headers=headers)
    with unittest.TestCase().assertLogs("autorag.ui.server", level="ERROR") as captured:
        response = client.post("/admin/publish/own-number", data={"csrf_token": client.cookies["csrf"],
                                  "question": "private question", "known_number": "987654321.0123", "unit": "items"},
                               headers=headers)
    assert response.status_code == 200 and response.json()["reason"] == "ValueError"
    assert "ValueError" in response.json()["message"]
    assert "ValueError" in captured.output[0]
    assert "987654321.0123" not in captured.output[0] and "private question" not in captured.output[0]


def test_a_busy_knowledge_store_gives_a_calm_sentence_and_no_error_page() -> None:
    from autorag.engine.knowledge_store import StoreRefusedError
    from autorag.tests.test_web_ui import Answers, Auth, Config, Sessions
    from autorag.ui.server import create_app
    from fastapi.testclient import TestClient

    app = create_app(Config(), Auth(), Sessions(), Answers(), lambda: {})

    @app.get("/admin/busy-probe")
    async def busy_probe() -> None:
        raise StoreRefusedError("MSG-KNW-39")

    reply = TestClient(app, base_url="http://127.0.0.1").get("/admin/busy-probe")
    assert reply.status_code == 503 and "error-card" not in reply.text and 'href="/admin/busy-probe"' in reply.text



def test_walk_judges_each_depot_by_its_own_figure_and_a_refusal_by_its_sentence() -> None:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "web"))
    import walk2

    text = "Depot 1: 1,200\nDepot 2: 900"
    assert walk2.shows_group(text, 1, "Depot A", 1200) and walk2.shows_group(text, 2, "Depot B", 900)
    assert not walk2.shows_group(text, 1, "Depot A", 900)
    assert walk2.refused_without_naming("What is total staff cost? No right.", ("No right.",))
    assert not walk2.refused_without_naming("cost_amount: No right.", ("No right.",))
    assert not walk2.refused_without_naming("Answer 5", ("No right.",))
