"""pages3: a yes counts only for what the admin saw. Every collective button sends what was shown; something new or changed
since is not included and is asked again. Through the app's own pages, build and settings."""

from __future__ import annotations

import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from autorag import app_main
from autorag.engine import answer_loop as al
from autorag.engine import plan_way
from autorag.engine.ai_path import stored_choice
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_app8_admin_users as tu
from autorag.tests import test_run_links_page as tl
from autorag.tests.test_nokeys_links import _same_names



class Rights(unittest.TestCase):
    def test_all_tables_grants_only_what_the_page_showed(self) -> None:
        world = tu.AdminWorld(self)
        world.app.auth.ensure_role("clerk")
        world.app.auth.revoke_resource("analyst", [tu.SRC])  # a right on the whole source would include a new table
        admin = world.signed_in("ada")
        page = admin.get("/admin/users", headers=tu._HOST).text  # noqa: SLF001
        for path in tu._TABLES:  # noqa: SLF001 - the form carries what it showed
            self.assertIn(f'name="s:{path}"', page)
        shown = {f"s:{path}": "1" for path in tu._TABLES}  # noqa: SLF001
        visit = f"{tu.SRC}/visit"
        more = [*world.knowledge.resources(), (visit, "visit")]
        with mock.patch.object(world.knowledge, "resources", return_value=more):  # an update added a table meanwhile
            sent = world.post(admin, "/admin/rights", {"role": "clerk", "all_source": tu.SRC, **shown})
            allowed = {res for r, res, effect in world.app.auth.policy_snapshot()[2] if r == "clerk" and effect == "allow"}
            self.assertEqual(allowed, tu._TABLES)  # noqa: SLF001
            self.assertEqual(sent.headers["location"], "/admin/users?new=1")
            again = admin.get(sent.headers["location"], headers=tu._HOST).text  # noqa: SLF001
            self.assertIn("1 table is new since you opened this page: look again", again)
            self.assertIn("1 new table without rights: visit", again)


class Links(unittest.TestCase):
    def _ready(self) -> "tl._Ready":
        with mock.patch.object(tl, "_shop", _same_names):
            return tl._Ready(self)  # noqa: SLF001

    def test_an_unlikely_link_is_never_accepted_with_the_recommended_ones(self) -> None:
        ready = self._ready()

        def all_weak(_self, _build, _generation, rows) -> None:
            for row in rows:
                row["weak"], row["listed"] = True, False

        with mock.patch.object(app_main.AdminKnowledge, "_free_text_links", all_weak):
            named = ready.admin.recommendation()
            self.assertFalse(named["links"])
            before = {r["reference"]: r["state"] for r in ready.data()["links"]}
            ready.admin.accept_all(str(ready.data()["generation"]), named["shown"], by="ada")
            self.assertEqual({r["reference"]: r["state"] for r in ready.data()["links"]}, before)

    def test_one_press_leaves_no_way_behind_that_the_links_bring(self) -> None:
        ready = tl._Ready(self)  # noqa: SLF001 - two declared ways from orders to lands
        named = ready.admin.recommendation()
        self.assertTrue(named["ways"])
        self.assertIsInstance(ready.admin.accept_all(str(ready.data()["generation"]), named["shown"], by="ada"), int)
        self.assertEqual(ready.admin.recommendation()["ways"], [])

    def test_a_list_other_than_the_one_shown_stores_nothing(self) -> None:
        ready = self._ready()
        generation = str(ready.data()["generation"])
        self.assertEqual(ready.admin.accept_all(generation, "another list", by="ada"), "UI-LINKS-CHANGED")
        self.assertEqual(str(ready.data()["generation"]), generation)


