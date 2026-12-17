"""WO-G3-KNOW S4 item 3: owner-readable static knowledge report (D9), built on the G2 safe-HTML helpers. Temp folders only; sockets blocked (P1)."""

from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from autorag.engine import discovery_report as dr
from autorag.engine.discovery_report import html_text
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard
from autorag.tests import test_core_purity, test_g3_import as imp

_HIDDEN_NAMES = ("store_costs", "account_users", "cost_amount", "login_name", "valid_to")
_GUARD: object | None = None


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)


_FIXTURE: list[km.KnowledgeItem] = []


def _fixture_items() -> list[km.KnowledgeItem]:
    if not _FIXTURE:
        _FIXTURE.extend(imp._run().items)
    return _FIXTURE


def _item(item_id: str, subject: str = "s", **over: object) -> km.KnowledgeItem:
    base: dict[str, object] = dict(
        item_id=item_id, kind="measure", subject=subject, authority="installed_pack", owner="system", trust_level="verified",
        source=km.ItemSource(kind="pack", locator="packs/p.yaml"), provenance=km.Provenance(item_sha256="0" * 64),
    )
    base.update(over)
    return km.KnowledgeItem(**base)  # type: ignore[arg-type]


class TestEscaping(unittest.TestCase):
    def test_markup_in_item_text_is_inert(self) -> None:
        evil = "<script>alert(1)</script>"
        item = _item(
            "e1", subject=evil, scope={evil: evil}, source=km.ItemSource(kind=evil, locator=evil),
            grain=km.Grain(keys=[evil], time_grain=evil),
        )
        page = kp.render_report([item])
        self.assertNotIn(evil, page)
        self.assertNotIn("<script", page.lower())
        parser = _Tags()
        parser.feed(page)
        self.assertNotIn("script", parser.tags)
        self.assertIn("&lt;script&gt;", page)

    def test_it_uses_the_g2_escaper_and_element_helper(self) -> None:
        self.assertIs(kp.html_text, dr.html_text)
        self.assertIs(kp._el, dr._el)


class TestHiddenNames(unittest.TestCase):
    def test_no_hidden_object_name_appears_anywhere_in_the_report(self) -> None:
        items = _fixture_items()
        self.assertTrue(any(i.content.get("hidden_refs") for i in items), "fixture must contain hidden items")
        page = kp.render_report(items)
        for name in _HIDDEN_NAMES:
            self.assertNotIn(name, page, name)
            self.assertNotIn(name.upper(), page)


