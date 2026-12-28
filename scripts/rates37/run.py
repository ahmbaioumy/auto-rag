"""rates37: rates typed by the administrator through the Rates page, then asked in everyday words, on the invented
contact-centre practice database. Every expected figure is handwritten SQL on the SQLite file, never read from the app.

  python scripts/rates37/run.py --db <file> --mode off|ai|led --out <folder> [--model-cache <folder>] [--server]

off = no model; ai = the model plans (dialog way off); led = the model leads the chat (dialog way on).
--server: the same rows loaded into the runner's SQL Server, the app reads them there (GitHub only)."""
from __future__ import annotations

import argparse
import contextlib
import html
import json
import logging
import re
import shutil
import sqlite3
import sys
import time
import traceback
import types
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "catalog")]

import runner as bench_runner  # noqa: E402  (Bench: real Build and the app's own factory; ask_one; the pinned model)
import world as cat_world  # noqa: E402

MONTH = "substr(c.occurred_at,1,7)"
SL = "100.0*SUM(c.answered=1 AND c.wait_seconds<=20)/SUM(c.offered=1)"
AB = "100.0*SUM(c.abandoned=1)/SUM(c.offered=1)"
AN = "100.0*SUM(c.answered=1)/SUM(c.offered=1)"
FCR = "100.0*SUM(c.resolved=1 AND c.repeat_of_contact_id IS NULL)/COUNT(*)"
NPS = "100.0*SUM(CASE WHEN s.score>=9 THEN 1 WHEN s.score<=6 THEN -1 ELSE 0 END)/COUNT(s.score)"
TALK = "1.0*SUM(CASE WHEN c.answered=1 THEN c.talk_seconds ELSE 0 END)/SUM(c.answered=1)"
QUEUE = "calls c JOIN queues q ON q.queue_id=c.queue_id"
SURVEY = "surveys s JOIN contacts c ON c.contact_id=s.contact_id"
REASON = "contacts c JOIN contact_reasons r ON r.reason_id=c.reason_id"


def one(value: str, source: str, *months: str, where: str = "") -> str:
    parts = [f"SELECT {value} FROM {source} WHERE {MONTH}='{m}'{where}" for m in months]
    return " UNION ALL ".join(parts)


def queue(value: str, month: str, name: str) -> str:
    return one(value, QUEUE, month, where=f" AND q.name='{name}'")


