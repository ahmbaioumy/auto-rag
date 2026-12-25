"""run-columns: the Confirm data page and its routes (needs the web framework: GitHub). Red first as test_columns_confirm."""

from __future__ import annotations

import unittest
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.tests import test_app3_rights as tr
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _PACK, _numbers
from autorag.tests.test_app8_admin_users import _HOST, _POST, AdminWorld
from autorag.ui import server as web

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class ConfirmDataPage(unittest.TestCase):
    """The page and its routes in the app; a stored answer over a column hidden later is not shown again."""

    def setUp(self) -> None:
        self.world = AdminWorld(self, pack=_PACK, confirmed=True)
        self.app = self.world.app

    def _post(self, client: Any, path: str, **data: str) -> Any:
        return client.post(path, data={**data, "csrf_token": client.cookies.get("csrf", "")}, headers=_POST)

    def test_the_page_lists_every_column_and_no_value(self) -> None:
        page = self.world.signed_in("ada").get("/admin/data", headers=_HOST).text
        for subject in ("sale.zone", "sale.amount", "refund.refund_amount"):
            self.assertIn(f'name="subject" value="{subject}"', page)
        for value in ("West", "East", "North"):
            self.assertNotIn(value, page)

    def test_choosing_hidden_says_saved_and_drops_the_stored_answer(self) -> None:
        _gate, _entry, answers = self.app.parts()
        shown = answers.ask("ann", "c", _AMOUNT_Q)
        total = self.app.total("sale", "amount")
        self.assertIn(total, _numbers(shown.text), shown)
        record = {"text": shown.text, "release_id": shown.release_id, "note_texts": shown.note_texts}
        self.assertTrue(answers.can_release("ann", record))
        admin = self.world.signed_in("ada")
        result = self._post(admin, "/admin/data/column", subject="sale.amount", choice=gm.HIDDEN)
        self.assertEqual(result.status_code, 303, result.text)
        self.assertIn("Saved:", admin.get(result.headers["location"], headers=_HOST).text)
        self.assertFalse(answers.can_release("ann", record))
        out = answers.ask("ann", "c", _AMOUNT_Q)
        self.assertNotIn(total, _numbers(out.text), out)

    def test_a_choice_the_rules_forbid_stores_nothing(self) -> None:
        admin = self.world.signed_in("ada")
        result = self._post(admin, "/admin/data/column", subject="sale.zone", choice=gm.SUM)
        self.assertEqual(result.status_code, 409)
        with self.app.store.reader_for(self.app.store.active_generation()) as reader:
            stored = [c for c in kb.confirmations_from_items(reader.read_items()) if c.kind == gm.Q_MEASURE]
        self.assertEqual(stored, [])

    def test_a_user_who_is_no_administrator_is_refused(self) -> None:
        result = self._post(self.world.signed_in("ann"), "/admin/data/recommended")
        self.assertEqual(result.status_code, 403)


class BreakdownLooks(unittest.TestCase):
    def test_heading_is_the_figure_and_numbers_are_grouped(self) -> None:
        html = web._text_html("Upland: 12345\nCoast: 7", (), "total net amt")  # noqa: SLF001
        self.assertIn('<th scope="col">total net amt</th>', html)
        self.assertIn("12,345", html)
        self.assertNotIn("<thead>", web._text_html("total a: 1\ntotal b: 2", (), ""))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
