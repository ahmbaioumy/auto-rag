"""Order saferev, on a database file, or on SQL Server when CORE_REFRESH_SQLSERVER is set.

1. The admin's "deleted" / "only cleaned up" counts for the comparison that was shown, and for no other one.
2. A break-off after the Publish: the next update compares with the revision that is published.
3. Live numbers use the maps of the published layer, whatever a newer, unfinished Build holds.
4. A line that says total and contradicts in a plain amount column is the admin's to decide.
5. The sentences of the update page."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_run, layer_publish, live_switch
from autorag.engine import generated_measures as gm
from autorag.engine import refresh_wire as rw
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as bp
from autorag.tests import topic_world as tw
from autorag.tests.test_day_update_columns import Shop
from autorag.tests.test_refresh_wire import SQL_SERVER
from autorag.ui import build_review_view, update_pages

if not SQL_SERVER:  # the SQL Server proof needs the real socket; the app's own egress guard still stands
    setUpModule = tr.setUpModule  # noqa: N816
    tearDownModule = tr.tearDownModule  # noqa: N816


@pytest.fixture
def make_shop(tmp_path):
    made: list[Shop] = []

    def make(*before: str) -> Shop:
        made.append(Shop(tmp_path, *before))
        return made[-1]

    yield make
    for one in made:
        one.case.doCleanups()


def calls_held(shop: Shop) -> int:
    """The rows of the list of calls in what the next update compares with."""
    with closing(sqlite3.connect(shop.data / rw.BASE)) as db:
        return next(n for name, n in db.execute("SELECT source_name,rows FROM copy_tables") if name.endswith("calls"))


# ---- 1. consent ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("choice", (rw.DELETED, rw.KEPT))
def test_an_answer_counts_only_for_the_comparison_that_was_shown(make_shop, choice):
    shop = make_shop()
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    shop.run("DELETE FROM {t}calls WHERE call_id<60")
    made = shop.update()
    assert (made.result, made.values["rows"]) == ("question", 60), made
    assert rw.answer_missing(shop.data, choice)
    if choice == rw.DELETED:  # more rows are gone than the admin was shown
        shop.run("DELETE FROM {t}calls WHERE call_id>=100 AND call_id<120")
        rows = 80
    else:  # as many rows, and other ones
        shop.run("INSERT INTO {t}calls VALUES " + ",".join(
            f"({i},'{dt.date(2025, 1, 1) + dt.timedelta(i)}',{i % 4 + 1},{90 + i})" for i in range(10)),
            "DELETE FROM {t}calls WHERE call_id>=200 AND call_id<210")
        rows = 60
    made = shop.update()
    assert (made.result, made.key) == ("question", "UI-UPDATE-QUESTION-ROWS"), made  # asked again
    assert made.values["rows"] == rows and shop.totals() == (calls, talk) and calls_held(shop) == 840
    assert rw.answer_missing(shop.data, choice)
    shop.settle()
    assert shop.totals()[0] == (calls - 80 if choice == rw.DELETED else calls)
    assert calls_held(shop) == (760 if choice == rw.DELETED else 840)


# ---- 2. one revision ---------------------------------------------------------------------------------------------------------

def broken_update(shop: Shop, *, published: bool) -> None:
    """An update that breaks off at the Publish: after the layer changed, or before."""
    real = layer_publish.publish_layer

    def broken(*args, **kwargs):
        if published:
            real(*args, **kwargs)
        raise RuntimeError("broken off")

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(layer_publish, "publish_layer", broken)
        assert shop.update().result == "failed"


NEW = "INSERT INTO {t}calls VALUES " + ",".join(f"({5000 + n},'2025-06-15',1,{100 + n})" for n in range(100))


@pytest.mark.parametrize("choice", (rw.DELETED, rw.KEPT))
def test_after_a_break_off_the_next_update_compares_with_the_published_revision(make_shop, choice):
    shop = make_shop()
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    shop.run(NEW)
    broken_update(shop, published=True)
    published = (calls + 100, talk + sum(range(100, 200)))
    assert shop.totals() == published
    shop.run("DELETE FROM {t}calls WHERE call_id>=5000")  # rows only the published revision holds
    made = shop.update()
    assert made.result == "question" and made.values["rows"] == 100, made  # not dropped in silence
    assert shop.totals() == published
    assert rw.answer_missing(shop.data, choice)
    shop.settle()
    assert shop.totals() == (published if choice == rw.KEPT else (calls, talk))
    assert calls_held(shop) == (940 if choice == rw.KEPT else 840)


@pytest.mark.parametrize("published", (True, False), ids=("after-the-publish", "before-the-publish"))
def test_a_break_off_loses_and_doubles_no_row(make_shop, published):
    shop = make_shop()
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    shop.run(NEW)
    broken_update(shop, published=published)
    made = shop.update()
    assert made.result == ("unchanged" if published else "published"), made
    assert shop.totals() == (calls + 100, talk + sum(range(100, 200))) and calls_held(shop) == 940


# ---- 3. live numbers ------------------------------------------------------------------------------------------------------------

def test_a_new_unfinished_build_leaves_the_live_maps_of_the_published_layer(make_shop):
    shop = make_shop("ALTER TABLE {t}queues ADD site_name NVARCHAR(100)", "UPDATE {t}queues SET site_name='Harbour'")

    def live() -> live_switch.LiveSwitch:  # as after a restart of the app
        return live_switch.LiveSwitch(shop.data, svc=shop.svc, store=shop.store, sources=shop.world.sources)

    _outcome, _packages, maps = build_run.approve_all(shop.data, shop.svc)
    maps = build_run.prepared(build_run.file_of(shop.data, shop.svc, "ready_file"), maps)
    before = live()._published()  # noqa: SLF001
    assert before[0] == maps and maps[0].lookups  # exactly what was published
    table = maps[0].table_name
    covered = live().coverage(table)
    shop.run("ALTER TABLE {t}calls ADD wrap_sec INT", "UPDATE {t}calls SET wrap_sec=call_id%50")
    bp.build(shop.world.sources(), svc=shop.svc, data=shop.data)  # not answered, not finished, not published
    assert live()._published() == before and live().coverage(table) == covered  # noqa: SLF001


# ---- 4. lines that say total ------------------------------------------------------------------------------------------------------

SALES = ("CREATE TABLE {t}sales (site_name NVARCHAR(40), sold_on DATE, units INT, amount INT, share_percent INT)",
         "INSERT INTO {t}sales VALUES ('North','2025-03-03',2,100,40),('South','2025-03-03',3,200,60),"
         "('Total','2025-03-03',5,999,100),('North','2025-03-04',4,10,30),('South','2025-03-04',5,20,40),"
         "('Total','2025-03-04',9,30,100)")


def answered(shop: Shop, source_table: str, operation: str, column: str, first: str, last: str) -> int:
    """A figure of one table as the chat's engine answers it; LookupError when it gives no number."""
    source, shown = shop.served
    engine = app_main.build_source_components(
        source, store=shop.store, config=shown.load(), config_service=shown, pack={}, egress=shop.egress,
        audit=shop.audit, gate=af.make_gate(shown, AuthPolicySource(shop.auth)), auth=shop.auth)[0]
    _outcome, packages, maps = build_run.approve_all(shop.data, shop.svc)
    of = {p.resource_id: str(p.payload.table.name) for p in packages if p.payload_kind == "TABLE"}
    table = next(m.table_name for m in maps if any(of[x.table_id] == source_table for x in m.map.group.members))
    rows = tw.ask(engine, {"operation": operation, "column": f"{table}.{column}" if column else table, "from": first,
                           "to": last})
    return int(rows[0][1])