# (name the admin types, table, everyday names, above the line, below it) - a line is (sign, column or "", conditions)
ANSWERED, OFFERED = ("answered", "=", "1"), ("offered", "=", "1")
DEFINITIONS = [
    ("service level", "calls", "SLA, answered within 20 sec, 20-second answer target",
     [("+", "", [ANSWERED, ("wait_seconds", "<=", "20")])], [("+", "", [OFFERED])], "percent"),
    ("abandoned share", "calls", "abandon share, dropped before answer", [("+", "", [("abandoned", "=", "1")])],
     [("+", "", [OFFERED])], "percent"),
    ("answered share", "calls", "answer rate", [("+", "", [ANSWERED])], [("+", "", [OFFERED])], "percent"),
    ("first contact resolution", "contacts", "FCR, resolved first time, resolved on the first contact",
     [("+", "", [("resolved", "=", "1"), ("repeat_of_contact_id", "empty", "")])], [("+", "", [])], "percent"),
    ("net promoter score", "surveys", "NPS, promoter-minus-detractor score",
     [("+", "", [("score", ">=", "9")]), ("-", "", [("score", "<=", "6")])], [("+", "", [("score", "filled", "")])], "percent"),
    ("talk seconds per answered call", "calls", "talk time per call",
     [("+", "talk_seconds", [ANSWERED])], [("+", "", [ANSWERED])], ""),
]
_P = {"01": "2025-01", "02": "2025-02", "03": "2025-03", "04": "2025-04"}
# (id, question, SQL of the expected rows: (value) or (label, value), unit, the question it follows)
QUESTIONS: list[tuple[str, str, str, str, str]] = []
for ident, text, value, source, m, where in (
        ("P002", "For 2025-01, what share got answered within 20 sec?", SL, QUEUE, "01", ""),
        ("P003", "What percent of offered calls dropped before answer in 2025-01?", AB, QUEUE, "01", ""),
        ("P004", "Can you pull the promoter-minus-detractor score for 2025-01?", NPS, SURVEY, "01", ""),
        ("P005", "Share of contacts resolved first time in 2025-01?", FCR, "contacts c", "01", ""),
        ("P010", "How did Technical Support do on the 20-second answer target in 2025-01?", SL, QUEUE, "01", "Technical Support"),
        ("P011", "Abandon share for Technical Support, 2025-01?", AB, QUEUE, "01", "Technical Support"),
        ("P013", "FCR for Billing contacts during 2025-01?", FCR, REASON, "01", "=Billing"),
        ("P021", "For 2025-02, what share got answered within 20 sec?", SL, QUEUE, "02", ""),
        ("P022", "What percent of offered calls dropped before answer in 2025-02?", AB, QUEUE, "02", ""),
        ("P023", "Can you pull the promoter-minus-detractor score for 2025-02?", NPS, SURVEY, "02", ""),
        ("P024", "Share of contacts resolved first time in 2025-02?", FCR, "contacts c", "02", ""),
        ("P029", "How did Retention do on the 20-second answer target in 2025-02?", SL, QUEUE, "02", "Retention"),
        ("P030", "Abandon share for Retention, 2025-02?", AB, QUEUE, "02", "Retention"),
        ("P032", "FCR for Sales contacts during 2025-02?", FCR, REASON, "02", "=Sales"),
        ("P040", "For 2025-03, what share got answered within 20 sec?", SL, QUEUE, "03", ""),
        ("P041", "What percent of offered calls dropped before answer in 2025-03?", AB, QUEUE, "03", ""),
        ("P042", "Can you pull the promoter-minus-detractor score for 2025-03?", NPS, SURVEY, "03", ""),
        ("P043", "Share of contacts resolved first time in 2025-03?", FCR, "contacts c", "03", ""),
        ("P048", "How did Technical Support do on the 20-second answer target in 2025-03?", SL, QUEUE, "03", "Technical Support"),
        ("P049", "Abandon share for Billing, 2025-03?", AB, QUEUE, "03", "Billing"),
        ("P051", "FCR for Billing contacts during 2025-03?", FCR, REASON, "03", "=Billing"),
        ("P059", "For 2025-04, what share got answered within 20 sec?", SL, QUEUE, "04", ""),
        ("P060", "What percent of offered calls dropped before answer in 2025-04?", AB, QUEUE, "04", "")):
    condition = "" if not where else (f" AND r.category='{where[1:]}'" if where.startswith("=") else f" AND q.name='{where}'")
    QUESTIONS.append((ident, text, one(value, source, _P[m], where=condition), "points" if value == NPS else "%", ""))
