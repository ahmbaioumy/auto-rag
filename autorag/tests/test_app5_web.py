"""WO-APP5 point 5: web errors. Untested when written (builder runs no tests).

RED FIRST (what failed before this step): htmx does not swap a 4xx/5xx answer, so an error card never reached #answer (no
htmx:beforeSwap handler on the chat page); a request without JavaScript got the bare card fragment instead of a full page.
Escaping and CSRF stay as they were (checked again below).
"""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.tests import test_web_ui as tw
from autorag.ui.server import create_app

_JS = Path(__file__).parents[1] / "ui" / "static" / "htmx-errors.js"
_HOSTILE = '<img src=x onerror="alert(1)">'


class _HostileConfig(tw.Config):
    def get_message(self, key: str, **values: object) -> str:
        if key == "UI-QUESTION-EMPTY":
            return _HOSTILE
        return super().get_message(key, **values)


class WebErrorTests(unittest.TestCase):
    headers = tw.WebUiTests.headers
    login = tw.WebUiTests.login

    def setUp(self) -> None:
        self.answers = tw.Answers()
        self.app = create_app(_HostileConfig(), tw.Auth(), tw.Sessions(), self.answers)
        self.app.state.bound_port = 8000
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        self.login()

    def _ask(self, question: str, *, htmx: bool, csrf: str | None = None):
        headers = {**self.headers(), **({"HX-Request": "true"} if htmx else {})}
        token = self.client.cookies["csrf"] if csrf is None else csrf
        return self.client.post("/ask", data={"question": question, "csrf_token": token}, headers=headers)

    def test_htmx_error_is_the_card_alone_for_the_answer_box(self) -> None:
        result = self._ask("   ", htmx=True)
        self.assertEqual(result.status_code, 422)
        self.assertIn('class="error-card"', result.text)
        self.assertNotIn("<!doctype html>", result.text.lower())
        self.assertNotIn("copy-details.js", result.text)  # the chat page loads it once; no second click handler

    def test_error_without_javascript_is_a_full_page(self) -> None:
        result = self._ask("   ", htmx=False)
        self.assertEqual(result.status_code, 422)
        self.assertTrue(result.text.lstrip().lower().startswith("<!doctype html>"), result.text[:80])
        self.assertIn('class="error-card"', result.text)
        self.assertIn("<main>", result.text)

    def test_chat_page_loads_the_error_swap_script(self) -> None:
        page = self.client.get("/chat", headers=self.headers(csrf=False))
        self.assertIn('/static/htmx-errors.js', page.text)
        served = self.client.get("/static/htmx-errors.js", headers=self.headers(csrf=False))
        self.assertEqual(served.status_code, 200)
        script = _JS.read_text(encoding="utf-8")
        self.assertIn("htmx:beforeSwap", script)
        self.assertIn("status >= 400", script)
        self.assertIn("shouldSwap = true", script)

    def test_error_text_stays_escaped_in_both_forms(self) -> None:
        for htmx in (True, False):
            result = self._ask("   ", htmx=htmx)
            self.assertNotIn(_HOSTILE, result.text)
            self.assertIn("&lt;img", result.text)

    def test_csrf_still_refuses_in_both_forms(self) -> None:
        for htmx in (True, False):
            result = self._ask("x", htmx=htmx, csrf="attacker")
            self.assertEqual(result.status_code, 403)
            self.assertIn('class="error-card"', result.text)
        self.assertEqual(self.answers.principal_ids, [])  # nothing was asked

    def test_server_error_reaches_the_answer_box_with_a_reference(self) -> None:
        self.answers.fail = True
        with self.assertLogs("autorag.ui.server", level="ERROR"):
            result = self._ask("q", htmx=True)
        self.assertEqual(result.status_code, 500)
        self.assertIn("Reference:", result.text)
        self.assertNotIn("<!doctype html>", result.text.lower())


if __name__ == "__main__":
    unittest.main()
