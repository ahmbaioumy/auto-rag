"""run-rates36: the Rates page in the really built app: choose, try on the data, Yes; asked by name afterwards."""

from __future__ import annotations

import html
import re
import unittest
from typing import Any

from autorag.tests.test_app6_integrated import _PACK, SRC
from autorag.tests.test_app8_admin_users import _HOST, _POST, AdminWorld


class RatePage(unittest.TestCase):
    def setUp(self) -> None:
        self.world = AdminWorld(self, pack=_PACK, confirmed=True)

    def _post(self, client: Any, path: str, data: dict[str, str]) -> Any:
        return client.post(path, data={**data, "csrf_token": client.cookies.get("csrf", "")}, headers=_POST,
                           follow_redirects=False)

    def test_an_administrator_puts_a_rate_together_tries_it_and_says_yes(self) -> None:
        admin = self.world.signed_in("ada")
        self.assertIn('href="/admin/rates"', admin.get("/admin", headers=_HOST).text)
        page = admin.get("/admin/rates?table=sale", headers=_HOST).text
        generation = re.search(r'name="generation" value="(\d+)"', page).group(1)
        options = re.findall(r'<option value="([^"]+)"', page.split('name="top0_c0"', 1)[1].split("</select>", 1)[0])
        region = next(c for c in options if c == "zone")
        fields = {"table": "sale", "generation": generation, "name": "western share", "words": "west part", "percent": "1",
                  "top0_what": "*rows", "top0_c0": region, "top0_o0": "=", "top0_v0": "West", "bottom0_what": "*rows"}
        closed = html.unescape(self._post(admin, "/admin/rates/try", fields).text)
        self.assertIn("you need the right to see", closed)  # tried with the administrator's own rights only
        self.assertNotIn("Yes, use it", closed)
        self.world.app.auth.grant_resource("admin", [SRC])
        tried = self._post(admin, "/admin/rates/try", fields)
        self.assertEqual(tried.status_code, 200)
        shown = html.unescape(tried.text)
        self.assertIn("divided by the number of sale rows", shown)
        self.assertIn("Yes, use it", shown)
        self.assertRegex(shown, r"\d+\.\d\d%")
        bad = self._post(admin, "/admin/rates/try", {**fields, "top0_o0": ">"})
        self.assertNotIn("Yes, use it", bad.text)
        self.assertEqual(self._post(admin, "/admin/rates/save", fields).status_code, 303)
        listed = html.unescape(admin.get("/admin/rates", headers=_HOST).text)
        self.assertIn("western share", listed)
        self.assertIn("Stop using it", listed)

    def test_a_user_who_is_no_administrator_is_refused(self) -> None:
        user = self.world.signed_in("ann")
        self.assertEqual(user.get("/admin/rates", headers=_HOST).status_code, 403)
        for path in ("try", "save", "remove"):
            self.assertEqual(self._post(user, "/admin/rates/" + path, {}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