def sales(shop: Shop, last: str = "2025-03-04") -> int:
    return answered(shop, "sales", gm.OP_SUM, "amount", "2025-03-03", last)


@pytest.mark.parametrize("choice, amount", (("record", 1329), ("total", 330)))
def test_a_total_line_that_contradicts_is_asked_and_its_table_gives_no_number(make_shop, choice, amount):
    shop = make_shop(*SALES)
    with closing(sqlite3.connect(build_run.file_of(shop.data, shop.svc, "ready_file"))) as db:
        held = next(n for name, n in db.execute("SELECT source_name,rows FROM copy_tables") if name.endswith("sales"))
    assert held == 5  # only the line that adds up (but for its percent) is left out
    shop.confirm_the_figures()
    with pytest.raises(LookupError, match="does not add up"):
        sales(shop)
    assert answered(shop, "calls", gm.ROWS, "", "2025-01-01", "2025-12-31") > 0  # the publish went on
    status = rw.LayerUpdates(shop.data, svc=shop.svc, store=shop.store, sources=shop.world.sources,
                             adapter=lambda: None, publish=shop.publish).status()
    assert "1 lines that say total" in update_pages._layer_part(  # noqa: SLF001
        SimpleNamespace(config=shop.svc), None, status, "t")
    service = shop.review()
    found = service.overview()["totals"]
    assert [row["bad"] for row in found["doubt"]] == [["amount"]] and "999" in found["doubt"][0]["row"]
    assert [len(one["rows"]) for one in found["left"].values()] == [1]
    page = build_review_view.page(service.overview(), lambda key, **values: shop.svc.get_message(key, **values), "t")
    assert "999" in page and "says total, but amount does not add up" in page
    assert "1 total lines were left out" in page
    assert service.total_answer("admin", found["doubt"][0]["key"], choice) == "saved"
    assert sales(shop) == amount and not shop.review().overview()["totals"]["doubt"]
    shop.run("INSERT INTO {t}sales VALUES ('North','2025-03-05',1,1,100)")
    shop.settle()
    assert sales(shop, "2025-03-05") == amount + 1  # the answer holds at the next update


# ---- 5. the sentences -------------------------------------------------------------------------------------------------------------

def test_the_update_page_says_that_questions_wait_and_the_answers_are_new(tmp_path):
    from autorag.engine.config import ConfigService

    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    said = update_pages._layer_part(SimpleNamespace(config=svc), None, {"status": "published", "open_questions": 2}, "t")  # noqa: SLF001
    assert "2 questions about new things are waiting. Answers already use the new data." in said
    assert "Answer the questions to confirm them." in svc.get_message("UI-UPDATE-HELD-COLUMNS", names="x")
