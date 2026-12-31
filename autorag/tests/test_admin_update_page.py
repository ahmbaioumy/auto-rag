"""D4: guarded daily update page, manual run, and failed-update notice."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from autorag.engine.refresh_scheduler import Schedule
from autorag.tests.test_app8_admin_users import AdminWorld, _EVIL, _HOST, _PASSWORD, _POST
from autorag.ui.server import create_app


class UpdatePageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self)
        self.service = _UpdateService()
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, update_service=self.service)
        app.state.bound_port = 8000
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                 client=("127.0.0.1", 50300))  # admin pages: this computer only

    def sign_in(self, username: str) -> None:
        self.client.get("/login", headers=_HOST)
        response = self.client.post("/login", data={"username": username, "password": _PASSWORD,
                                    "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(response.status_code, 303, response.text[:300])

    def post(self, path: str, headers=_POST):
        return self.client.post(path, data={"csrf_token": self.client.cookies.get("csrf", "")}, headers=headers)

    def test_admin_only_and_same_origin_guard_cover_page_and_update_now(self) -> None:
        self.assertEqual(self.client.get("/admin/update", headers=_HOST).headers.get("location"), "/login")
        self.sign_in("ann")
        self.assertEqual(self.client.get("/admin/update", headers=_HOST).status_code, 403)
        self.assertEqual(self.post("/admin/update/run").status_code, 403)
        self.client.cookies.clear()
        self.sign_in("ada")
        self.assertEqual(self.post("/admin/update/run", _EVIL).status_code, 403)
        self.assertEqual(self.service.calls, 0)

    def test_page_shows_schedule_run_history_failure_and_active_data_freshness(self) -> None:
        self.sign_in("ada")
        page = self.client.get("/admin/update", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        for text in ("02:00", "next run", "did not finish", "data read at", "next try", "sales", "tables",
                     "last published at"):
            self.assertIn(text, page.text.lower())
        self.assertNotIn("stack trace", page.text.lower())
        self.assertNotIn("generation 1", page.text.lower())
        self.assertIn('hx-get="/admin/update/status"', page.text)
        self.assertIn("0 min", page.text)
        self.assertIn("An update is running", page.text)

    def test_failed_update_is_visible_on_admin_home_and_schedule_change_is_audited(self) -> None:
        self.sign_in("ada")
        home = self.client.get("/admin", headers=_HOST)
        self.assertIn("answers still use data read at", home.text.lower())
        response = self.client.post("/admin/update/schedule", data={"daily_time": "03:15", "csrf_token": self.client.cookies["csrf"]},
                                    headers=_POST)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.service.daily_time, "03:15")
        actions = [details for kind, details in self.world.audit() if kind == "admin_action"]
        self.assertTrue(any(item.get("action") == "refresh_schedule" for item in actions))

    def test_invalid_time_is_rejected_and_reset_uses_the_default(self) -> None:
        self.sign_in("ada")
        bad = self.client.post("/admin/update/schedule", data={"daily_time": "not a time", "csrf_token": self.client.cookies["csrf"]},
                               headers=_POST)
        self.assertEqual(bad.status_code, 400)
        reset = self.client.post("/admin/update/schedule", data={"reset": "true", "csrf_token": self.client.cookies["csrf"]},
                                 headers=_POST)
        self.assertEqual(reset.status_code, 303)
        self.assertEqual(self.service.daily_time, "02:00")

    def test_update_now_uses_existing_service_and_writes_admin_audit_action(self) -> None:
        self.sign_in("ada")
        response = self.post("/admin/update/run")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.service.calls, 1)
        actions = [details for kind, details in self.world.audit() if kind == "admin_action"]
        self.assertTrue(any(item.get("action") == "refresh_now" for item in actions))

    def test_run_history_says_waiting_when_layer_has_an_open_question(self) -> None:
        self.sign_in("ada")
        self.service.layer = SimpleNamespace(status=lambda: {"status": "question", "question": {"key": "UI-UPDATE-QUESTION-ROWS", "values": {}}})
        self.service.result, self.service.failure_kind = "ok", "waiting_for_answer"
        page = self.client.get("/admin/update", headers=_HOST)
        self.assertIn("Waiting for your answer", page.text)
        self.assertIn("#update-question", page.text)
        self.assertIn('name="choice" required', page.text)
        self.assertEqual(page.text.count('action="/admin/update/missing"'), 1)
        self.assertNotIn("<td>Completed</td>", page.text)

    def test_page_edits_the_vanished_row_rule_for_each_selected_table(self) -> None:
        self.world.app.svc.save({"sources": {"selected_tables": ["main.orders"]}})
        self.service.layer = SimpleNamespace(status=lambda: {"status": "published"})
        self.sign_in("ada")
        page = self.client.get("/admin/update", headers=_HOST)
        self.assertIn("main.orders", page.text)
        self.assertIn("Mirror source (recommended)", page.text)
        self.assertIn("Keep history: the source keeps", page.text)
        saved = self.client.post("/admin/update/missing-rows", data={
            "csrf_token": self.client.cookies["csrf"], "mode:main.orders": "retain_history",
            "days:main.orders": "60"}, headers=_POST)
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(self.world.app.svc.engine_setting("update", "missing_rows_by_table")["main.orders"]["mode"],
                         "retain_history")


class _UpdateService:
    def __init__(self) -> None:
        self.calls = 0
        self.source = "sales"
        self.daily_time = "02:00"

    def layer_id(self) -> str:
        return "sales"

    def snapshot(self):
        run = SimpleNamespace(started_at="2026-12-24T02:00:00+04:00", ended_at="2026-12-24T02:00:02+04:00",
                              trigger="daily", source_id="sales", result=getattr(self, "result", "failed"), message_id="MSG-REF-04",
                              tables_read=("sales",), tables_changed=("sales",),
                              failure_kind=getattr(self, "failure_kind", "database_unreachable"), retryable=True, changed_items=())  # the RefreshRun fields
        return {"layer": self.layer.status() if hasattr(self, "layer") else None,
                "daily_time": "02:00", "schedule": Schedule("daily", "02:00", 4, "08:00", "18:00"), "next_run": "next run",
                "published_at": "2026-12-23T02:00:02+04:00", "runs": (run,), "failed": run,
                "active_data": {"generation": 1, "read_at": "2026-12-24T02:00:00+04:00", "tables": ("sales",)},
                "daily_time_default": "02:00", "running_since": "2026-12-24T02:00:00+04:00"}

    def request_update(self):
        self.calls += 1
        return True

    def set_schedule(self, values) -> bool:
        if values.get("daily_time") != "03:15":
            return False
        self.daily_time = values["daily_time"]
        return True

    def reset_schedule(self) -> bool:
        self.daily_time = "02:00"
        return True


if __name__ == "__main__":
    unittest.main()