class TestContent(unittest.TestCase):
    def test_every_item_shows_source_scope_dates_grain_authority_and_status_in_plain_words(self) -> None:
        item = _item(
            "c1", subject="revenue", scope={"region": "north"}, effective_from=dt.date(2025, 1, 1), effective_to=dt.date(2026, 1, 1),
            grain=km.Grain(keys=["store"], time_grain="month"), authority="verified_admin",
        )
        page = kp.render_report([item])
        for text in (
            "revenue", get_message("MSG-KRP-SRC-pack", locator="packs/p.yaml"),
            get_message("MSG-KRP-SCOPE-part", key="region", value="north"),
            get_message("MSG-KNW-02-RANGE", start="2025-01-01", end="2026-01-01"),
            get_message("MSG-KRP-GRAIN-keys", keys="store"), get_message("MSG-KRP-GRAIN-time", time_grain="month"),
            get_message("MSG-KRP-AUTH-verified_admin"), get_message("MSG-KRP-STATUS-current"),
        ):
            self.assertIn(text, page)

    def test_open_ranges_and_no_scope_use_their_words(self) -> None:
        page = kp.render_report([_item("o1", effective_from=dt.date(2025, 3, 1)), _item("o2", effective_to=dt.date(2025, 3, 1))])
        self.assertIn(get_message("MSG-KNW-02-OPEN", start="2025-03-01"), page)
        self.assertIn(get_message("MSG-KNW-02-UNTIL", end="2025-03-01"), page)
        self.assertIn(get_message("MSG-KRP-SCOPE-all"), page)
        self.assertIn(get_message("MSG-KRP-DATES-none"), kp.render_report([_item("o3")]))

    def test_admin_conflict_and_untraceable_items_are_listed_with_their_status(self) -> None:
        conflict = _item("a1", subject="clash_subject", admin_conflict=True, authority="verified_admin", owner="admin")
        lost = _item("u1", subject="lost_subject", traceable=False, source=None, provenance=None)
        page = kp.render_report([conflict, lost, _item("ok1", subject="fine_subject")])
        attention = page.split('id="attention"', 1)[1].split("<section", 1)[0]
        self.assertIn("clash_subject", attention)
        self.assertIn("lost_subject", attention)
        self.assertNotIn("fine_subject", attention)
        self.assertIn(get_message("MSG-KRP-STATUS-admin_conflict"), attention)
        self.assertIn(get_message("MSG-KRP-STATUS-untraceable"), attention)
        self.assertIn(get_message("MSG-KRP-SRC-none"), page)

    def test_row_ratio_average_is_shown_as_average_of_per_row_ratios(self) -> None:
        flagged = _item("r1", subject="ratio_subject", content={"row_ratio_average": True})
        plain = _item("r2", subject="plain_subject", content={"row_ratio_average": False})
        self.assertEqual(get_message("MSG-KRP-ROWRATIO"), "average of per-row ratios")
        self.assertIn(get_message("MSG-KRP-ROWRATIO"), kp.render_report([flagged]))
        self.assertNotIn(get_message("MSG-KRP-ROWRATIO"), kp.render_report([plain]))

    def test_the_fixture_renders_every_item_once_and_an_empty_store_says_so(self) -> None:
        items = _fixture_items()
        page = kp.render_report(items)
        listed = page.split('id="items"', 1)[1]
        self.assertEqual(listed.count('<tr class="item'), len(items))
        for item in items:
            self.assertIn(html_text(item.subject), listed)
        self.assertIn(get_message("MSG-KRP-ITEMS-none"), kp.render_report([]))
        self.assertIn(get_message("MSG-KRP-ATT-none"), kp.render_report([_item("k1")]))

    def test_no_raw_message_id_or_leftover_placeholder_is_shown(self) -> None:
        css = str(ConfigService().engine_setting("discovery_report", "css"))
        page = kp.render_report(_fixture_items()).replace(css, "")
        self.assertNotIn("MSG-", page)
        self.assertNotIn("{", page)

    def test_page_structure_follows_the_config_sections_and_css(self) -> None:
        page = kp.render_report([_item("p1")])
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn(str(ConfigService().engine_setting("discovery_report", "css")), page)
        for section in ConfigService().engine_setting("knowledge_report", "sections"):
            self.assertIn(f'id="{section}"', page)


class TestDeterminism(unittest.TestCase):
    def test_the_same_items_always_give_the_same_page_whatever_the_scope_key_order(self) -> None:
        forward = _item("d1", scope={"region": "north", "channel": "web"}, grain=km.Grain(keys=["a", "b"]))
        backward = _item("d1", scope={"channel": "web", "region": "north"}, grain=km.Grain(keys=["a", "b"]))
        self.assertEqual(kp.render_report([forward]), kp.render_report([forward]))
        self.assertEqual(kp.render_report([forward]), kp.render_report([backward]))
        self.assertEqual(kp.render_report(_fixture_items()), kp.render_report(list(_fixture_items())))


class TestFileName(unittest.TestCase):
    def test_file_name_comes_from_the_knowledge_report_file_name_setting(self) -> None:
        default = str(ConfigService().load().get("knowledge.report_file_name"))
        self.assertEqual(default, "knowledge_report.html")
        with tempfile.TemporaryDirectory() as tmp:
            path = kp.write_report([_item("w1")], Path(tmp))
            self.assertEqual(path, Path(tmp) / default)
            self.assertIn("<!DOCTYPE html>", path.read_text(encoding="utf-8"))
            other = kp.write_report([_item("w1")], Path(tmp), file_name="owner_page.html")
            self.assertEqual(other.name, "owner_page.html")
            self.assertTrue(other.exists())

    def test_a_file_name_with_a_folder_part_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("..\\x.html", "a/b.html", ""):
                with self.assertRaises(ValueError, msg=bad) as ctx:
                    kp.write_report([_item("w1")], Path(tmp), file_name=bad)
                self.assertEqual(str(ctx.exception), get_message("MSG-KRP-FILENAME", name=bad))
                self.assertIn("Knowledge report file name", str(ctx.exception))


class TestPurity(unittest.TestCase):
    def test_module_has_no_network_import_and_no_hard_coded_word(self) -> None:
        src = (test_core_purity.ENGINE_DIR / "knowledge_report.py").read_text(encoding="utf-8")
        for banned in ("socket", "requests", "urllib", "http.client"):
            self.assertNotIn(f"import {banned}", src)
        for word in ("In use", "Everywhere", "Confirmed by an admin", "average of per-row ratios"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
