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
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService, get_message
from autorag.testsupport import g3_netguard
from autorag.tests import test_core_purity, test_g3_import as imp, test_g3_store as store_tests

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


_AS_OF = dt.date(2025, 6, 1)
_FIXTURE: list[km.KnowledgeItem] = []


def _render(items: list[km.KnowledgeItem], **kw: object) -> str:
    kw.setdefault("hidden_names", ())
    return kp.render_report(items, as_of=_AS_OF, **kw)  # type: ignore[arg-type]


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
        page = _render([item])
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
        page = _render(items)
        for name in _HIDDEN_NAMES:
            self.assertNotIn(name, page, name)
            self.assertNotIn(name.upper(), page)


class TestContent(unittest.TestCase):
    def test_report_shows_business_meaning_and_the_as_of_date(self) -> None:
        item = _item(
            "rev", subject="revenue", content={"meaning": "Revenue before refunds", "unit": "AED"},
        )
        page = _render([item])
        self.assertIn("What it is", page)
        self.assertIn("Revenue before refunds", page)
        self.assertIn("Status as of 2025-06-01", page)

    def test_what_it_is_falls_back_to_unit_and_escaped_definition_text(self) -> None:
        item = _item("rev", subject="revenue", content={"unit": "AED", "formula": "revenue & <refunds>"})
        page = _render([item])
        self.assertIn("Unit: AED", page)
        self.assertIn("Definition: revenue &amp; &lt;refunds&gt;", page)

    def test_report_shows_generation_when_given(self) -> None:
        page = _render([_item("rev")], generation=7)
        self.assertIn("Knowledge generation 7", page)

    def test_rollback_restores_the_reported_business_meaning(self) -> None:
        day = dt.date(2026, 6, 15)

        def measure(meaning: str) -> km.KnowledgeItem:
            return _item(
                "revenue", subject="revenue", scope={}, effective_from=None, effective_to=None,
                grain=km.Grain(), additivity="additive", content={"unit": "AED", "grain": None, "meaning": meaning},
            )

        with tempfile.TemporaryDirectory() as folder:
            store = ks.KnowledgeStore(store_tests._settings(Path(folder)))

            def inspect() -> tuple[str, str, str]:
                with store.reader() as reader:
                    items = reader.read_items()
                    out = kr.resolve("revenue", {}, day, reader, kr.ResolveSettings(km.AUTHORITY_NAMES))
                    self.assertEqual(out.status, kr.STATUS_RESOLVED)
                    winner = next(i for i in items if i.item_id in out.winner_ids)
                    report = kp.render_report(items, hidden_names=(), as_of=day, generation=reader.gen_id)
                    return report, km.definition_sha256(winner), winner.content["meaning"]

            store.publish_items([measure("Revenue before refunds")])
            first = inspect()
            store.publish_items([measure("Revenue after refunds")])
            second = inspect()
            store.rollback()
            restored = inspect()

        self.assertNotEqual(first[1], second[1])
        self.assertIn("Revenue before refunds", first[0])
        self.assertIn("Revenue after refunds", second[0])
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(restored, first)

    def test_every_item_shows_source_scope_dates_grain_authority_and_status_in_plain_words(self) -> None:
        item = _item(
            "c1", subject="revenue", scope={"region": "north"}, effective_from=dt.date(2025, 1, 1), effective_to=dt.date(2026, 1, 1),
            grain=km.Grain(keys=["store"], time_grain="month"), authority="verified_admin", additivity="additive",
        )
        page = _render([item])
        for text in (
            "revenue", get_message("MSG-KRP-SRC-pack", locator="packs/p.yaml"),
            get_message("MSG-KRP-SCOPE-part", key="region", value="north"),
            get_message("MSG-KNW-02-RANGE", start="2025-01-01", end="2026-01-01"),
            get_message("MSG-KRP-GRAIN-keys", keys="store"), get_message("MSG-KRP-GRAIN-time", time_grain="month"),
            get_message("MSG-KRP-AUTH-verified_admin"), get_message("MSG-KRP-STATUS-current"),
            get_message("MSG-KRP-COL-additivity"), get_message("MSG-KRP-ADD-additive"),
        ):
            self.assertIn(text, page)

    def test_an_expired_item_is_not_shown_as_in_use(self) -> None:
        expired = _item("x1", subject="old_rev", effective_to=dt.date(2025, 3, 1))
        page = _render([expired])
        self.assertIn(get_message("MSG-KRP-STATUS-expired"), page)
        self.assertNotIn(get_message("MSG-KRP-STATUS-current"), page)
        self.assertIn(get_message("MSG-KRP-SUM-usable", n=0), page)

    def test_the_report_date_defaults_to_today(self) -> None:
        today = dt.date.today()
        gone = _item("t1", effective_to=today - dt.timedelta(days=1))
        live = _item("t2", subject="live", effective_from=today)
        page = kp.render_report([gone, live], hidden_names=())
        self.assertIn(get_message("MSG-KRP-STATUS-expired"), page)
        self.assertIn(get_message("MSG-KRP-STATUS-current"), page)

    def test_every_additivity_form_is_told_in_plain_words(self) -> None:
        cases = {
            None: get_message("MSG-KRP-ADD-none"),
            "additive": get_message("MSG-KRP-ADD-additive"),
            "non_additive": get_message("MSG-KRP-ADD-non_additive"),
            "non_additive:ratio": get_message("MSG-KRP-ADD-non_additive_why", why="ratio"),
            "semi_additive:avg": get_message("MSG-KRP-ADD-semi_additive", how=get_message("MSG-KRP-ADD-semi-avg")),
            "semi_additive:first": get_message("MSG-KRP-ADD-semi_additive", how=get_message("MSG-KRP-ADD-semi-first")),
            "semi_additive:last": get_message("MSG-KRP-ADD-semi_additive", how=get_message("MSG-KRP-ADD-semi-last")),
        }
        for value, words in cases.items():
            with self.subTest(value=value):
                page = _render([_item("ad", additivity=value)])
                self.assertIn(html_text(words), page)

    def test_each_status_gets_its_words_from_the_resolver_rules(self) -> None:
        d = _AS_OF
        items = [
            _item("s_cur", subject="cur"),
            _item("s_exp", subject="exp", effective_to=dt.date(2025, 1, 1)),
            _item("s_not", subject="notyet", effective_from=dt.date(2026, 1, 1)),
            _item("s_dra", subject="dra", authority="model_draft", trust_level="inferred"),
            _item("s_ca", subject="con", authority="installed_pack", content={"v": 1}),
            _item("s_cb", subject="con", authority="installed_pack", content={"v": 2}),
            _item("s_win", subject="out", authority="verified_admin", owner="admin"),
            _item("s_los", subject="out", authority="installed_pack"),
        ]
        got = dict(zip([i.item_id for i in items], kr.item_statuses(items, d, kr.ResolveSettings.from_config(ConfigService()))))
        self.assertEqual(got["s_cur"], kr.ITEM_CURRENT)
        self.assertEqual(got["s_exp"], kr.ITEM_EXPIRED)
        self.assertEqual(got["s_not"], kr.ITEM_NOT_YET)
        self.assertEqual(got["s_dra"], kr.ITEM_DRAFT)
        self.assertEqual((got["s_ca"], got["s_cb"]), (kr.ITEM_CONFLICT, kr.ITEM_CONFLICT))
        self.assertEqual((got["s_win"], got["s_los"]), (kr.ITEM_CURRENT, kr.ITEM_OUTRANKED))
        page = _render(items)
        for status in ("expired", "not_yet_effective", "needs_confirmation", "conflict", "outranked", "current"):
            self.assertIn(get_message(f"MSG-KRP-STATUS-{status}"), page)

    def test_open_ranges_and_no_scope_use_their_words(self) -> None:
        page = _render([_item("o1", effective_from=dt.date(2025, 3, 1)), _item("o2", effective_to=dt.date(2025, 3, 1))])
        self.assertIn(get_message("MSG-KNW-02-OPEN", start="2025-03-01"), page)
        self.assertIn(get_message("MSG-KNW-02-UNTIL", end="2025-03-01"), page)
        self.assertIn(get_message("MSG-KRP-SCOPE-all"), page)
        self.assertIn(get_message("MSG-KRP-DATES-none"), _render([_item("o3")]))

    def test_admin_conflict_and_untraceable_items_are_listed_with_their_status(self) -> None:
        conflict = _item("a1", subject="clash_subject", admin_conflict=True, authority="verified_admin", owner="admin")
        lost = _item("u1", subject="lost_subject", traceable=False, source=None, provenance=None)
        page = _render([conflict, lost, _item("ok1", subject="fine_subject")])
        attention = page.split('id="attention"', 1)[1].split("<section", 1)[0]
        self.assertIn("clash_subject", attention)
        self.assertIn("lost_subject", attention)
        self.assertNotIn("fine_subject", attention)
        self.assertIn(get_message("MSG-KRP-STATUS-admin_conflict"), attention)
        self.assertIn(get_message("MSG-KRP-STATUS-untraceable"), attention)
        self.assertIn(get_message("MSG-KRP-SRC-none"), page)

    def test_two_items_with_incomparable_scopes_and_different_content_are_both_under_attention(self) -> None:
        items = {i.item_id: i for i in _fixture_items()}
        page = kp.render_report([items["i005a"], items["i005b"]], hidden_names=(), as_of=dt.date(2026, 6, 1))
        attention = page.split('id="attention"', 1)[1].split("<section", 1)[0]
        self.assertEqual(attention.count(get_message("MSG-KRP-STATUS-conflict")), 2)
        self.assertNotIn(get_message("MSG-KRP-STATUS-current"), page)
        self.assertIn(get_message("MSG-KRP-SUM-usable", n=0), page)

    def test_row_ratio_average_is_shown_as_average_of_per_row_ratios(self) -> None:
        flagged = _item("r1", subject="ratio_subject", content={"row_ratio_average": True})
        plain = _item("r2", subject="plain_subject", content={"row_ratio_average": False})
        self.assertEqual(get_message("MSG-KRP-ROWRATIO"), "average of per-row ratios")
        self.assertIn(get_message("MSG-KRP-ROWRATIO"), _render([flagged]))
        self.assertNotIn(get_message("MSG-KRP-ROWRATIO"), _render([plain]))

    def test_the_fixture_renders_every_item_once_and_an_empty_store_says_so(self) -> None:
        items = _fixture_items()
        page = _render(items)
        listed = page.split('id="items"', 1)[1]
        self.assertEqual(listed.count('<tr class="item'), len(items))
        for item in items:
            self.assertIn(html_text(item.subject), listed)
        self.assertIn(get_message("MSG-KRP-ITEMS-none"), _render([]))
        self.assertIn(get_message("MSG-KRP-ATT-none"), _render([_item("k1")]))

    def test_no_raw_message_id_or_leftover_placeholder_is_shown(self) -> None:
        css = str(ConfigService().engine_setting("discovery_report", "css"))
        page = _render(_fixture_items()).replace(css, "")
        self.assertNotIn("MSG-", page)
        self.assertNotIn("{", page)

    def test_page_structure_follows_the_config_sections_and_css(self) -> None:
        page = _render([_item("p1")])
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn(str(ConfigService().engine_setting("discovery_report", "css")), page)
        for section in ConfigService().load().get("knowledge.report_sections"):
            self.assertIn(f'id="{section}"', page)

    def test_sections_and_attention_statuses_are_admin_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = ConfigService(user_config_path=Path(tmp) / "user.yaml")
            svc.save({"knowledge": {"report_sections": ["items", "summary"], "report_attention_statuses": ["expired"]}})
            expired = _item("z1", subject="old_one", effective_to=dt.date(2025, 1, 1))
            page = _render([expired], config_service=svc)
            self.assertNotIn('id="attention"', page)
            self.assertLess(page.index('id="items"'), page.index('id="summary"'))
            self.assertIn(get_message("MSG-KRP-SUM-attention", n=1), page)

    def test_the_format_constants_all_have_their_words_and_sections_match_the_schema(self) -> None:
        for kind in kp._SOURCE_KINDS + (kp._OTHER_SOURCE_KIND, "none"):
            get_message(f"MSG-KRP-SRC-{kind}", locator="x", kind="k")
        for col in kp._COLUMNS:
            get_message(f"MSG-KRP-COL-{col}")
        for status in kr.ITEM_STATUSES:
            get_message(f"MSG-KRP-STATUS-{status}")
        for sec in kp._SECTION_NAMES:
            get_message(f"MSG-KRP-SEC-{sec}")
        self.assertEqual(list(kp._SECTION_NAMES), list(ConfigService().schema_allowed("knowledge.report_sections")))


