"""Admin-only model page and guarded connection-test action."""

from __future__ import annotations

import html
import secrets
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.ai_path import profile_setting, stored_choice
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
        self.assertIn(html.escape("Fits into this PC's available memory: yes"), page.text)
        self.assertIn('value="model.gguf" selected', page.text)
        for field in ("answers_questions", "plan_thinking", "plan_wait_seconds", "plan_think_wait_seconds"):
            self.assertIn('name="{}"'.format(field), page.text)  # every AI setting has its field here
        self.assertIn("Recommended: 180", page.text)
        for forbidden in (".yaml", "ai.answers", "ai.thinking", "settings file"):
            self.assertNotIn(forbidden, page.text)
        self.assertNotIn('name="api_key"', page.text)  # company server locked: no form for it
        self.assertIn("switched off for security", page.text)
        self.assertIn('href="/admin/model"', self.client.get("/admin", headers=_HOST).text)
        self.assertNotIn("C:\\Users", page.text)

    def test_ai_profile_is_visible_savable_and_has_a_recommended_reset(self):
        self.sign_in("ada")
        page = self.client.get("/admin/model", headers=_HOST)
        self.assertIn('name="profile"', page.text)
        self.assertIn("AI profile", page.text)
        self.assertIn("Show details", page.text)
        self.assertIn("Back to recommended", page.text)
        self.assertIn("32,768", page.text)
        self.assertIn("8,192 to 65,536", page.text)
        self.assertIn("top twenty entries", page.text)
        service = self.world.app.svc
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service.user_config_path = Path(folder.name) / "settings.yaml"
        form = {"profile": "strong", "answers_questions": "on", "plan_thinking": "always",
                "plan_wait_seconds": "90", "plan_think_wait_seconds": "45",
                "csrf_token": self.client.cookies["csrf"]}
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_POST).status_code, 303)
        self.assertEqual(stored_choice(service, "profile"), "strong")
        self.assertEqual(profile_setting(service, "profile_context_tokens"), 32768)
        self.assertIn('value="strong" selected', self.client.get("/admin/model", headers=_HOST).text)

    def test_ai_settings_are_saved_on_the_page_and_read_back(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service = self.world.app.svc
        service.user_config_path = Path(folder.name) / "settings.yaml"
        self.sign_in("ada")
        form = {"answers_questions": "on", "plan_thinking": "always", "plan_wait_seconds": "90",
                "plan_think_wait_seconds": "45", "profile": "weak",
                "csrf_token": self.client.cookies["csrf"]}
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_EVIL).status_code, 403)
        self.assertIsNone(stored_choice(service, "plan_thinking"))
        self.assertEqual(self.client.post("/admin/model/settings", data=form, headers=_POST).status_code, 303)
        self.assertEqual([stored_choice(service, key) for key in
                          ("answers_questions", "plan_thinking", "plan_wait_seconds", "plan_think_wait_seconds")],
                         [True, "always", 90, 45])
        page = self.client.get("/admin/model?saved=1", headers=_HOST).text
        self.assertIn('value="90"', page)
        self.assertIn('<option value="always" selected>', page)
        bad = dict(form, plan_wait_seconds="100000", answers_questions="off")
        self.assertEqual(self.client.post("/admin/model/settings", data=bad, headers=_POST).status_code, 400)
        self.assertIs(stored_choice(service, "answers_questions"), True)  # all or nothing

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


class _ModelService:
    def __init__(self):
        self.calls = 0

    def snapshot(self):
        return {"state": "ready", "reason_id": None, "reason_values": {}, "selected": {"source": "local", "model_file": "model.gguf"},
                "files": ({"name": "model.gguf", "size": 1024, "fits": "yes"},),
                "free_memory": 4096, "model_folder_name": "models"}

    def company_allowed(self):
        return False

    def test_choice(self, **_values):
        self.calls += 1
        return True


if __name__ == "__main__":
    unittest.main()
