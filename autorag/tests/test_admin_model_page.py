"""Admin-only model page and guarded connection-test action."""

from __future__ import annotations

import re
import html
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from autorag.engine.ai_path import save_choices, stored_choice
from autorag.engine.config import ConfigService
from autorag.tests.test_app8_admin_users import AdminWorld, _EVIL, _HOST, _PASSWORD, _POST
from autorag.ui.server import create_app


class ModelPageTests(unittest.TestCase):
    def setUp(self):
        self.world = AdminWorld(self)
        self.model = _ModelService()
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, model_service=self.model)
        app.state.bound_port = 8000
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                 client=("127.0.0.1", 50301))

    def sign_in(self, username):
        self.client.get("/login", headers=_HOST)
        return self.client.post("/login", data={"username": username, "password": _PASSWORD,
                                "csrf_token": self.client.cookies["csrf"]}, headers=_POST)

    def test_page_and_action_are_admin_and_same_origin_guarded(self):
        self.assertEqual(self.client.get("/admin/model", headers=_HOST).headers.get("location"), "/login")
        self.sign_in("ann")
        self.assertEqual(self.client.get("/admin/model", headers=_HOST).status_code, 403)
        self.assertEqual(self.client.post("/admin/model/folder", data={"folder": "C:\\AI models",
                         "csrf_token": self.client.cookies["csrf"]}, headers=_POST).status_code, 403)
        self.assertEqual(self.client.post("/admin/model/answers", data={"answers_questions": "on",
                         "csrf_token": self.client.cookies["csrf"]}, headers=_POST).status_code, 403)
        self.sign_in("ada")
        response = self.client.post("/admin/model/test", data={"source": "local", "model_file": "safe.gguf",
                                                               "csrf_token": self.client.cookies["csrf"]},
                                    headers=_EVIL)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.model.calls, 0)

    def test_page_lists_models_and_links_shared_thinking_settings(self):
        self.sign_in("ada")
        page = self.client.get("/admin/model", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertIn("model.gguf", page.text)
        self.assertIn("Fits into this PC's available memory: yes", html.unescape(page.text))
        self.assertIn('value="model.gguf" selected', page.text)
        for field in ("answers_questions", "plan_thinking", "plan_wait_seconds", "plan_think_wait_seconds"):
            self.assertIn('name="{}"'.format(field), page.text)  # every AI setting has its field here
        self.assertIn("Recommended: 180", page.text)
        for forbidden in (".yaml", "ai.answers", "ai.thinking", "settings file"):
            self.assertNotIn(forbidden, page.text)
        self.assertNotIn('name="api_key"', page.text)  # company server locked: no form for it
        self.assertIn("switched off for security", page.text)
        self.assertIn("More settings", page.text)
        self.assertIn("Test and use this AI", page.text)
        self.assertIn("Test and use turns AI answering on", page.text)
        self.assertIn('action="/admin/model/answers"', page.text)
        self.assertIn("Status: Ready", page.text)
        self.assertIn("Test: 2.0 seconds; 3.0 words per second.", page.text)
        self.assertRegex(page.text, r'<p class="help-link"><a href="/help#[^"]*">Help</a></p>')
        self.assertNotIn('>?</a>', page.text)
        self.assertIn("Default:", page.text)
        self.assertIn('href="/admin/model"', self.client.get("/admin", headers=_HOST).text)
        self.assertRegex(page.text, r'<a href="/admin/model"[^>]*aria-current="page"')
        self.assertNotIn("C:\\Users", page.text)
        # one red button in view: everything before the folded settings form
        panel = page.text.split('id="model-panel"', 1)[1].split('action="/admin/model/settings"', 1)[0]
        red = [tag for tag in re.findall(r"<button[^>]*>[^<]*", panel) if "secondary" not in tag]
        self.assertEqual([tag.split(">", 1)[1] for tag in red], ["Test and use this AI"])

    def test_model_folder_browser_lists_folders_and_model_files_and_can_choose_folder(self):
        self.sign_in("ada")
        self.model.listing = {"path": "C:\\AI models", "folders": ("small",), "files": (
            {"name": "new.gguf", "size": 2048, "fits": "yes", "broken": False},), "error": None}
        page = self.client.get("/admin/model?folder=C%3A%5CAI%20models", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertIn('title="Open folder small">small</button>', page.text)
        browser = page.text.split('class="folder-nav"', 1)[1].split('</div>', 1)[0]
        self.assertNotIn('class="source-primary"', browser)
        self.assertIn('action="/admin/model/folder"', page.text)
        self.assertRegex(page.text, r'<form method="post" action="/admin/model/folder">.*?<button class="secondary">')
        self.assertEqual(page.text.count('<option value="new.gguf"'), 1)
        self.assertIn("Fits into this PC's available memory: yes", html.unescape(page.text))
        browser = page.text.split('class="model-browser-list">', 1)[1].split("</div>", 1)[0]
        self.assertNotIn("<li", browser)
        self.assertIn('action="/admin/model/folder"', page.text)
        chosen = self.client.post("/admin/model/folder", data={"folder": "C:\\AI models\\small",
                    "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(chosen.status_code, 303)
        self.assertEqual(self.model.chosen_folder, "C:\\AI models\\small")
        self.assertIn("saved=folder", chosen.headers.get("location", ""))
        self.assertTrue(any(kind == "admin_action" and detail.get("action") == "model_folder"
                            for kind, detail in self.world.audit()))
        self.assertIn("Model folder saved.", self.client.get(chosen.headers["location"], headers=_HOST).text)

    def test_empty_model_folder_and_failed_file_test_show_service_reason_and_action(self):
        self.sign_in("ada")
        self.model.listing = {"path": "C:\\AI models\\empty", "folders": (), "files": (), "error": None}
        empty = self.client.get("/admin/model?folder=C%3A%5CAI%20models%5Cempty", headers=_HOST)
        self.assertIn("No model files were found in this folder.", empty.text)
        self.model.test_result = {"status": "failed", "text": "That model file could not be opened. Choose another file.",
                                  "reason": "That model file could not be opened.", "action": "Choose another file."}
        self.model.accept = False
        save_choices(self.world.app.svc, {"answers_questions": False})
        failed = self.client.post("/admin/model/test", data={"source": "local", "model_file": "missing.gguf",
                                      "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(failed.status_code, 400)
        self.assertIn("That model file could not be opened. Choose another file.", failed.text)
        self.assertIs(stored_choice(self.world.app.svc, "answers_questions"), False)

    def test_model_test_result_variants_and_server_capacity_notice_are_visible(self):
        self.sign_in("ada")
        for state, status, message in (("starting", "working", "Testing Model now."),
                                       ("failed", "failed", "The model failed. Choose another file.")):
            self.model.state = state
            self.model.test_result = {"status": status, "text": message}
            self.assertIn(message, self.client.get("/admin/model", headers=_HOST).text)
        self.model.extra = {"parallel_slots": 3, "context_per_request": 4096, "total_context": 12288,
                            "server_slots": 1, "server_ctx_per_slot": 1024}
        self.model.server_notice = "The server provides fewer slots than this app needs."
        page = self.client.get("/admin/model", headers=_HOST).text
        self.assertIn(self.model.server_notice, page)
        self.assertNotIn("12288", page)

    def test_saved_untested_model_has_one_true_status_and_folder_error_is_not_doubled(self):
        self.sign_in("ada")
        self.model.state = "not_chosen"
        self.model.extra = {"selected": {"source": "local", "model_file": "model.gguf"}}
        page = self._get()
        self.assertIn("Saved, not tested yet", page)
        self.assertNotIn("Status: Not chosen", page)
        self.assertNotIn("Choose a model and test it.", page)
        self.model.listing = {"path": "models/missing", "folders": (), "files": (), "error": "Folder is unavailable."}
        page = self._get()
        self.assertIn("Folder is unavailable.", page)
        self.assertNotIn("No model files were found in this folder.", page)

    def test_testing_same_ai_does_not_reopen_publish_step(self):
        from autorag.engine.publish_state import PublishState

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = PublishState(Path(folder.name) / "publish.json")
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, model_service=self.model, publish_state=state)
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                            client=("127.0.0.1", 50301))
        client.get("/login", headers=_HOST)
        client.post("/login", data={"username": "ada", "password": _PASSWORD,
                                   "csrf_token": client.cookies["csrf"]}, headers=_POST)
        response = client.post("/admin/model/test", data={"source": "local", "model_file": "model.gguf",
                                                           "csrf_token": client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(state.snapshot()["reopen_step"], "")

    def test_changed_ai_reopens_its_step_without_closing_existing_users(self):
        from autorag.engine.publish_state import PublishState

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = PublishState(Path(folder.name) / "publish.json")
        self.assertTrue(state.publish({"ai_tested": True, "data_built_read": True, "step_4a": True,
                                       "update_succeeded": True, "user_with_rights": True}))
        self.model.extra["selected"] = {"source": "local", "model_file": "old.gguf"}
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, model_service=self.model, publish_state=state)
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                            client=("127.0.0.1", 50301))
        client.get("/login", headers=_HOST)
        client.post("/login", data={"username": "ada", "password": _PASSWORD,
                                    "csrf_token": client.cookies["csrf"]}, headers=_POST)
        response = client.post("/admin/model/test", data={"source": "local", "model_file": "model.gguf",
                                                           "csrf_token": client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(state.snapshot()["reopen_step"], "UI-PUBLISH-STEP-1")
        self.assertTrue(state.is_open())

    def test_ai_settings_are_saved_on_the_page_and_read_back(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service = self.world.app.svc
        service.user_config_path = Path(folder.name) / "settings.yaml"
        self.sign_in("ada")
        form = {"answers_questions": "on", "plan_thinking": "always", "plan_wait_seconds": "90",
                "plan_think_wait_seconds": "45", "csrf_token": self.client.cookies["csrf"]}
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_EVIL).status_code, 403)
        self.assertIsNone(stored_choice(service, "plan_thinking"))
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_POST).status_code, 303)
        self.assertEqual([stored_choice(service, key) for key in
                          ("answers_questions", "plan_thinking", "plan_wait_seconds", "plan_think_wait_seconds")],
                         [True, "always", 90, 45])
        page = self.client.get("/admin/model?saved=1", headers=_HOST).text
        self.assertIn('value="90"', page)
        self.assertIn('<option value="always" selected>', page)
        self.assertIn("Saved. It is used from the next question.", page)
        bad = dict(form, plan_wait_seconds="100000", answers_questions="off")
        self.assertEqual(self.client.post("/admin/model/settings", data=bad, headers=_POST).status_code, 400)
        self.assertIs(stored_choice(service, "answers_questions"), True)  # all or nothing

    def _own_settings_file(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.world.app.svc.user_config_path = Path(folder.name) / "settings.yaml"
        self.sign_in("ada")
        return {"answers_questions": "on", "plan_thinking": "always", "plan_wait_seconds": "90",
                "plan_think_wait_seconds": "45", "csrf_token": self.client.cookies["csrf"]}

    def _get(self):
        return self.client.get("/admin/model", headers=_HOST).text

    def test_ai_profile_values_are_saved_and_read_again_after_a_restart(self):
        form = dict(self._own_settings_file(), profile="strong", turn_seconds="60", model_seconds="40",
                    out_tokens="300", profile_middle_memory_gb="20",
                    slow_words_per_second="5")
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_POST).status_code, 303)
        again = ConfigService()
        again.user_config_path = self.world.app.svc.user_config_path
        keys = ("profile", "turn_seconds", "model_seconds", "out_tokens", "profile_middle_memory_gb",
                "slow_words_per_second")
        self.assertEqual([stored_choice(again, key) for key in keys], ["strong", 60, 40, 300, 20, 5])
        page = self._get()
        self.assertIn('value="strong" selected', page)
        for text in ('value="60"', 'value="40"', 'value="300"', "Show details", "Back to recommended"):
            self.assertIn(text, page)

    def test_save_is_the_only_button_of_the_settings_form(self):
        self.sign_in("ada")
        form = self._get().split('action="/admin/model/settings"')[1].split("</form>")[0]
        self.assertEqual(form.count("<button"), 1)  # the core check and a person pressing Enter meet "Save", nothing else

    def test_wrong_ai_profile_values_are_refused_and_nothing_is_saved(self):
        base = self._own_settings_file()
        for key, value in (("profile", "huge"), ("turn_seconds", "-1"), ("turn_seconds", "4"), ("turn_seconds", "601"),
                           ("model_seconds", "ten"), ("out_tokens", "1"), ("out_tokens", ""),
                           ("profile_middle_memory_gb", "0")):
            answer = self.client.post("/admin/model/settings", data=dict(base, **{key: value}), headers=_POST)
            self.assertEqual(answer.status_code, 400, (key, value))
            self.assertIn("nothing was changed", answer.text)
            self.assertIsNone(stored_choice(self.world.app.svc, "answers_questions"))

    def test_recommendation_for_a_small_pc_a_big_pc_and_a_company_server(self):
        self.sign_in("ada")
        gb, mb = 2 ** 30, 2 ** 20
        for memory, processors, size, source, wanted in (
                (16, 8, 2500, "local", "Weak"), (64, 32, 2500, "local", "Weak"), (16, 8, 4500, "local", "Middle"),
                (64, 32, 9000, "local", "Strong"), (64, 4, 9000, "local", "Middle"), (8, 4, 9000, "local", "Weak"),
                (64, 32, None, "", "Strong"), (8, 4, None, "company", "Strong")):
            files = () if size is None else ({"name": "model.gguf", "size": size * mb, "fits": "yes"},)
            chosen = {} if not source else {"source": source, "model_file": "model.gguf", "endpoint": "x"}
            self.model.extra = {"total_memory": memory * gb, "processors": processors, "files": files,
                                "selected": chosen}
            self.assertIn("Recommended now: {}.".format(wanted), self._get(), (memory, processors, size, source))

    def test_a_value_says_used_by_the_new_chat_only_when_that_is_on(self):
        self.sign_in("ada")
        service = self.world.app.svc
        real = service.engine_setting
        with mock.patch.object(service, "engine_setting", lambda section, key: "off" if key == "dialog_way"
                               else real(section, key)):
            page = self._get()
        self.assertNotIn("Used by the new chat.", page)
        self.assertIn("Not used yet: the new chat is switched off.", page)
        with mock.patch.object(service, "engine_setting", lambda section, key: "on" if key == "dialog_way"
                               else real(section, key)):
            page = self._get()
        self.assertIn("Used by the new chat.", page)
        self.assertNotIn("Not used yet", page)

    def test_model_test_is_audited_and_key_field_is_not_echoed(self):
        self.sign_in("ada")
        typed = secrets.token_urlsafe()
        form = {"source": "company", "endpoint": "https://company.example/v1", "csrf_token": self.client.cookies["csrf"]}
        form["api_key"] = typed
        response = self.client.post("/admin/model/test", data=form, headers=_POST)
        self.assertEqual(response.status_code, 303)
        self.assertNotIn(typed, response.text)
        actions = [details for kind, details in self.world.audit() if kind == "admin_action"]
        self.assertTrue(any(item.get("action") == "model_test" for item in actions))

    def test_successful_slow_test_turns_ai_answers_on_and_shows_one_green_result(self):
        self.sign_in("ada")
        self.model.slow = True
        self.model.state = "starting"
        save_choices(self.world.app.svc, {"answers_questions": False})
        response = self.client.post("/admin/model/test", data={"source": "local", "model_file": "model.gguf",
                                      "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(response.status_code, 303)
        page = self.client.get("/admin/model", headers=_HOST).text
        self.assertEqual(self.model.state, "ready")
        self.assertIn("Test: 12.0 seconds; 0.5 words per second.", page)
        self.assertIn("This PC is slow for this model. A smaller model may answer more quickly.", page)
        self.assertIn('<option value="on" selected>', page)
        self.assertIn('class="model-test-result ready"', page)
        self.assertIs(stored_choice(self.world.app.svc, "answers_questions"), True)

    def test_answer_switch_cannot_turn_on_until_a_model_test_is_ready(self):
        self.sign_in("ada")
        self.model.state = "starting"
        denied = self.client.post("/admin/model/answers", data={"answers_questions": "on",
                                   "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(denied.status_code, 409)
        self.assertIsNone(stored_choice(self.world.app.svc, "answers_questions"))
        self.assertEqual(self.client.post("/admin/model/answers", data={"answers_questions": "off",
                         "csrf_token": self.client.cookies["csrf"]}, headers=_POST).status_code, 303)
        self.assertIs(stored_choice(self.world.app.svc, "answers_questions"), False)

    def test_folder_browser_shows_drives_and_up_button(self):
        self.sign_in("ada")
        nested = Path.cwd() / "sub"
        self.model.listing = {"path": str(nested), "folders": ("child",), "files": (), "error": None}
        page = self.client.get("/admin/model", headers=_HOST).text
        self.assertIn('class="folder-nav"', page)
        self.assertIn(">Up</button>", page)
        self.assertIn(f'value="{Path.cwd()}"', page)
        self.assertIn('aria-label="Drives"', page)


class _ModelService:
    def __init__(self):
        self.calls = 0
        self.slow = False
        self.ai_answers_changed = False
        self.extra = {}
        self.listing = {"path": "models", "folders": (), "files": (
            {"name": "model.gguf", "size": 1024, "fits": "yes", "broken": False},), "error": None}
        self.chosen_folder = ""
        self.accept = True
        self.test_result = {"status": "untested", "text": "Choose a model and test it."}
        self.state = "ready"
        self.server_notice = None

    def snapshot(self):
        return {"state": self.state, "reason_id": None, "reason_values": {}, "selected": {"source": "local", "model_file": "model.gguf"},
                "files": ({"name": "model.gguf", "size": 1024, "fits": "yes"},),
                "free_memory": 4096, "model_folder_name": "models", "test_seconds": 12 if self.slow else 2,
                "test_words_per_second": 0.5 if self.slow else 3.0, "test_result": self.test_result,
                "server_notice": self.server_notice, "model_folder": self.listing["path"], **self.extra}

    def list_folder(self, folder=None):
        return self.listing

    def set_model_folder(self, folder):
        self.chosen_folder = str(folder)
        return True, None

    def company_allowed(self):
        return False

    def model_file_path(self, name):
        return Path("models") / name

    def test_choice(self, **_values):
        self.calls += 1
        self.state = "ready" if self.accept else "failed"
        return self.accept


if __name__ == "__main__":
    unittest.main()