QUESTIONS += [
    ("W01-name", "What was the service level in March 2025?", one(SL, QUEUE, "2025-03"), "%", ""),
    ("W02-synonym", "How did we do on answered within 20 sec in May 2025?", one(SL, QUEUE, "2025-05"), "%", ""),
    ("W03-group", "Abandoned share by queue in March 2025",
     f"SELECT q.name, {AB} FROM {QUEUE} WHERE {MONTH}='2025-03' GROUP BY q.name", "%", ""),
    ("W04-per-month", "Service level by month in 2025",
     f"SELECT {MONTH}, {SL} FROM {QUEUE} WHERE substr(c.occurred_at,1,4)='2025' GROUP BY 1", "%", ""),
    ("W05-this-last", "Service level this month compared with last month", one(SL, QUEUE, "2026-11", "2026-12"), "%", ""),
    ("W06-filter", "What was the abandoned share for Billing in March 2025?", queue(AB, "2025-03", "Billing"), "%", ""),
    ("W07-followup", "and for Retention?", queue(AB, "2025-03", "Retention"), "%", "W06-filter"),
    ("W08-followup", "and in April 2025?", queue(AB, "2025-04", "Retention"), "%", "W07-followup"),
    # per group and a follow-up without the queue (queue questions depend on the names of a linked table)
    ("W13-group-channel", "Abandoned share by channel in March 2025",
     f"SELECT q.channel, {AB} FROM {QUEUE} WHERE {MONTH}='2025-03' GROUP BY q.channel", "%", ""),
    ("W14-month", "What was the abandoned share in March 2025?", one(AB, "calls c", "2025-03"), "%", ""),
    ("W15-followup", "and in April 2025?", one(AB, "calls c", "2025-04"), "%", "W14-month"),
    ("W16-this-last", "Service level this month and last month", one(SL, QUEUE, "2026-11", "2026-12"), "%", ""),
    ("W17-against", "Service level this month against last month", one(SL, QUEUE, "2026-11", "2026-12"), "%", ""),
    ("W09-nps-month", "NPS by month in 2025",
     f"SELECT {MONTH}, {NPS} FROM {SURVEY} WHERE substr(c.occurred_at,1,4)='2025' GROUP BY 1", "points", ""),
    ("W10-fcr", "How many contacts were resolved on the first contact, as a share, in June 2025?",
     one(FCR, "contacts c", "2025-06"), "%", ""),
    ("W11-sum", "What was the talk time per call in March 2025?", one(TALK, QUEUE, "2025-03"), "", ""),
    # control, not a rate: the same queue filter on a plain count
    ("C01-count", "How many calls did Retention get in February 2025?",
     one("COUNT(*)", QUEUE, "2025-02", where=" AND q.name='Retention'"), "count", ""),
    ("C02-count", "How many calls for Retention in February 2025?",
     one("COUNT(*)", QUEUE, "2025-02", where=" AND q.name='Retention'"), "count", ""),
    ("W12-nothing", "What was the abandoned share in January 2019?", "", "", ""),
]


class ServerWorld(cat_world.World):
    """The app reads the same rows from the runner's SQL Server."""

    def __init__(self, db: Path) -> None:
        super().__init__(db)
        sys.path.insert(0, str(ROOT / "scripts" / "sqlserver"))
        import sqlsrv

        from autorag.engine.sql_connector import ReadOnlySqlConnector

        sqlsrv.load(db, "rates37")
        data = self.svc.load().to_dict()
        data["sources"]["sql_connections"] = [{"id": cat_world.trm.SRC, "dialect": "sql_server", "server": sqlsrv.HOST,
                                               "database": "rates37"}]
        built = self.svc._validate_and_build(data)  # noqa: SLF001
        # the SQL Server switch is locked in this branch (app-sqlon31 has it): forced here, in the measurement only
        forced = {"sources.sql_server_enabled": True, "sources.python_tds_enabled": True, "sources.sql_driver": "python-tds"}
        plain = type(built)
        object.__setattr__(built, "__class__", type("_Forced", (plain,), {
            "get": lambda s, key, *a, **k: forced[key] if key in forced else plain.get(s, key, *a, **k)}))

        class _Svc(type(self.svc)):  # type: ignore[misc]
            def load(self, overrides: Any = None):  # type: ignore[override]
                return built

        self.svc = _Svc()
        self.cfg = built
        svc, audit = self.svc, self.audit

        def connect(allowed: Any) -> Any:
            return ReadOnlySqlConnector.for_sql_server(
                host=sqlsrv.HOST, database="rates37", username=sqlsrv.READER, password=sqlsrv.PASSWORDS[sqlsrv.READER],
                allowed_tables=list(allowed), port=sqlsrv.PORT, tls_cafile=sqlsrv.CA, config_service=svc, audit_store=audit)

        self.connect = connect  # the bench makes its source from this
        catalog = tuple(str(t) for t in svc.engine_setting("discovery_catalog", "sqlserver_tables"))
        self.source = cat_world.trm.kb.KnowledgeSource(cat_world.trm.SRC, connect, catalog)


