"""The connected way of the report rules, in the app's own parts: Build, Publish, add a workbook with macros, answer the
questions, Publish again, ask the chat's engine by the rule's name. The Build's model is scripted; no figure is."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

pytest.importorskip("oletools")
from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_run, layer_publish, report_rules
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthPolicySource
from autorag.tests import report_rules_fixture as fixture
from autorag.tests import test_app3_rights as tr
from autorag.tests.test_build_publish import answer_on_the_pages, build
from autorag.ui.rule_pages_pages import Words
from autorag.ui import rule_pages_view

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    import unittest

    if not hasattr(build_run, "approve_all"):
        pytest.skip("a Build of one list needs core-realstart, which is not joined here yet")
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("rules")
    data = folder / "data"
    database = fixture.database(folder / "calls.sqlite")
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    source = layer_publish.reading("calls", lambda: database, svc, None, egress)
    made = build([source], svc=svc, data=data)
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    service = BuildReviewService(data, svc=svc)
    held = SimpleNamespace(layer=None, engine=None, admin=None)
    words = Words(svc)
    rules = report_rules.ReportRules(svc, data, engine=lambda: held.engine, say=words, private=service, knowledge=lambda: held.admin)
    rules.store = store
    auth = tr._auth(case)  # noqa: SLF001

    def publisher(actor):
        held.layer = layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor,
                                               extra={report_rules.FILE: rules.payload(actor)})
        source_, shown = held.layer
        auth.grant_resource("analyst", [source_.source_id])
        gate = af.make_gate(shown, AuthPolicySource(auth))
        held.engine, _entry, held.admin = app_main.build_source_components(
            source_, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
            audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)

    service.publisher = rules.publisher = publisher
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    answer_on_the_pages(service, made)
    assert service.finish("admin") == "saved"
    assert service.publish("admin") == "saved"
    who = next(principal for principal, _active, roles in auth.policy_snapshot()[1] if "analyst" in roles)
    yield SimpleNamespace(rules=rules, held=held, store=store, words=words, who=who)
    case.doCleanups()


def shown(app, data):
    return rule_pages_view.page(data, app.words, "csrf", 0, 25)


def test_a_workbook_is_read_questioned_published_and_asked(app):
    rules, who = app.rules, app.who
    assert rules.add({fixture.BOOK: fixture.workbook(), "notes.exe": b"x"}) == 1
    overview = rules.overview()
    items = {(i["name"], i["state"]): i for r in overview["reports"] for i in r["items"]}
    print(sorted(items))
    assert ("calls offered", "question") in items
    assert ("answer rate", "question") in items
    assert ("answered fast", "contradiction") in items
    assert any(state == "unread" for _name, state in items)
    print(shown(app, overview))

    offered = rules.question(items[("calls offered", "question")]["link"], who)
    print(offered)
    assert offered["sides"][0]["number"] == offered["sides"][1]["number"] == "300"
    assert "All 3 saved figures match" in offered["sides"][1]["text"]
    assert rules.decide(who, offered["id"], "yes") == "saved"

    rate = rules.question(items[("answer rate", "question")]["link"], who)
    print(rate)
    answered = sum(r[3] for r in fixture.rows())
    assert rate["sides"][1]["number"] == f"{answered * 100 / 900:.2f} %"
    assert rate["sides"][0]["number"] != rate["sides"][1]["number"]
    assert rate["no_default"] and rate["warn"] and not offered.get("no_default")  # a difference urges nothing
    assert rules.decide(who, rate["id"], "yes") == "saved"

    def warned():
        return {i["name"] for r in rules.overview(who)["reports"] for i in r["items"] if i["warn"]}

    assert "answer rate" in warned() and "calls offered" not in warned()  # still said after the Yes
    assert any(i["lines"] for r in rules.overview(who)["reports"] for i in r["items"] if i["state"] == "unread")

    fast = rules.question(items[("answered fast", "contradiction")]["link"], who)
    print(fast)
    numbers = {side["number"] for side in fast["sides"]}
    assert numbers == {f"{sum(1 for r in fixture.rows() if r[2] <= limit):,}" for limit in (20, 30)}
    client = next(s for s in fast["sides"] if "ForClient" in s["head"])
    assert rules.decide(who, fast["id"], "yes") == "invalid"  # a contradiction takes one of the two ways
    assert rules.decide(who, fast["id"], client["choice"]) == "saved"  # as the page sends it

    def ask(question):
        return report_rules.answer(question, who, app.held.engine, app.store, app.words)

    assert ask("What is the answered fast?") is None  # nothing is in the chat before Publish
    assert rules.overview()["changed"]
    assert rules.publish(who) == "saved"
    assert not rules.overview()["changed"]
    assert "answer rate" not in warned()  # published

    out = ask("What is the answered fast?")
    print(out)
    assert f"{sum(1 for r in fixture.rows() if r[2] <= 30)}" in out.text.replace(",", "")
    assert "answered" in out.read_note.casefold() and fixture.BOOK in out.read_note
    assert out.text == f"{sum(1 for r in fixture.rows() if r[2] <= 30)}"  # a count is written as a count
    share = ask("show the answer rate")
    print(share.text)
    assert f"{answered * 100 / 900:.2f}" in share.text
    grouped = ask("calls offered")
    print(grouped.text)
    assert grouped.text.count("300") == 3
    assert ask("answered fast for Billing") is None  # a condition is never dropped
    assert ask("answered fast in 2024") is None


def test_saved_sql_is_read_and_a_column_that_looks_like_people_asks_why_and_opens_with_one_click(app):
    rules, who = app.rules, app.who
    rules.add({"agents.sql": b"SELECT AgentName, COUNT(*) AS CallsByAgent FROM Calls GROUP BY AgentName"})
    items = [i for r in rules.overview(who)["reports"] for i in r["items"] if r["name"] == "agents.sql"]
    assert [i["state"] for i in items] == ["closed"]
    asked = rules.question(items[0]["link"], who)
    assert "Calls.AgentName" in asked["title"] and "describes a person" in asked["text"]
    assert [value for value, _label in asked["choices"]] == ["open", "later"]
    assert rules.decide(who, asked["id"], "open") == "saved"
    after = rules.question(items[0]["link"], who)
    print(after)
    assert after["sides"][0]["number"] == "75"
    assert rules.decide(who, after["id"], "yes") == "saved"


def test_the_shown_lines_hold_no_secret_and_no_written_value_of_a_closed_column():
    shown = report_rules._lines("pwd='abc123x'\nWHERE AgentName='Jane Doe' AND Queue='Billing'\nAND Queue='Sales'", ["agentname"])
    assert "abc123x" not in shown and "Jane Doe" not in shown and "Queue='Sales'" in shown


def test_the_shown_lines_hold_no_comment_and_no_written_name_of_a_person():
    evidence = ("Sub Load()  ' ask Petra Lindqvist first\n"
                "    ' Petra Lindqvist wrote this _\n"
                "       and Petra Lindqvist kept it\n"
                "    Rem Petra Lindqvist\n"
                '    MsgBox "Send it to Petra Lindqvist"\n'
                '    sql = "SELECT Region FROM Sales WHERE Owner=\'Petra Lindqvist\' -- Petra Lindqvist"\n'
                '    sql = "SELECT COUNT(*) FROM Sales GROUP BY Region"\n'
                "End Sub")
    shown = report_rules._lines(evidence, [], "procedure")
    assert "Petra" not in shown and "Lindqvist" not in shown
    assert "SELECT COUNT(*) FROM Sales GROUP BY Region" in shown
    assert "Petra" not in report_rules._lines("SELECT 1 /* Petra Lindqvist */ -- Petra Lindqvist", [], "query")
