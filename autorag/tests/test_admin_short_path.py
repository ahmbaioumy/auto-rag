"""The short admin path (figures2): one form for the first user. Rights are shown before the press. (The one page of Build questions: test_build_review_pages.)"""
from __future__ import annotations

import re
import unittest
from html import unescape

from autorag.tests import test_build_review_pages as review
from autorag.tests.test_app8_admin_users import AdminWorld, _HOST, _TEMP


class FirstUser(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self)
        self.admin = self.world.signed_in("ada")

    def _users(self) -> str:
        return self.admin.get("/admin/users", headers=_HOST).text

    def test_one_form_with_every_table_marked_says_what_the_user_will_see(self) -> None:
        self.assertNotIn('action="/admin/users/first"', self._users())  # ann is a user already
        for name, *_ in self.world.app.auth.policy_snapshot()[1]:  # nobody but the administrator is left
            if name != "ada":
                self.world.app.auth.disable_user(name)
        page = self._users()
        form = page[page.index('action="/admin/users/first"'):]
        form = form[:form.index("</form>")]
        boxes = re.findall(r'<input type="checkbox" name="table:([^"]+)" value="1" checked>', form)
        source, *tables = [path for path, _label in self.world.knowledge.resources()]
        self.assertEqual([unescape(box) for box in boxes], tables)  # never the source itself
        self.assertIn("This user will see these tables:", form)
        shown = page
        while re.search(r"<details[^>]*>(?:(?!<details).)*?</details>", shown, flags=re.S):  # folded until opened
            shown = re.sub(r"<details[^>]*>(?:(?!<details).)*?</details>", "", shown, flags=re.S)
        self.assertEqual(review.red_buttons(shown), 1, shown)
        sent = self.world.post(self.admin, "/admin/users/first", {
            "username": "neo", "role": "staff", "temporary_password": _TEMP, "me": "1",
            **{"table:" + unescape(boxes[0]): "1", "table:" + source: "1"}})  # the source is not taken, even if sent
        self.assertEqual((sent.status_code, sent.headers.get("location")), (303, "/admin/setup/publish"), sent.text[:300])
        rules = {(role, resource) for role, resource, effect in self.world.app.auth.policy_snapshot()[2] if effect == "allow"}
        self.assertIn(("staff", unescape(boxes[0])), rules)
        self.assertEqual({resource for role, resource in rules if role == "staff"}, {unescape(boxes[0])})

    def test_the_role_of_an_administrator_is_refused(self) -> None:
        sent = self.world.post(self.admin, "/admin/users/first", {
            "username": "neo", "role": "admin", "temporary_password": _TEMP})
        self.assertEqual(sent.status_code, 400)
        self.assertNotIn("neo", [u for u, *_ in self.world.app.auth.policy_snapshot()[1]])