def serve(bench: Any, cache: Path) -> tuple[Any, Any]:
    """llama-server with the pinned files, started by the app's own model service (as scripts/bench/runner.py does)."""
    llama_cfg, model_cfg = bench_runner.SETTINGS["llama"], bench_runner.SETTINGS["models"]["4b"]
    llama_zip = cache / f"llama-{llama_cfg['tag']}.zip"
    bench_runner._fetch_verified(llama_cfg["zip_url"], llama_zip, llama_cfg["zip_sha256"])  # noqa: SLF001
    with zipfile.ZipFile(llama_zip) as packed:
        packed.extractall(cache / "llama_cpp")
    shutil.copytree(next((cache / "llama_cpp").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    model_file = cache / model_cfg["file"]
    bench_runner._fetch_verified(model_cfg["url"], model_file, model_cfg["sha256"])  # noqa: SLF001

    from autorag.engine.ai_path import AiRunner
    from autorag.engine.app_model import AppModelService

    work = bench.w.root / "model"
    work.mkdir()
    service = AppModelService(config_service=bench.w.svc, egress_guard=bench.egress, audit_store=bench.w.audit,
                              vault=None, data_dir=work)
    server, adapter, _ = service._local_candidate(model_file)  # noqa: SLF001
    runner = AiRunner(types.SimpleNamespace(get_adapter=lambda: adapter, snapshot=lambda: {"state": "ready"}), bench.w.svc)
    if not bench.engine._plan_way.model_leads(runner):  # noqa: SLF001
        raise RuntimeError("the model does not lead: this run would measure the app without AI")
    return server, runner


def why_stopped() -> list[str]:
    """For a refusal only: where inside the engine the reasons "not confirmed" and "too few persons" were raised."""
    seen: list[str] = []
    from autorag.engine import answer_engine as ae

    old = ae._Stop.__init__  # noqa: SLF001

    def noting(stop: Any, answer: Any) -> None:
        if answer.message_id in ("MSG-SEM-01", "CAT-REFUSE-TOO-FEW"):
            caller = sys._getframe(1).f_locals  # noqa: SLF001
            seen.append(answer.message_id + " " + " < ".join(
                f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_stack()[-7:-1]))
                + (f" hit={caller.get('hit')}" if "hit" in caller else ""))
        old(stop, answer)

    ae._Stop.__init__ = noting  # noqa: SLF001
    return seen


class Said(logging.Handler):
    """The warning lines of the engine during one question."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        line = record.getMessage()
        if "mark_secret" not in line:
            self.lines.append(line[:300])


def pages(bench: Any) -> tuple[Any, dict[str, str], Any]:
    """The administrator signed in to the app's web pages, as in the integrated page tests."""
    from fastapi.testclient import TestClient

    from autorag import app_main
    from autorag.engine import answer_factory as af
    from autorag.engine import knowledge_refresh as kref
    from autorag.engine.rights import AuthAcl, AuthPolicySource
    from autorag.tests import test_g9_auth_store as ta
    from autorag.tests.test_app8_admin_users import _HOST, _POST
    from autorag.ui.server import create_app

    bench.auth.ensure_role("admin")
    bench.auth.create_user("ada", ta._PW, roles=("admin",), must_change=False)  # noqa: SLF001
    bench.auth.grant_resource("admin", [bench.src])
    gate = af.make_gate(bench.w.svc, AuthPolicySource(bench.auth))
    entrypoint = kref.AnswerOrchestrator(bench.w.store, AuthAcl(bench.auth, gate), config_service=bench.w.svc)
    answers = app_main.Answers(bench.engine, None, gate, entrypoint=entrypoint)
    web = create_app(bench.w.svc, bench.auth, bench.auth.codec, answers,
                     admin=app_main.AdminKnowledge(bench.w.store, bench.src, bench.w.svc))
    web.state.bound_port = 8000
    client = TestClient(web, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50300))
    client.get("/login", headers=_HOST)
    sent = client.post("/login", data={"username": "ada", "password": ta._PW,  # noqa: SLF001
                                       "csrf_token": client.cookies["csrf"]}, headers=_POST)
    if sent.status_code != 303:
        raise RuntimeError(f"sign-in failed: {sent.status_code}")
    return client, _HOST, _POST


