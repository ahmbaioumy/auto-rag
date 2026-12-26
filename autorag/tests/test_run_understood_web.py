"""run-layer L4: the page's routes in the really built app (needs the web framework: GitHub). Administrators only."""

from __future__ import annotations

import re
import unittest
from typing import Any

from autorag.tests.test_app6_integrated import _PACK
from autorag.tests.test_app8_admin_users import _HOST, _POST, AdminWorld


class UnderstoodRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self, pack=_PACK, confirmed=True)

    def _post(self, client: Any, path: str, **data: str) -> Any:
        return client.post(path, data={**data, "csrf_token": client.cookies.get("csrf", "")}, headers=_POST,
                           follow_redirects=False)

    def test_an_administrator_sees_the_page_without_values_and_changes_a_row_sentence(self) -> None:
        admin = self.world.signed_in("ada")
        page = admin.get("/admin/understood", headers=_HOST).text
        self.assertIn("This is what I understood", page)
        for value in ("West", "East", "North"):
            self.assertNotIn(value, page)
        self.assertIn('href="/admin/understood"', admin.get("/admin", headers=_HOST).text)
        generation = re.search(r'name="generation" value="(\d+)"', page).group(1)
        result = self._post(admin, "/admin/understood/change", generation=generation, subject="sale", row="one till slip")
        self.assertEqual(result.status_code, 303, result.text)
        self.assertIn("One row: one till slip", admin.get("/admin/understood", headers=_HOST).text)
        self.assertEqual(self._post(admin, "/admin/understood/change", generation=generation, subject="sale",
                                    row="x").status_code, 409)
        self.assertEqual(self._post(admin, "/admin/understood/learn").status_code, 303)

    def test_a_user_who_is_no_administrator_is_refused(self) -> None:
        user = self.world.signed_in("ann")
        self.assertEqual(user.get("/admin/understood", headers=_HOST).status_code, 403)
        for path in ("answer", "change", "learn"):
            self.assertEqual(self._post(user, "/admin/understood/" + path).status_code, 403)


if __name__ == "__main__":
    unittest.main()
