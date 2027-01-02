"""run-columns: the Confirm data page and its routes (needs the web framework: GitHub). Red first as test_columns_confirm."""

from __future__ import annotations

import unittest
from typing import Any

from autorag import app_main
from autorag.engine import app_sources
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine.egress_guard import EgressGuard
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _PACK, _App, _numbers
from autorag.tests.test_app8_admin_users import _HOST, _POST, AdminWorld
from autorag.ui import server as web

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

    def test_a_yes_waits_is_announced_and_the_publish_button_uses_it(self) -> None:
        admin = self.world.signed_in("ada")
        before = self.app.store.active_generation()
        self.assertNotIn("/admin/data/publish", admin.get("/admin/data", headers=_HOST).text)
        result = self._post(admin, "/admin/data/column", subject="refund.refund_amount", choice=gm.SUM)
        self.assertEqual(result.status_code, 303, result.text)
        page = admin.get(result.headers["location"], headers=_HOST).text
        self.assertEqual(self.app.store.active_generation(), before)  # nothing published yet
        self.assertIn("Changes waiting: 1.", page)
        self.assertIn("Publish changes (1 waiting)", page)
        self.assertIn("Waiting: updates on publish.", page)
        self.assertEqual(page.count('class="source-primary"'), 1)  # the one red button
        sent = self._post(admin, "/admin/data/publish")
        self.assertEqual((sent.status_code, sent.headers.get("location")), (303, "/admin/data?published=1"), sent.text)
        self.assertEqual(self.app.store.active_generation(), before + 1)
        page = admin.get(sent.headers["location"], headers=_HOST).text
        self.assertIn("The changes were published", page)
        self.assertNotIn("Changes waiting", page)

    def test_opening_the_check_step_publishes_what_waits(self) -> None:
        admin = self.world.signed_in("ada")
        before = self.app.store.active_generation()
        self._post(admin, "/admin/data/column", subject="refund.refund_amount", choice=gm.SUM)
        self.assertEqual(admin.get("/admin/setup/check", headers=_HOST).status_code, 200)
        self.assertEqual(self.app.store.active_generation(), before + 1)
        self.assertNotIn("Changes waiting", admin.get("/admin/data", headers=_HOST).text)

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


class AForeignDatabaseBesideAPack(unittest.TestCase):
    """A pack is named in the settings but not assigned to this database: the app's own parts show nothing of it."""

    def test_no_name_of_the_pack_appears(self) -> None:
        app = _App(self)
        app.svc.save({"knowledge": {"active_domain_pack": "app6_integrated"}})
        app.cfg = app.svc.load()
        app.pack = dict(app_sources.assigned_pack(app.cfg, app.svc, _PACK))
        self.assertEqual(app.pack, {})
        app.build()
        gate = app.parts()[0]
        egress = EgressGuard.from_config(app.cfg, config_service=app.svc, audit_db_path=app.root / "audit.sqlite",
                                         last_block_path=app.root / "egress_block.json")
        engine, _entry, admin = app_main.build_source_components(app.source, store=app.store, config=app.cfg,
                                                                 config_service=app.svc, pack=_PACK, egress=egress,
                                                                 audit=app.audit, gate=gate, auth=app.auth)
        catalogue = engine._catalogue_for(app.store.active_generation())  # noqa: SLF001
        pack_ids = {k["id"] for k in _PACK["kpis"]}
        self.assertFalse(pack_ids & {m.metric_id for m in catalogue.metrics})
        self.assertEqual(admin.columns("ada")["pack_dropped"], False)
        for question in ("What can you tell me?", "What is cross sales?", "What is the zorbe?"):
            out = engine.answer(question, "ann")
            said = " ".join([out.text or "", out.message or "", *(c.label for c in out.choices), *out.note_texts])
            self.assertNotIn("cross sales", said.replace(question, "").casefold(), (question, said))


class BreakdownLooks(unittest.TestCase):
    def test_heading_is_the_figure_and_numbers_are_grouped(self) -> None:
        html = web._text_html("Upland: 12345\nCoast: 7", (), "total net amt")  # noqa: SLF001
        self.assertIn('<th scope="col">total net amt</th>', html)
        self.assertIn("12,345", html)
        self.assertNotIn("<thead>", web._text_html("total a: 1\ntotal b: 2", (), ""))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