def _options(page: str, name: str) -> list[tuple[str, str]]:
    block = page.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]
    return [(html.unescape(v), html.unescape(t)) for v, t in re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)<', block)]


def type_definitions(bench: Any) -> list[dict[str, Any]]:
    client, host, post = pages(bench)
    made = []
    for name, table, words, top, bottom, percent in DEFINITIONS:
        record = {"name": name, "saved": False, "why": ""}
        made.append(record)
        first = client.get("/admin/rates", headers=host).text
        chosen = next((v for v, t in _options(first, "table") if v.split(".")[-1].casefold() == table), "")
        if not chosen:
            record["why"] = f"table {table} is not offered"
            continue
        page = client.get("/admin/rates", params={"table": chosen}, headers=host).text
        columns = {v.casefold(): v for v, _ in _options(page, "top0_c0") if v}
        fields = {"table": chosen, "generation": re.search(r'name="generation" value="(\d+)"', page).group(1), "name": name,
                  "words": words}
        if percent:
            fields["percent"] = "1"
        missing = []
        for side, lines in (("top", top), ("bottom", bottom)):
            for i, (sign, column, where) in enumerate(lines):
                if i:
                    fields[f"{side}{i}_sign"] = sign
                if column and column not in columns:
                    missing.append(column)
                fields[f"{side}{i}_what"] = columns.get(column, column) if column else "*rows"
                for j, (col, op, value) in enumerate(where):
                    if col not in columns:
                        missing.append(col)
                    fields.update({f"{side}{i}_c{j}": columns.get(col, col), f"{side}{i}_o{j}": op, f"{side}{i}_v{j}": value})
        if missing:
            record["why"] = f"columns not offered: {sorted(set(missing))} (offered: {sorted(columns)})"
            continue
        send = {**fields, "csrf_token": client.cookies.get("csrf", "")}
        tried = html.unescape(client.post("/admin/rates/try", data=send, headers=post).text)
        if "Yes, use it" not in tried:
            alert = re.search(r'role="alert">(.*?)</p>', tried, re.S)
            record["why"] = alert.group(1) if alert else "the try gave no Yes button"
            continue
        status = client.post("/admin/rates/save", data=send, headers=post).status_code
        record["saved"] = status == 303
        record["why"] = "" if record["saved"] else f"save answered {status}"
    return made


def expected(db: Path, sql: str, unit: str) -> list[str]:
    """The figures as the card writes them; a labelled row as "label: figure"."""
    if not sql:
        return []
    with sqlite3.connect(db) as conn:
        rows = conn.execute(sql).fetchall()
    if unit == "count":
        return [str(row[-1]) for row in rows]
    sign = {"%": "%", "points": " points", "": ""}[unit]
    return [(f"{row[0]}: " if len(row) > 1 else "") + f"{row[-1]:.6f}{sign}" for row in rows]


def shows(reply: dict[str, Any], want: list[str]) -> bool:
    """Every expected figure stands in the answer (with its label and unit), rounded as the answer writes it."""
    text = str(reply["text"]).replace("\u2212", "-").replace(",", "")
    if reply["kind"] != "result" or not want:
        return False
    for expected_line in want:
        label, _, figure = expected_line.rpartition(": ")
        value, _, unit = figure.partition(" ")
        percent = value.endswith("%")
        value = value.rstrip("%")
        tail = "%" if percent else (" " + unit if unit else "")
        found = re.findall((re.escape(label) + r": " if label else r"(?<![\d.-])") + r"(-?\d+(?:\.\d+)?)" + re.escape(tail), text)
        true = float(value)
        if not any(abs(float(f) - true) <= 0.5 * 10 ** -len(f.partition(".")[2]) + 1e-9 for f in found):
            return False
    return True


