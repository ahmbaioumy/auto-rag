"""The data page of the new way: the published joined table. An invented map that is not about telephone calls."""
from __future__ import annotations

import datetime as dt
import html
import re
import unittest
from types import SimpleNamespace as N

from autorag.engine import core_options, finished_layer
from autorag.engine.execution_map import ALL, ApprovedMap, Readiness
from autorag.tests.test_app6_integrated import _PACK
from autorag.tests.test_app8_admin_users import _HOST, AdminWorld
from autorag.ui import links_view
from autorag.ui.server import _text

UTC = dt.timezone.utc


def decided(who: str | None = "Mina"):
    return N(state="approved" if who else "proposed", actor_id=who,
             decided_at=dt.datetime(2026, 12, 1, tzinfo=UTC) if who else None)


def invented(columns: int = 120, months: int = 24):
    """(approved map, readiness, packages): orders of `months` months with `columns` columns. Column 0 was renamed in the
    second year, column 1 has another unit there and nobody confirmed it; one personal column."""
    starts = [dt.datetime(2024 + m // 12, m % 12 + 1, 1, tzinfo=UTC) for m in range(months + 1)]
    members = [N(table_id=f"t{m}", source_id="shop", state="approved", period_start=starts[m], period_end=starts[m + 1])
               for m in range(months)]
    names = [f"Order figure {i}" for i in range(columns)]
    if columns > 2:
        names[2] = "إجمالي المبيعات"
    canonical = [N(id=f"c{i}", name=name, unit="USD", meaning="Amount of an order", decision=decided())
                 for i, name in enumerate(names)]
    mappings, packages = [], []
    for m in range(months):
        inside = []
        for i in range(columns):
            written = f"field_{i}" if i or m < 12 else "renamed_field"
            scale = "100" if i == 1 and m >= 12 else "1"
            codes = [N(source=N(lexical="A"), meaning="accepted <b>")] if i == 0 else []
            mappings.append(N(table_id=f"t{m}", canonical_column_id=f"c{i}", source_column_id=f"t{m}.{i}", scale=scale,
                              codes=codes, decision=decided(None if i == 1 and m >= 12 else "Mina")))
            inside.append(N(resource=N(id=f"t{m}.{i}", name=written), privacy="public"))
        inside.append(N(resource=N(id=f"t{m}.p", name="Buyer phone"), privacy="private"))
        packages.append(N(resource_id=f"t{m}", payload_kind="TABLE", payload=N(columns=inside)))
    group = N(name="Orders", members=members, columns=canonical, mappings=mappings)
    approved = ApprovedMap(map=N(group=group), table_name="Orders")
    ready = Readiness(date_column_id="day", columns={c.id: c.name for c in canonical})
    whole = (starts[0].date(), starts[months].date())
    ready.proven = {key: [whole] for key in ["day", *ready.columns]}
    if columns > 1:
        ready.block("c1", (starts[12].date(), starts[months].date()), "mapping_open", "The unit is not confirmed.")
    ready.block(ALL, None, "note", "One order list is <script>alert(1)</script> not approved.")
    return approved, ready, packages


class Facts(unittest.TestCase):
    def test_names_units_confirmations_and_blocks_come_from_the_map_and_the_readiness(self):
        found = finished_layer.facts(*invented(columns=4))
        first, second = found["columns"][0], found["columns"][1]
        self.assertEqual([m["source"] for m in first["months"]], ["field_0"] * 12 + ["renamed_field"] * 12)
        self.assertEqual(first["months"][0]["codes"], [["A", "accepted <b>"]])
        self.assertEqual((second["months"][23]["factor"], second["months"][23]["by"]), ("100", ""))
        self.assertEqual(first["months"][0]["by"], "Mina")
        self.assertEqual(found["private"], ["Buyer phone"])
        self.assertEqual(found["blocks"][0]["span"], [])
        self.assertEqual(second["open"], [{"reason": "The unit is not confirmed.", "span": ["2025-01-01", "2025-12-31"]}])
        self.assertEqual(first["usable"], [])  # the whole-table block stops every column

    def test_the_page_groups_months_and_escapes_every_name(self):
        approved, ready, packages = invented()
        ready.blocks = [b for b in ready.blocks if b.column_id != ALL]
        found = finished_layer.facts(approved, ready, packages)
        say = lambda key, **values: _text(N(get_message=_missing), key, **values)  # noqa: E731
        page = links_view.finished_layer_section(found, say)
        self.assertEqual(page.count('class="layer-column"'), 120)
        self.assertIn('class="layer-table"', page)
        self.assertIn('data-table="Orders"', page)
        self.assertIn('data-column-count="120"', page)
        self.assertIn('type="search"', page)
        start = page.index('class="layer-table"')
        self.assertIn("open data-close>", page[start:page.index("<summary", start)])  # closed only by the script
        self.assertLess(page.index('data-column="Order figure 1"'), start)  # needs attention: never in the closed list
        self.assertGreater(page.index('data-column="Order figure 0"'), start)
        self.assertIn('<div class="layer-search-box" hidden>', page)  # no search box that can not answer
        self.assertIn('src="/static/lists.js"', page)
        self.assertIn("إجمالي المبيعات", page)
        self.assertNotIn("<b>", page)
        first = page[page.index('data-column="Order figure 0"'):]
        first = first[:first.index("</details>")]
        self.assertEqual(first.count("<tr><td>"), 2)  # 24 months, two lines: before and after the new name
        self.assertIn("2024-01 – 2024-12", first)
        self.assertIn("renamed_field", first)
        self.assertIn("Need your attention (1)", page)
        self.assertIn("multiplied by 100", page)
        self.assertIn("not confirmed", page)
        self.assertNotIn("AI understood", page)
        self.assertIn("0 columns", links_view.finished_layer_section(
            finished_layer.facts(*invented(columns=0)), say).replace('data-column-count="0"', "0 columns"))


def _missing(key, **values):
    raise KeyError(key)


class DataPage(unittest.TestCase):
    def test_the_data_page_shows_the_published_table_only_in_the_new_way(self):
        world = AdminWorld(self, pack=_PACK)
        admin = world.signed_in("ada")
        settings = world.app.svc.settings_file()
        approved, ready, packages = invented()
        finished_layer.save(settings, finished_layer.facts(approved, ready, packages))
        old = admin.get("/admin/data", headers=_HOST)
        self.assertEqual(old.status_code, 200)
        self.assertNotIn("finished-layer", old.text)
        core_options.write(core_options.options_file(settings), {"build_route.new_build": True})
        new = admin.get("/admin/data", headers=_HOST)
        self.assertEqual(new.status_code, 200)
        words = html.unescape(re.sub(r"<[^>]*>", " ", new.text))
        self.assertIn("What is in your joined table", words)
        self.assertIn("Private columns", words)
        self.assertIn("Buyer phone", words)
        self.assertNotIn("<script>alert(1)</script>", new.text)
        self.assertNotIn("BUILD-M-", new.text)
        self.assertEqual(world.signed_in("ann").get("/admin/data", headers=_HOST).status_code, 403)


if __name__ == "__main__":
    unittest.main()