class TestDeterminism(unittest.TestCase):
    def test_the_same_items_always_give_the_same_page_whatever_the_scope_key_order(self) -> None:
        forward = _item("d1", scope={"region": "north", "channel": "web"}, grain=km.Grain(keys=["a", "b"]))
        backward = _item("d1", scope={"channel": "web", "region": "north"}, grain=km.Grain(keys=["a", "b"]))
        self.assertEqual(_render([forward]), _render([forward]))
        self.assertEqual(_render([forward]), _render([backward]))
        self.assertEqual(_render(_fixture_items()), _render(list(_fixture_items())))


class TestFileName(unittest.TestCase):
    def test_file_name_comes_from_the_knowledge_report_file_name_setting(self) -> None:
        default = str(ConfigService().load().get("knowledge.report_file_name"))
        self.assertEqual(default, "knowledge_report.html")
        with tempfile.TemporaryDirectory() as tmp:
            path = kp.write_report([_item("w1")], Path(tmp), hidden_names=())
            self.assertEqual(path, Path(tmp) / default)
            self.assertIn("<!DOCTYPE html>", path.read_text(encoding="utf-8"))
            other = kp.write_report([_item("w1")], Path(tmp), hidden_names=(), file_name="owner_page.html")
            self.assertEqual(other.name, "owner_page.html")
            self.assertTrue(other.exists())

    def test_an_invalid_file_name_setting_is_refused_when_saved_and_when_loaded(self) -> None:
        from autorag.engine.config import ConfigError

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "user.yaml"
            svc = ConfigService(user_config_path=target)
            for bad in ("a/b.html", "..\\x.html", "report.txt", "", ".html"):
                with self.subTest(bad=bad):
                    with self.assertRaises(ConfigError) as ctx:
                        svc.save({"knowledge": {"report_file_name": bad}})
                    self.assertIn("knowledge.report_file_name", str(ctx.exception))
                    self.assertFalse(target.exists())
            target.write_text("knowledge:\n  report_file_name: a/b.html\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                ConfigService(user_config_path=target).load()
            target.unlink()
            svc.save({"knowledge": {"report_file_name": "owner page.html"}})
            self.assertEqual(svc.load().get("knowledge.report_file_name"), "owner page.html")

    def test_a_file_name_with_a_folder_part_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("..\\x.html", "a/b.html", ""):
                with self.assertRaises(ValueError, msg=bad) as ctx:
                    kp.write_report([_item("w1")], Path(tmp), hidden_names=(), file_name=bad)
                self.assertEqual(str(ctx.exception), get_message("MSG-KRP-FILENAME", name=bad))
                self.assertIn("Knowledge report file name", str(ctx.exception))

    def test_a_file_name_override_must_match_the_setting_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                kp.write_report([_item("w1")], Path(tmp), hidden_names=(), file_name="owner_page.txt")
        self.assertEqual(str(ctx.exception), get_message("MSG-KRP-FILENAME", name="owner_page.txt"))


class TestFileNameErrorsNeverShowHiddenNames(unittest.TestCase):
    """Round 4f: an owner-facing file-name error redacts hidden names like every other owner-facing text."""

    def test_both_file_name_refusals_redact_the_hidden_name(self) -> None:
        placeholder = get_message("MSG-KRP-HIDDEN-FIELD")
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("store_costs/a.html", "store_costs.txt", "STORE_COSTS\\x.html", "store_costs"):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError) as ctx:
                        kp.write_report([_item("w1")], Path(tmp), hidden_names={"store_costs"}, file_name=bad)
                    self.assertNotIn("store_costs", str(ctx.exception).lower())
                    self.assertIn(placeholder, str(ctx.exception))
                    self.assertIn("Knowledge report file name", str(ctx.exception))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_file_name_that_hides_nothing_is_still_shown_in_the_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                kp.write_report([_item("w1")], Path(tmp), hidden_names={"other"}, file_name="owner_page.txt")
        self.assertEqual(str(ctx.exception), get_message("MSG-KRP-FILENAME", name="owner_page.txt"))


class TestPurity(unittest.TestCase):
    def test_module_has_no_network_import_and_no_hard_coded_word(self) -> None:
        src = (test_core_purity.ENGINE_DIR / "knowledge_report.py").read_text(encoding="utf-8")
        for banned in ("socket", "requests", "urllib", "http.client"):
            self.assertNotIn(f"import {banned}", src)
        for word in ("In use", "Everywhere", "Confirmed by an admin", "average of per-row ratios"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