def judge(got: dict[str, Any], want: list[str]) -> tuple[str, str]:
    """(right | asked | refused | wrong, what was read)."""
    card = got["card"]
    said = lambda r: (r["text"] or f"{r['message_id']}: {r['message']}").replace("\n", " / ")  # noqa: E731
    if card["choices"]:
        read = f"choices {card['choices']} -> " + " || ".join(said(r) for r in got["replies"])
        if any(shows(r, want) for r in got["replies"]):
            return "asked", read
        return ("wrong" if any(r["kind"] == "result" for r in got["replies"]) else "refused"), read
    if card["kind"] == "result":
        return ("right" if shows(card, want) else "wrong"), said(card)
    return ("right" if not want else "refused"), said(card)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--mode", choices=("off", "ai", "led"), default="off")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--server", action="store_true")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    db = args.db.resolve()
    if args.server:
        cat_world.World = ServerWorld  # type: ignore[misc]
    stops = why_stopped()
    log = Said()
    logging.getLogger("autorag").addHandler(log)
    began = time.monotonic()
    bench = bench_runner.Bench(db, {"dialog_way": "on"} if args.mode == "led" else {})
    print(f"BUILD seconds={time.monotonic() - began:.0f}", flush=True)
    server = None
    records: list[dict[str, Any]] = []
    try:
        from autorag.engine import generated_measures as gm

        for card in gm.list_proposals(bench.w.model()):
            if card.kind == gm.P_NAMES:
                yes = card.table.split(".")[-1].casefold() == "queues" and not card.decision
                print("NAME-CARD", card.table, card.column, "yes" if yes else "left", flush=True)
                if yes:
                    gm.confirm_one(bench.w.store, bench.w.model(), card.subject, gm.USE, by="admin")
        definitions = type_definitions(bench)
        for d in definitions:
            print("DEFINITION", json.dumps(d), flush=True)
        ai = None
        if args.mode != "off":
            server, ai = serve(bench, args.model_cache.resolve())
        chains: dict[str, str] = {}
        for ident, question, sql, unit, after in QUESTIONS:
            if args.only and ident not in args.only.split(","):
                continue
            chains[ident] = chains.get(after, ident) if after else ident
            want = expected(db, sql, unit)
            stops.clear()
            log.lines.clear()
            try:
                got = bench_runner.ask_one(bench.engine, ai, bench.user, chains[ident], question)
                verdict, read = judge(got, want)
                seconds = got["seconds"]
            except Exception as exc:  # noqa: BLE001 - a crash is a result
                verdict, read, seconds = "refused", f"ERROR {type(exc).__name__}: {exc}", 0
            if verdict != "right" and stops:
                read += " || raised at: " + " | ".join(stops[-3:])
            if verdict != "right" and log.lines:
                read += " || log: " + " | ".join(log.lines[-4:])
            records.append({"id": ident, "question": question, "verdict": verdict, "want": want, "read": read,
                            "seconds": seconds})
            print(f"{verdict.upper():8} {ident} {seconds}s want={want[:4]} read={read[:1500]}", flush=True)
        counts = {v: sum(r["verdict"] == v for r in records) for v in ("right", "asked", "refused", "wrong")}
        name = args.mode + ("-server" if args.server else "")
        (args.out / f"rates37-{name}.json").write_text(json.dumps(
            {"mode": name, "counts": counts, "definitions": definitions, "records": records}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        print("COUNTS", name, json.dumps(counts), flush=True)
        return 0 if all(d["saved"] for d in definitions) and not counts["wrong"] else 1
    finally:
        if server is not None:
            with contextlib.suppress(Exception):
                server.stop()
        bench.close()


if __name__ == "__main__":
    sys.exit(main())