class Completeness(unittest.TestCase):
    def _said(self) -> "tl._Ready":
        ready = tl._Ready(self)  # noqa: SLF001
        asked = ready.admin.completeness_asked()
        self.assertTrue(asked["open"])
        self.assertEqual(ready.admin.set_completeness(True, by="ada", shown=asked["open"]), "saved")
        self.assertEqual(ready.admin.completeness(), "complete")
        return ready

    def _change(self, ready, sql: str) -> list[str]:
        with sqlite3.connect(ready.world.db) as conn:
            conn.execute(sql)
        ready.world.build()
        return [name for name, _mark in ready.admin.completeness_asked()["open"]]

    def test_more_rows_ask_nothing(self) -> None:
        ready = self._said()
        self.assertEqual(self._change(ready, "INSERT INTO orders VALUES (9001, 1, 1, 5)"), [])

    def test_a_new_table_is_asked_again_and_only_it(self) -> None:
        ready = self._said()
        self.assertEqual(self._change(ready, "CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, note TEXT)"), ["visits"])

    def test_clearly_fewer_rows_ask_again_for_that_table(self) -> None:
        ready = self._said()
        self.assertEqual(self._change(ready, "DELETE FROM orders WHERE order_id > 270"), [])  # a tenth: an ordinary day
        self.assertEqual(self._change(ready, "DELETE FROM orders WHERE order_id > 100"), ["orders"])

    def test_a_table_added_after_the_page_was_opened_is_not_covered(self) -> None:
        ready = tl._Ready(self)  # noqa: SLF001
        shown = ready.admin.completeness_asked()["open"]
        self.assertEqual(self._change(ready, "CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, note TEXT)")[-1], "visits")
        self.assertEqual(ready.admin.set_completeness(True, by="ada", shown=shown), "new:1")
        self.assertEqual([name for name, _mark in ready.admin.completeness_asked()["open"]], ["visits"])


class UsersThinking(unittest.TestCase):
    def test_the_switch_is_on_the_ai_page_and_off_by_default(self) -> None:
        world = tu.AdminWorld(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service = world.app.svc
        service.user_config_path = Path(folder.name) / "settings.yaml"
        from autorag.tests import test_admin_model_page as tm
        from autorag.ui.server import create_app
        from fastapi.testclient import TestClient

        _gate, _entry, answers = world.app.parts()
        app = create_app(service, world.app.auth, world.app.auth.codec, answers, admin=world.knowledge,
                         model_service=tm._ModelService())  # noqa: SLF001
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50302))
        client.get("/login", headers=tu._HOST)  # noqa: SLF001
        client.post("/login", data={"username": "ada", "password": tu._PASSWORD,  # noqa: SLF001
                                    "csrf_token": client.cookies["csrf"]}, headers=tu._POST)  # noqa: SLF001
        page = client.get("/admin/model", headers=tu._HOST).text  # noqa: SLF001
        self.assertIn('name="users_may_change"', page)
        self.assertIn('<option value="off" selected>', page.split('name="users_may_change"', 1)[1].split("</select>", 1)[0])
        form = {"answers_questions": "off", "plan_thinking": "automatic", "plan_wait_seconds": "90",
                "plan_think_wait_seconds": "45", "users_may_change": "on", "csrf_token": client.cookies["csrf"]}
        self.assertEqual(client.post("/admin/model/settings", data=form, headers=tu._POST).status_code, 303)  # noqa: SLF001
        self.assertIs(stored_choice(service, "users_may_change"), True)

    def test_the_users_own_choice_works_on_the_plan_path(self) -> None:
        def mode(may: bool, own: str | None, admin: str = "automatic") -> str:
            settings = types.SimpleNamespace(may_choose=may, policy=al.ThinkingPolicy("automatic", "deep", users_may_choose=may))
            planner = types.SimpleNamespace(thinking=lambda: settings)
            engine = types.SimpleNamespace(_tls=types.SimpleNamespace(thinking=own, planner=planner))
            way = plan_way.PlanWay.__new__(plan_way.PlanWay)
            way.engine = engine
            with mock.patch.object(plan_way.PlanWay, "_ai", return_value=admin):
                return way._mode()  # noqa: SLF001

        self.assertEqual([mode(True, own) for own in ("fast", "automatic", "deep")], ["off", "automatic", "always"])
        self.assertEqual(mode(False, "deep"), "automatic")  # not allowed: the admin's
        self.assertEqual(mode(True, None, "always"), "always")


if __name__ == "__main__":
    unittest.main()
