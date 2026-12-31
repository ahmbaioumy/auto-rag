"""Web page -> Build -> Publish -> one right number out of its table and one quoted sentence in the chat.

The pages come from a small server inside the test (invented data); no other address is ever connected. The Build's model
is scripted."""
from __future__ import annotations

import dataclasses
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer, build_run, core_options, layer_publish
from autorag.engine import knowledge_build as kb
from autorag.engine import generated_measures as gm
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.engine.web_package_adapter import reader_for
from autorag.tests import test_build_publish as publishing
from autorag.tests.test_build_layer import Scripted

SENTENCE = "The amber warranty lasts twenty four months for every cobalt pump."
# two month tables, as a page of monthly figures shows them
ROWS = {month: [(int(month) * 1000 + i, f"2024-{month}-{i + 1:02d}", 500 + i * 13 % 97) for i in range(28)]
        for month in ("01", "02")}
PAGE = {"body": ""}


def page(months, stamp="1 May"):
    tables = "".join(
        f"<table><caption>sale_2024_{month}</caption><tr><th>code</th><th>sale_date</th><th>amount</th></tr>"
        + "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>" for a, b, c in rows) + "</table>"
        for month, rows in months.items())
    return ("<html><head><title>Sales</title></head><body><h1>Sales</h1>"
            f"<p>{SENTENCE}</p>{tables}<footer>Changed on {stamp}</footer></body></html>")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE["body"].encode("utf-8") if self.path == "/sales" else b""
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Writer:
    """Stands for the chat's AI: it writes the statement; the app checks and calculates it over the published figures."""

    def enabled(self):
        return True

    def ready_adapter(self):
        return self

    def try_answer(self, *args, **kwargs):  # the AI loop does not lead here: the statement way answers
        return None, ""

    def count_tokens(self, text):
        return len(text) // 4 + 1

    def end_wording(self, principal_id):
        pass

    def word(self, *args, **kwargs):
        return None

    def words_on(self):
        return False

    def plan_form(self, question, principal_id, **_more):
        print("PLAN", question)
        # for what no table holds, the chat's instruction asks the AI for a MISSING line
        return {"reply": "SELECT SUM(amount) FROM sale" if "total amount" in question else "MISSING: not in the tables"}


def settings(svc, **changes):
    core_options.write(core_options.options_file(svc.user_config_path), changes)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("web")
    data = folder / "data"
    data.mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{httpd.server_port}/sales"
    PAGE["body"] = page(ROWS)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    settings(svc, **{"web_read.enabled": True, "web_read.host_pause_seconds": 0})
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    store = KnowledgeStore(dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    made = {"svc": svc, "config": config, "egress": egress, "store": store, "data": data, "address": address,
            "folder": folder}
    yield made
    httpd.shutdown()
    httpd.server_close()


def build_and_publish(made):
    svc, data, store, egress = made["svc"], made["data"], made["store"], made["egress"]
    adapter = Scripted()
    build = build_layer.build_layer((), svc=svc, config=made["config"], data_root=data, adapter=adapter,
                                    token=CancelToken(), web=reader_for(svc, [made["address"]], egress),
                                    addresses=[made["address"]])
    packages = build_run.load_packages(data, svc)
    service = BuildReviewService(data, svc=svc)
    served = {}
    service.publisher = lambda actor: served.update(layer=layer_publish.publish_run(
        data, svc=svc, store=store, egress=egress, actor=actor))
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    publishing.answer_on_the_pages(service, SimpleNamespace(
        outcome=build.outcome, packages=[p for p in packages if p.payload_kind == "TABLE"]))
    print("PK", [(p.payload.table.name, [(c.resource.name, c.type.kind) for c in p.payload.columns]) for p in packages if p.payload_kind == "TABLE"], [p.payload_kind for p in packages], build.web.pages[0].notes)
    print("QUESTIONS", [(q.kind, q.wording) for q in build.outcome.questions], "GROUPS", build.outcome.groups, "FAILED", build.failed_units, service.overview())
    assert service.finish("admin") == "saved"
    assert service.publish("admin") == "saved"
    return build, packages, served["layer"]


def chat(made, source, shown, auth):
    gate = af.make_gate(shown, publishing.AuthPolicySource(auth))
    engine, entry, _admin = app_main.build_source_components(
        source, store=made["store"], config=shown.load(), config_service=shown, pack={}, egress=made["egress"],
        audit=AuditStore(made["folder"] / "audit.sqlite"), gate=gate, auth=auth)
    return app_main.Answers(engine, "", gate, entrypoint=entry, config_service=shown, store=made["store"],
                            source=source)


def test_a_number_and_a_sentence_of_a_web_page_in_the_chat(built, request):
    read = ConfigService.engine_setting  # the chat's way with a written statement, switched on as its switch does
    patched = pytest.MonkeyPatch()
    patched.setattr(ConfigService, "engine_setting", lambda self, section, key: (
        "on" if (section, key) == ("answer", "confirm_way") else read(self, section, key)))
    request.addfinalizer(patched.undo)
    admin = publishing.scripted.ScriptedAdmin.answer  # here "code" is what tells two sales apart, and the admin says so
    patched.setattr(publishing.scripted.ScriptedAdmin, "answer",
                    lambda self, question: "yes" if question.kind == "identity" else admin(self, question))
    build, packages, (source, shown) = build_and_publish(built)
    assert [p.state for p in build.web.pages] == ["read"], build.web.pages
    assert publishing.confirm_figures(built["store"], source.source_id, shown)  # the admin's yes to the figures
    case = unittest.TestCase()  # holds the folder of the accounts
    auth = publishing.tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    answers = chat(built, source, shown, auth)

    model = Writer()
    answers.attach_ai(model)
    tried = []
    real = socket.create_connection
    socket.create_connection = lambda *a, **k: tried.append(a) or real(*a, **k)
    try:
        number = answers.ask("ann", "talk", "What is the total amount?")
        sentence = answers.ask("ann", "other talk", "How long does the amber warranty last for a cobalt pump?")
        neither = answers.ask("ann", "third talk", "How warm is the sauna?")
    finally:
        socket.create_connection = real
    print("NUMBER", number.text, getattr(number, "message_id", ""))
    print("SENTENCE", sentence.text, getattr(sentence, "message_id", ""))
    total = sum(amount for rows in ROWS.values() for _i, _day, amount in rows)
    assert str(total) in number.text.replace(",", ""), number
    assert SENTENCE in sentence.text and built["address"] in sentence.text, sentence
    assert neither.message_id == "CONFIRM-MISSING", neither  # in no table and on no page: still said as such
    assert not tried, "a question must never open a connection"


def test_web_off_tries_no_connection(built):
    settings(built["svc"], **{"web_read.enabled": False})
    reader = reader_for(built["svc"], [built["address"]], built["egress"])
    tried = []
    real = socket.create_connection
    socket.create_connection = lambda *a, **k: tried.append(a) or real(*a, **k)
    try:
        with pytest.raises(Exception, match="web_reading_is_off"):
            build_layer.web_pages(reader, [built["address"]], svc=built["svc"], config=built["config"],
                                  data_root=built["data"],
                                  registry=build_layer.SourceRegistry(built["folder"] / "off.sqlite"))
    finally:
        socket.create_connection = real
        settings(built["svc"], **{"web_read.enabled": True})
    assert not tried
