"""WO-APP8 A4: the admin page "Confirm data" shows the open source review in simple words and confirms it with one button (the
same function as --confirm-review). Untested when written (builder runs no tests).

RED FIRST: the review could only be confirmed with a command line call; no page showed it. Real parts: the integrated test app
(real build, real review, real store), real AuthStore, real web routes."""

from __future__ import annotations

import json
import re
import unittest
from unittest import mock

from autorag.engine import knowledge_build as kb
from autorag.engine import source_review as sr
from autorag.ui import links_view
from autorag.tests.test_app6_integrated import SRC, _AMOUNT_Q, _PACK, _numbers
from autorag.tests.test_app8_admin_users import _EVIL, _HOST, _POST, AdminWorld
from autorag.ui.server import _text


class ConfirmData(unittest.TestCase):
    def setUp(self) -> None:
        # A number column with two values: the scan can not decide it, so the review proposes it.
        pack = {**_PACK, "standard_fields": {**_PACK["standard_fields"], "rare": _PACK["standard_fields"]["amount"]},
                "kpis": [*_PACK["kpis"], {"id": "TOTAL_RARE", "name": "total rare", "unit": "count", "formula": "SUM(rare)"}],
                "answerable_metrics": [*_PACK["answerable_metrics"], "TOTAL_RARE"]}
        self.world = AdminWorld(self, pack=pack, confirmed=False, extra_sql=("ALTER TABLE sale ADD COLUMN rare INTEGER",
                                                                  "UPDATE sale SET rare = id WHERE id <= 2"))
        self.store = self.world.app.store

    def _review(self) -> dict:
        return sr.read_reviews(self.store, self.store.active_generation())[SRC]

    def _accepted(self) -> dict:
        with self.store.reader_for(self.store.active_generation()) as reader:
            return sr.accepted(reader.read_items(), SRC)

    def _confirm(self, client, fingerprint: str, headers=_POST):
        return client.post("/admin/data/confirm", data={"fingerprint": fingerprint, "csrf_token": client.cookies.get("csrf", "")},
                           headers=headers)

    def test_every_route_is_guarded(self) -> None:
        fingerprint = self._review()["fingerprint"]
        anonymous = self.world.client()
        self.assertEqual(anonymous.get("/admin/data", headers=_HOST).headers.get("location"), "/login")
        anonymous.get("/login", headers=_HOST)
        self.assertEqual(self._confirm(anonymous, fingerprint).headers.get("location"), "/login")
        user = self.world.signed_in("ann")
        self.assertEqual(user.get("/admin/data", headers=_HOST).status_code, 403)
        self.assertEqual(self._confirm(user, fingerprint).status_code, 403)
        admin = self.world.signed_in("ada")
        self.assertEqual(self._confirm(admin, fingerprint, _EVIL).status_code, 403)
        other = self.world.signed_in("ada", computer="10.0.0.9")
        self.assertEqual(other.get("/admin/data", headers=_HOST).status_code, 403)
        self.assertEqual(self._confirm(other, fingerprint).status_code, 403)
        self.assertEqual(self._accepted(), {})  # nothing was confirmed

    def test_the_publish_page_asks_the_real_rights_of_the_real_tables(self) -> None:
        self.world.app.auth.grant_resource("admin", [SRC])
        self.world.knowledge._gate = self.world.app.parts()[0]  # noqa: SLF001 - as app_main wires it
        page = self.world.signed_in("ada").get("/admin/setup/publish", headers=_HOST)
        self.assertEqual(page.status_code, 200)

    def test_the_page_shows_columns_and_bindings_in_simple_words_and_no_values(self) -> None:
        admin = self.world.signed_in("ada")
        page = admin.get("/admin/data", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        review = self._review()
        for field, place in review["bindings"].items():
            self.assertIn(_text(self.world.app.svc, "UI-ADMIN-BINDING", field=field, place=place), page.text)
        self.assertIn("main.sale/rare", review["columns"])  # proposed, but nobody has decided on it: it counts as hidden
        self.assertNotIn("main.sale/rare", page.text)
        self.assertIn(_text(self.world.app.svc, "UI-ADMIN-DECIDE"), page.text)
        self.assertIn(_text(self.world.app.svc, "UI-ADMIN-PROTECTED-COLUMN", number=1), page.text)
        # one red button: what is recommended is accepted first, only then the proposal can be confirmed
        self.assertIn('action="/admin/data/recommended"', page.text)
        shown = self.world.knowledge.recommendation()["shown"]
        generation = str(self.store.active_generation())
        self.assertEqual(self.world.post(admin, "/admin/data/recommended",
                                         {"generation": generation, "shown": shown}).status_code, 303)
        self.assertIn(f'value="{self._review()["fingerprint"]}"', admin.get("/admin/data", headers=_HOST).text)
        for value in ("West", "East", "North"):  # data values of the source never appear
            self.assertNotIn(value, page.text)

    def test_an_admin_with_the_right_sees_the_name_of_an_undecided_column(self) -> None:
        self.world.app.auth.grant_resource("admin", [SRC])
        self.world.knowledge._gate = self.world.app.parts()[0]  # noqa: SLF001 - as app_main wires it
        page = self.world.signed_in("ada").get("/admin/data", headers=_HOST)
        self.assertIn("main.sale/rare", page.text)

    def test_the_button_does_not_confirm_what_is_not_on_the_page(self) -> None:
        admin = self.world.signed_in("ada")
        self.assertEqual(self._confirm(admin, self._review()["fingerprint"]).status_code, 303)
        self.assertEqual(self._accepted()["columns"], {})
        self.assertNotIn("rare", self._accepted()["bindings"])
        _gate, _entry, answers = self.world.app.parts()
        out = answers.ask("ann", "c", "What is the total rare?")
        self.assertIsNotNone(out.message_id, out)
        self.assertNotIn("3", _numbers(out.text), out)  # 1 + 2 is what the column holds
        page = admin.get("/admin/data", headers=_HOST)  # still listed after the confirmation
        self.assertIn(_text(self.world.app.svc, "UI-ADMIN-PROTECTED-COLUMN", number=1), page.text)

    def test_a_hidden_column_is_not_shown(self) -> None:
        generation = self.store.active_generation()
        names = sorted({*kb.read_hidden_names(self.store, generation), "refund_amount"})
        kb.republish(self.store, generation, add_files={kb.HIDDEN_NAMES_FILE: json.dumps(names).encode("utf-8")})
        page = self.world.signed_in("ada").get("/admin/data", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("refund_amount", page.text)

    def test_one_button_confirms_and_the_number_is_answered(self) -> None:
        admin = self.world.signed_in("ada")
        admin.get("/admin/data", headers=_HOST)
        sent = self._confirm(admin, self._review()["fingerprint"])
        self.assertEqual((sent.status_code, sent.headers.get("location")), (303, "/admin/data"))
        self.assertEqual(self._accepted().get("fingerprint"), self._review()["fingerprint"])
        _gate, _entry, answers = self.world.app.parts()
        out = answers.ask("ann", "c", _AMOUNT_Q)
        self.assertIn(self.world.app.total("sale", "amount"), _numbers(out.text), out)
        page = admin.get("/admin/data", headers=_HOST)
        self.assertNotIn('action="/admin/data/confirm"', page.text)  # the source review is done
        self.assertIn("<h3>Please decide", page.text)  # one link still waits, so the page does not say "nothing to confirm"
        self.assertNotIn(_text(self.world.app.svc, "UI-ADMIN-DATA-NOTHING"), page.text)
        actions = [(k, d.get("action"), d.get("target")) for k, d in self.world.audit() if k == "admin_action"]
        self.assertIn(("admin_action", "data_confirm", SRC), actions)

    def test_the_admin_says_all_the_data_is_there_and_takes_it_back(self) -> None:
        admin = self.world.signed_in("ada")
        page = admin.get("/admin/data", headers=_HOST).text
        self.assertIn('id="complete"', page)
        self.assertEqual(self.world.knowledge.completeness(), "open")
        shown = dict(re.findall('<input type="hidden" name="(t:[^"]+)" value="([^"]*)">', page))  # the tables it names
        self.assertEqual(self.world.post(admin, "/admin/data/complete", {"complete": "yes", **shown}).status_code, 303)
        self.assertEqual(self.world.knowledge.completeness(), "complete")
        self.assertEqual(self.world.post(admin, "/admin/data/complete", {"complete": ""}).status_code, 303)
        self.assertEqual(self.world.knowledge.completeness(), "open")

    def test_a_proposal_that_changed_meanwhile_is_not_confirmed(self) -> None:
        admin = self.world.signed_in("ada")
        sent = self._confirm(admin, "not-what-the-admin-saw")
        self.assertEqual(sent.status_code, 409)
        self.assertIn(_text(self.world.app.svc, "UI-ADMIN-DATA-CHANGED"), sent.text)
        self.assertEqual(self._accepted(), {})

    def test_the_one_button_hands_over_the_generation_of_the_page(self) -> None:
        admin = self.world.signed_in("ada")
        with mock.patch.object(self.world.knowledge, "accept_all", return_value=2) as accept:
            sent = self.world.post(admin, "/admin/data/recommended", {"generation": "7", "shown": "the-list"})
        self.assertEqual(sent.status_code, 303)
        accept.assert_called_once_with("7", "the-list", by="ada")

    def test_every_recommended_item_is_named_on_the_page(self) -> None:
        page = self.world.signed_in("ada").get("/admin/data", headers=_HOST).text
        named = self.world.knowledge.recommendation()
        for _table, name, _choice, _type in named["columns"]:
            self.assertIn(name, page)
        for start, goal in named["ways"]:
            self.assertIn(f"from {links_view.words(start)} to {links_view.words(goal)}", page)
        self.assertIn("Look at the details", page)  # one closed fold holds every item, no second fold inside it
        self.assertIn(f'name="shown" value="{named["shown"]}"', page)

    def test_the_one_button_for_everything_is_at_the_top_of_the_page_once(self) -> None:
        page = self.world.signed_in("ada").get("/admin/data", headers=_HOST).text
        self.assertEqual(page.count('action="/admin/data/recommended"'), 1)
        self.assertLess(page.index('action="/admin/data/recommended"'), page.index('id="links"'))
        self.assertIn("Accept all recommended", page)


if __name__ == "__main__":
    unittest.main()
