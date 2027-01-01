"""WO-APP8 A3: the admin page for users and rights. Untested when written (builder runs no tests).

RED FIRST: there was no page or command to create users or grant rights; the rehearsal created its user through AuthStore.
Real parts: the integrated test app (real build on SQLite, real AuthStore with its audit store, real web routes); the admin is a
user of the seeded admin role. Every admin route is checked for: not signed in, a normal user, a wrong origin, another computer."""

from __future__ import annotations

import json
import sqlite3
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from autorag import app_main
from autorag.engine import app_sources
from autorag.tests.test_app6_integrated import SRC, _App, _PASSWORD
from autorag.ui.server import _text, create_app

_HOST = {"Host": "127.0.0.1:8000"}
_POST = {**_HOST, "Origin": "http://127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}
_EVIL = {**_POST, "Origin": "http://evil.example"}
_TEMP = "Temporary password 12"

GET_ROUTES = ("/admin", "/admin/users")
POST_ROUTES = {
    "/admin/users/create": {"username": "neo", "role": "user", "temporary_password": _TEMP},
    "/admin/users/first": {"username": "neo", "role": "staff", "temporary_password": _TEMP},
    "/admin/users/reset": {"username": "ann", "temporary_password": _TEMP},
    "/admin/users/block": {"username": "ann"},
    "/admin/roles/create": {"role": "viewers"},
    "/admin/rights": {"role": "clerk", f"r:{SRC}/refund": "on"},
    "/admin/users/import": {"csv": "username,role,temporary_password\nzed,user," + _TEMP},
}

_TABLES = {f"{SRC}/invoice", f"{SRC}/refund", f"{SRC}/sale"}
_SAW = {f"s:{path}": "1" for path in _TABLES}  # the hidden fields of the rights form: the tables it showed


class AdminWorld:
    def __init__(self, case: unittest.TestCase, *, confirmed: bool = True, extra_sql: tuple[str, ...] = (), pack: dict | None = None) -> None:
        self.app = _App(case)
        self.app.pack = pack or self.app.pack
        with sqlite3.connect(self.app.db) as conn:  # before the build: more data in the source
            for statement in extra_sql:
                conn.execute(statement)
        self.app.build()
        if confirmed:
            self.app.confirm_review()
        self.app.auth.create_user("ada", _PASSWORD, roles=("admin",), must_change=False)  # the seeded admin role
        _gate, _entry, answers = self.app.parts()
        self.knowledge = app_main.AdminKnowledge(self.app.store, SRC, self.app.svc)
        web = create_app(self.app.svc, self.app.auth, self.app.auth.codec, answers, admin=self.knowledge)
        web.state.bound_port = 8000
        self.web = web
        self.case = case

    def client(self, computer: str = "127.0.0.1") -> TestClient:
        return TestClient(self.web, base_url="http://127.0.0.1:8000", follow_redirects=False, client=(computer, 50300))

    def signed_in(self, user: str, computer: str = "127.0.0.1") -> TestClient:
        client = self.client(computer)
        client.get("/login", headers=_HOST)
        sent = client.post("/login", data={"username": user, "password": _PASSWORD, "csrf_token": client.cookies["csrf"]}, headers=_POST)
        self.case.assertEqual(sent.status_code, 303, sent.text[:300])
        return client

    def post(self, client: TestClient, route: str, data: dict[str, str], headers: dict[str, str] = _POST):
        return client.post(route, data={**data, "csrf_token": client.cookies.get("csrf", "")}, headers=headers)

    def audit(self) -> list[tuple[str, dict]]:
        with sqlite3.connect(self.app.root / "audit.sqlite") as conn:
            return [(str(k), json.loads(d or "{}")) for k, d in conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id")]


class EveryRouteIsGuarded(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self)

    def test_not_signed_in_goes_to_sign_in(self) -> None:
        client = self.world.client()
        for route in GET_ROUTES:
            self.assertEqual(client.get(route, headers=_HOST).headers.get("location"), "/login", route)
        client.get("/login", headers=_HOST)
        for route, data in POST_ROUTES.items():
            page = self.world.post(client, route, data)
            self.assertEqual((page.status_code, page.headers.get("location")), (303, "/login"), route)
        self.assertNotIn("neo", [u for u, *_ in self.world.app.auth.policy_snapshot()[1]])

    def test_a_normal_user_is_refused(self) -> None:
        client = self.world.signed_in("ann")
        for route in GET_ROUTES:
            self.assertEqual(client.get(route, headers=_HOST).status_code, 403, route)
        for route, data in POST_ROUTES.items():
            self.assertEqual(self.world.post(client, route, data).status_code, 403, route)
        self.assertNotIn("neo", [u for u, *_ in self.world.app.auth.policy_snapshot()[1]])

    def test_a_wrong_origin_is_refused(self) -> None:
        client = self.world.signed_in("ada")
        for route, data in POST_ROUTES.items():
            self.assertEqual(self.world.post(client, route, data, _EVIL).status_code, 403, route)
            self.assertEqual(client.post(route, data={**data, "csrf_token": "forged"}, headers=_POST).status_code, 403, route)
        self.assertNotIn("neo", [u for u, *_ in self.world.app.auth.policy_snapshot()[1]])

    def test_another_computer_is_refused(self) -> None:
        client = self.world.signed_in("ada", computer="10.0.0.7")
        for route in GET_ROUTES:
            self.assertEqual(client.get(route, headers=_HOST).status_code, 403, route)
        for route, data in POST_ROUTES.items():
            self.assertEqual(self.world.post(client, route, data).status_code, 403, route)


class UsersAndRights(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self)
        self.admin = self.world.signed_in("ada")

    def test_admin_home_uses_the_shared_six_step_states_in_order(self) -> None:
        page = self.admin.get("/admin", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Set up your assistant", page.text)
        names = ["Choose the AI", "Connect your data", "Build the knowledge", "Connect and check",
                 "Plan the updates", "Users and publish"]
        places = [page.text.index(f"{number}. {name} <span") for number, name in enumerate(names, 1)]
        self.assertEqual(places, sorted(places))
        self.assertEqual(page.text.count('class="button-link"'), 1)
        self.assertGreater(page.text.count('class="secondary" disabled'), 0)
        for path in ("/admin/users", "/admin/data", "/admin/sources", "/admin/update", "/admin/model"):
            self.assertIn(f'href="{path}"', page.text)
        self.assertNotIn('href="/admin/check"', page.text)
        self.assertNotIn('2. Connect your data <span class="mark done">Done</span>', page.text)

    def test_live_source_facts_do_not_replace_a_recorded_step_success(self) -> None:
        sources = mock.Mock(active_id=mock.Mock(return_value=SRC),
                            selected_for=mock.Mock(return_value=[app_sources.NO_TABLES_SELECTED]))
        with mock.patch.object(self.world.web.state.admin_context, "sources", sources):
            page = self.admin.get("/admin", headers=_HOST).text
        self.assertNotIn('2. Connect your data <span class="mark done">Done</span>', page)

    def test_the_page_lists_users_and_one_box_per_source_and_table(self) -> None:
        page = self.admin.get("/admin/users", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        for user in ("ada", "ann", "cid"):
            self.assertIn(user, page.text)
        for resource in (f"{SRC}/sale", f"{SRC}/refund"):
            self.assertIn(f'name="r:{resource}"', page.text)
        self.assertNotIn(f'name="r:{SRC}"', page.text)  # a right on the whole source would include tables added later
        self.assertIn("<label", page.text)
        self.assertIn("All tables of this source", page.text)
        self.assertIn("Allow sale", page.text)

    def test_a_new_user_gets_a_temporary_password_and_must_change_it(self) -> None:
        page = self.world.post(self.admin, "/admin/users/create", POST_ROUTES["/admin/users/create"])
        self.assertEqual(page.status_code, 303)
        self.assertTrue(self.world.app.auth.must_change_password("neo"))
        client = self.world.client()
        client.get("/login", headers=_HOST)
        sent = client.post("/login", data={"username": "neo", "password": _TEMP, "csrf_token": client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(sent.headers.get("location"), "/password-change")
        self.assertIn(("admin_action", "user_create", "neo"), self._actions())

    def test_reset_forces_a_change_and_block_stops_sign_in(self) -> None:
        self.assertEqual(self.world.post(self.admin, "/admin/users/reset", POST_ROUTES["/admin/users/reset"]).status_code, 303)
        self.assertTrue(self.world.app.auth.must_change_password("ann"))
        self.assertEqual(self.world.post(self.admin, "/admin/users/block", {"username": "ann"}).status_code, 303)
        users = {u: active for u, active, _ in self.world.app.auth.policy_snapshot()[1]}
        self.assertFalse(users["ann"])
        self.assertTrue({("admin_action", "user_reset", "ann"), ("admin_action", "user_block", "ann")} <= set(self._actions()))

    def test_the_last_admin_can_not_be_blocked(self) -> None:
        page = self.world.post(self.admin, "/admin/users/block", {"username": "ada"})
        self.assertEqual(page.status_code, 409)
        self.assertIn("error-card", page.text)
        users = {u: active for u, active, _ in self.world.app.auth.policy_snapshot()[1]}
        self.assertTrue(users["ada"])

    def _allowed(self, role: str = "clerk") -> set[str]:
        return {path for r, path, effect in self.world.app.auth.policy_snapshot()[2] if r == role and effect == "allow"}

    def test_rights_page_offers_source_wide_grant_and_hidden_column_notice(self) -> None:
        page = self.admin.get("/admin/users", headers=_HOST)
        self.assertIn(f'name="all_source" value="{SRC}"', page.text)
        self.assertIn("All tables of this source", page.text)
        self.assertIn("Hidden and personal columns stay hidden", page.text)

    def test_source_button_grants_exactly_the_tables_of_this_source(self) -> None:
        result = self.world.post(self.admin, "/admin/rights", {"role": "clerk", "all_source": SRC, **_SAW})
        self.assertEqual(result.status_code, 303)
        self.assertEqual(self._allowed(), _TABLES)
        self.assertEqual(self.world.signed_in("ann").get("/admin/users", headers=_HOST).status_code, 403)

    def test_an_older_right_on_the_whole_source_becomes_rights_on_its_tables(self) -> None:
        self.world.app.auth.grant_resource("clerk", [SRC])
        page = self.admin.get("/admin/users", headers=_HOST).text
        role = page.split("<summary>Role clerk:", 1)[1].split("<details", 1)[0]  # the folded role, its table boxes
        self.assertEqual(role.count(" checked"), len(_TABLES))
        self.world.post(self.admin, "/admin/rights", {"role": "clerk", **{f"r:{path}": "on" for path in _TABLES}})
        self.assertEqual(self._allowed(), _TABLES)

    def test_a_table_that_comes_with_an_update_gets_no_right_and_is_named(self) -> None:
        self.world.app.auth.revoke_resource("analyst", [SRC])  # a right on the whole source would include the new table
        self.assertNotIn("new table", self.admin.get("/admin/users", headers=_HOST).text)
        self.world.post(self.admin, "/admin/rights", {"role": "clerk", "all_source": SRC, **_SAW})
        self.assertNotIn("new table", self.admin.get("/admin/users", headers=_HOST).text)
        more = [*self.world.knowledge.resources(), (f"{SRC}/visit", "visit")]
        with mock.patch.object(self.world.knowledge, "resources", return_value=more):
            self.assertIn("1 new table without rights: visit", self.admin.get("/admin/users", headers=_HOST).text)
            self.assertNotIn(f"{SRC}/visit", self._allowed())
            self.world.post(self.admin, "/admin/rights", {"role": "clerk", "all_source": SRC, **_SAW, f"s:{SRC}/visit": "1"})
            self.assertIn(f"{SRC}/visit", self._allowed())
            self.assertNotIn("new table", self.admin.get("/admin/users", headers=_HOST).text)

    def test_boxes_grant_and_take_away_rights(self) -> None:
        auth = self.world.app.auth
        page = self.world.post(self.admin, "/admin/rights", {"role": "clerk", f"r:{SRC}/sale": "on", f"r:{SRC}/refund": "on"})
        self.assertEqual(page.status_code, 303)
        rules = {(r, res) for r, res, effect in auth.policy_snapshot()[2] if effect == "allow"}
        self.assertTrue({("clerk", f"{SRC}/sale"), ("clerk", f"{SRC}/refund")} <= rules)
        self.world.post(self.admin, "/admin/rights", {"role": "clerk", f"r:{SRC}/refund": "on"})  # the sale box unticked
        rules = {(r, res) for r, res, effect in auth.policy_snapshot()[2] if effect == "allow"}
        self.assertNotIn(("clerk", f"{SRC}/sale"), rules)
        self.assertIn(("clerk", f"{SRC}/refund"), rules)
        self.assertIn(("admin_action", "rights_change", "clerk"), self._actions())

    def test_a_box_outside_the_knowledge_layer_is_ignored(self) -> None:
        self.world.post(self.admin, "/admin/rights", {"role": "clerk", "r:other_source/secret_table": "on"})
        rules = {res for _r, res, _e in self.world.app.auth.policy_snapshot()[2]}
        self.assertNotIn("other_source/secret_table", rules)

    def test_a_role_and_a_csv_import(self) -> None:
        self.assertEqual(self.world.post(self.admin, "/admin/roles/create", {"role": "viewers"}).status_code, 303)
        self.assertEqual(self.world.post(self.admin, "/admin/users/import", POST_ROUTES["/admin/users/import"]).status_code, 303)
        self.assertTrue(self.world.app.auth.must_change_password("zed"))
        bad = self.world.post(self.admin, "/admin/users/import", {"csv": "name,role\nx,user"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn(_text(self.world.app.svc, "UI-CSV-HEADER"), bad.text)
        self.assertIn(("admin_action", "role_create", "viewers"), self._actions())

    def _actions(self) -> list[tuple[str, str, str]]:
        return [(kind, str(d.get("action")), str(d.get("target"))) for kind, d in self.world.audit() if kind == "admin_action"]


if __name__ == "__main__":
    unittest.main()
