"""ccwords: Build, let the model learn the words, give the common Yes, type the definitions, then ask.

  python scripts/ccwords/run.py --set contact --db <contactcentre.sqlite> --mode off|ai|led --out <folder>
  python scripts/ccwords/run.py --set other --mode off|ai --out <folder>      (the clinic and the shop of count31)

Writes words-*.md (everything the model wrote: kept, thrown away and by which rule) and ask-*.json (each question with
its verdict and, when it is not right at once, the first places of the engine that stopped it). Every expected figure is
SQL written here on the SQLite file, never read from the app. Invented data only."""
from __future__ import annotations

import argparse
import collections
import contextlib
import importlib.util
import json
import linecache
import logging
import os
import re
import sqlite3
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "catalog"),
                str(ROOT / "scripts" / "rates37"), str(ROOT / "scripts" / "count31")]

import runner as bench_runner  # noqa: E402
_spec = importlib.util.spec_from_file_location("rates37_run", ROOT / "scripts" / "rates37" / "run.py")
rates = importlib.util.module_from_spec(_spec)  # the model server and the Rates page (this file is named run.py too)
_spec.loader.exec_module(rates)

# ---------------------------------------------------------------------------------------------- expected figures
M = "substr(c.occurred_at,1,7)"
CALLS = "calls c JOIN queues q ON q.queue_id=c.queue_id"
AHT = "AVG(c.talk_seconds+c.hold_seconds+c.after_call_seconds)"
QA = ("SELECT AVG(r.total_score) FROM quality_reviews r JOIN agents a ON a.agent_id=r.agent_id JOIN teams t ON "
      "t.team_id=a.team_id JOIN queues q ON q.queue_id=t.queue_id WHERE substr(r.reviewed_on,1,7)='{m}'")


def wording_sql(question: str) -> tuple[str, str]:
    """(SQL of what the words ask, kind). "" = no number is true: the thing asked for does not exist in the data.
    Kinds: number | seconds (also right as minutes) | package | doc (stands in a leaflet, not in the database)."""
    q = question.casefold()
    month = re.search(r"20\d\d-\d\d", q)
    m = month.group(0) if month else ""
    queue = next((n for n in ("Technical Support", "Billing", "Retention", "Sales") if n.casefold() in q), "")
    package = next((n for n in ("Starter", "Everyday", "Traveller") if n.casefold() in q), "")
    at = f" AND q.name='{queue}'" if queue else ""
    if "cancellation take effect" in q or "say cancellation" in q or "roaming" in q:
        return "", "doc"
    if "allowances" in q:
        return f"SELECT monthly_price, data_gb, minutes FROM packages WHERE name='{package}'", "package"
    if "category" in q and "sales value" in q:
        return "", "number"  # there is no product category of that name
    if "hold + wrap" in q or q.startswith("aht"):
        return f"SELECT {AHT} FROM {CALLS} WHERE {M}='{m}' AND c.answered=1{at}", "seconds"
    if "20 sec" in q or "20-second" in q:
        return f"SELECT {rates.SL} FROM {CALLS} WHERE {M}='{m}'{at}", "number"
    if "abandon" in q or "dropped before answer" in q:
        return f"SELECT {rates.AB} FROM {CALLS} WHERE {M}='{m}'{at}", "number"
    if "promoter" in q:
        return f"SELECT {rates.NPS} FROM {rates.SURVEY} WHERE {M}='{m}'", "number"
    if "fcr" in q or "resolved first" in q:
        if queue:
            return f"SELECT {rates.FCR} FROM {rates.REASON} WHERE {M}='{m}' AND r.category='{queue}'", "number"
        return f"SELECT {rates.FCR} FROM contacts c WHERE {M}='{m}'", "number"
    if "review total" in q or "qa total" in q:
        return QA.format(m=m) + at, "number"
    if "product lines sold" in q:
        return ("SELECT SUM(i.quantity*i.unit_price) FROM sales s JOIN sale_items i ON i.sale_id=s.sale_id "
                f"WHERE s.status='completed' AND substr(s.sold_on,1,7)='{m}'"), "number"
    if "expired" in q:
        return f"SELECT COUNT(*) FROM subscriptions WHERE status='expired' AND substr(end_date,1,7)='{m}'", "number"
    if "cancelled" in q:
        return ("SELECT COUNT(*) FROM subscriptions s JOIN packages p ON p.package_id=s.package_id "
                f"WHERE s.status='cancelled' AND p.name='{package}'"), "number"
    if "satisfaction rating" in q:
        return f"SELECT AVG(s.satisfaction) FROM {rates.SURVEY} WHERE {M}='{m}'", "number"
    raise ValueError(f"no expected figure written for: {question}")


def shows(reply: dict[str, Any], want: list[list[float]], kind: str) -> bool:
    """Every expected row has a figure standing in the answer, at the precision the answer writes it."""
    if reply["kind"] != "result" or not want:
        return False
    text = str(reply["text"]).replace("\u2212", "-").replace(",", "")
    text = re.sub(r"\d{4}-\d{2}(-\d{2})?|\b\d{1,2} (?=[A-Z][a-z]{2})|(?:(?<=in )|(?<=Jan )|(?<=Feb )|(?<=Mar )|(?<=Apr )|(?<=May )|(?<=Jun )|(?<=Jul )|(?<=Aug )|(?<=Sep )|(?<=Oct )|(?<=Nov )|(?<=Dec )|(?<=January )|(?<=February )|(?<=March )|(?<=April ))20[23]\d\b", " ", text)
    found = [(float(f), len(f.partition(".")[2])) for f in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", text)]
    stands = lambda v: any(abs(f - v) <= 0.5 * 10 ** -p + 1e-9 for f, p in found)  # noqa: E731
    for row in want:
        figures = [float(x) for x in row if isinstance(x, (int, float))]  # a row's label is not a figure
        if not figures:
            continue
        if kind == "package":
            if not all(stands(v) for v in figures):
                return False
        elif not (stands(figures[-1]) or (kind == "seconds" and stands(figures[-1] / 60))):
            return False
    return True


def judge(got: dict[str, Any], want: list[list[float]], kind: str, has_truth: bool) -> tuple[str, str]:
    """right (at once) | asked (a button gives it) | refused | wrong | wrong_button (only other numbers behind buttons)."""
    said = lambda r: (r["text"] or f"{r['message_id']}: {r['message']}").replace("\n", " / ")  # noqa: E731
    card = got["card"]
    if card["choices"]:
        read = f"choices {card['choices']} -> " + " || ".join(said(r)[:300] for r in got["replies"])
        if any(shows(r, want, kind) for r in got["replies"]):
            return "asked", read
        return ("wrong_button" if any(r["kind"] == "result" for r in got["replies"]) else "refused"), read
    if card["kind"] == "result":
        return ("right" if shows(card, want, kind) else "wrong"), said(card)
    if not has_truth:  # nothing of that name exists: saying so is the right behaviour
        return ("document" if kind == "doc" else "right_refusal"), said(card)
    return "refused", said(card)


# ------------------------------------------------------------------------------------------------ the definitions
ANSWERED = ("answered", "=", "1")
DEFINITIONS = [
    *[(n, t, w, top, bottom, p) for n, t, w, top, bottom, p in (
        ("service level", "calls", "SLA", [("+", "", [ANSWERED, ("wait_seconds", "<=", "20")])], [("+", "", [rates.OFFERED])], "percent"),
        ("abandoned share", "calls", "", [("+", "", [("abandoned", "=", "1")])], [("+", "", [rates.OFFERED])], "percent"),
        ("first contact resolution", "contacts", "FCR", [("+", "", [("resolved", "=", "1"), ("repeat_of_contact_id", "empty", "")])],
         [("+", "", [])], "percent"),
        ("net promoter score", "surveys", "NPS", [("+", "", [("score", ">=", "9")]), ("-", "", [("score", "<=", "6")])],
         [("+", "", [("score", "filled", "")])], "percent"),
        ("average handling time", "calls", "AHT", [("+", "talk_seconds", [ANSWERED]), ("+", "hold_seconds", [ANSWERED]),
                                                   ("+", "after_call_seconds", [ANSWERED])], [("+", "", [ANSWERED])], ""),
        ("customer satisfaction", "surveys", "CSAT", [("+", "satisfaction", [("satisfaction", "filled", "")])],
         [("+", "", [("satisfaction", "filled", "")])], ""),
        ("quality score", "quality_reviews", "", [("+", "total_score", [])], [("+", "", [])], ""),
    )],
]
PEOPLE_TABLES = ("agents", "customers")


def pieces(source: str, work: Path) -> tuple[Any, list[tuple[str, str, str, list, str]]]:
    """(name of the database, its questions as (id, question, sql, rows, kind))."""
    if source == "contact":
        return None, [(i, q, *wording_sql(q)) for i, q in json.loads((HERE / "practice.json").read_text(encoding="utf-8"))]
    raise ValueError(source)


# ------------------------------------------------------------------------------------------------ what was learned
class Words:
    """Watches the learning: every reply, every name or verb refused and by which rule, every choice."""

    def __init__(self) -> None:
        self.refused: collections.Counter = collections.Counter()
        self.calls: list[dict[str, Any]] = []
        self.chosen: list[dict[str, Any]] = []

    def watch(self, layer_learn: Any) -> None:
        name, verb, call, choose = (layer_learn.Checks.name, layer_learn.Checks.verb, layer_learn.Learner._call,
                                    layer_learn.Learner._choose)
        seen = self

        def rule(c: Any, subject: str, word: str, drop: bool, is_verb: bool) -> str:
            has = layer_learn._contains
            clean = " ".join(word.split()).strip(layer_learn._AROUND)
            if not is_verb and drop:
                filler = {f.casefold() for f in c.limits["filler_words"]}
                clean = " ".join(p for p in clean.split() if p.casefold().strip(".,;:()") not in filler)
            folded, tokens = clean.casefold(), clean.casefold().split()
            tests = []
            if is_verb:
                tests += [("more than two words or not letters", not tokens or len(tokens) > 2 or not all(t.isalpha() and len(t) > 2 for t in tokens)),
                          ("harmless or filler word", any(t in c.empty for t in tokens)),
                          ("condition / question word", any(t in c.never and t not in c.states for t in tokens)),
                          ("another entry's own name", any(c.one(folded) in n for n in c.own_one.values()))]
            else:
                tests += [("too long or has a digit", len(tokens) > int(c.limits["max_words"]) or len(clean) > int(c.limits["max_length"]) or any(x.isdigit() for x in clean)),
                          ("the entry's own name already", folded in c.own.get(subject, ())),
                          ("another entry's own name", any(c.one(clean) in n for o, n in c.own_one.items() if o != subject)),
                          ("money word of another kind", drop and bool({w for w in c._ones(clean) if w in c.money} - c.kinds.get(subject, frozenset()))),
                          ("condition / question word", any(has(clean, b) for b in c.blocked))]
            tests += [("personal name", any(has(clean, b) for b in c.personal)),
                      ("a stored value", folded in c.stored or any(v in folded and has(folded, v) for v in c.stored))]
            return next((t for t, hit in tests if hit), "other")

        def name_w(c: Any, subject: str, word: Any, *, drop_filler: bool = True) -> str:
            out = name(c, subject, word, drop_filler=drop_filler)
            if not out and isinstance(word, str):
                seen.refused[(subject, "name", word, rule(c, subject, word, drop_filler, False))] += 1
            return out

        def verb_w(c: Any, word: Any) -> str:
            out = verb(c, word)
            if not out and isinstance(word, str):
                seen.refused[(seen.table, "verb", word, rule(c, "", word, False, True))] += 1
            return out

        def call_w(learner: Any, text: str, system: str, schema: Any, tokens: int) -> Any:
            began = time.monotonic()
            going, reply = call(learner, text, system, schema, tokens)
            seen.calls.append({"asked": text[:200], "reply": reply, "seconds": round(time.monotonic() - began, 1)})
            print(f"LEARN call {len(seen.calls)} {seen.calls[-1]['seconds']}s {text[:90]!r}", flush=True)
            return going, reply

        def choose_w(learner: Any, checks: Any, subject: str, what: str, meaning: str, columns: Any, candidates: Any) -> Any:
            going, names = choose(learner, checks, subject, what, meaning, columns, candidates)
            seen.chosen.append({"subject": subject, "what": what, "offered": list(candidates), "kept": names})
            return going, names

        verbs = layer_learn.Checks.verbs

        def verbs_w(c: Any, item: Any, reply: Any) -> Any:
            seen.table = item["table"]
            return verbs(c, item, reply)

        self.table = ""
        layer_learn.Checks.name, layer_learn.Checks.verb, layer_learn.Checks.verbs = name_w, verb_w, verbs_w
        layer_learn.Learner._call, layer_learn.Learner._choose = call_w, choose_w

    def write(self, path: Path, published: list[tuple[str, dict]], seconds: float) -> None:
        lines = [f"# What the Build learned ({seconds:.0f} s, {len(self.calls)} model calls)", "",
                 "## Published per entry (names the answers can use, and verbs)"]
        for subject, content in sorted(published):
            lines.append(f"- {subject}: names={content.get('names')} verbs={content.get('verbs')} meaning={content.get('meaning', '')[:90]!r}")
        lines += ["", "## Words the model's own choice call dropped"]
        lines += [f"- {c['subject']} ({c['what']}): dropped={[w for w in c['offered'] if w not in c['kept']]} kept={c['kept']}" for c in self.chosen]
        lines += ["", "## Words the code checks threw away, by rule"]
        lines += [f"- [{why}] {kind} {word!r} for {subject}" for (subject, kind, word, why) in sorted(self.refused, key=lambda k: (k[3], k[0]))]
        lines += ["", "## Raw replies"]
        lines += [f"- {c['seconds']}s {c['asked'][:100]!r}\n  {json.dumps(c['reply'], ensure_ascii=False)}" for c in self.calls]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def replay(bench: Any, words: Path) -> None:
    """The words a run has learned, published again as the learning publishes them: the same questions without a model."""
    import ast

    from autorag.engine import knowledge_build as kb, knowledge_layer as kl

    items = []
    text = words.read_text(encoding="utf-8").split("## Words the model's own choice call dropped")[0]
    for subject, names, verbs, meaning in re.findall(r"^- (.+?): names=(\[.*?\]) verbs=(None|\[.*?\]) meaning=(.*)$", text, re.M):
        items.append(kl.suggestion_item(subject, names=ast.literal_eval(names), meaning=ast.literal_eval(meaning),
                                        verbs=ast.literal_eval(verbs) or []))
    store = bench.w.store
    kb.republish(store, store.active_generation(), add_items=items)
    print("REPLAY", len(items), "entries", flush=True)


def yes_per_table(knowledge: Any, user: str) -> int:
    """The "Yes to all ticked" of the understood page, one per table (which figures are added up)."""
    from autorag.ui import understood_pages as up

    done = 0
    for doubt in (up.collect(knowledge, user) or {}).get("doubts", ()):
        for item in doubt.get("items", ()):
            done += up._column(knowledge, up.collect(knowledge, user), item["subject"], item["yes"]["choice"], "admin") == "saved"
    return done


# ------------------------------------------------------------------------------------------------ where it stopped
WHY = ("unused", "checks", "unexplained_verbs", "undefined", "no_substitute", "cannot", "_cannot", "date_problem", "misplaced",
       "unknown", "head", "_nothing_called", "word_reason", "row_value", "asked_operations", "_dropped_verbs",
       "asks_closed_names", "price_asked", "one_record_for_a_total", "date_choice", "_per")


@contextlib.contextmanager
def traced(rets: list, lines: collections.Counter):
    from autorag.engine import plan_rules, plan_way, question_plan

    files = {m.__file__ for m in (plan_way, plan_rules, question_plan)}

    def tr(frame: Any, event: str, arg: Any) -> Any:
        f = frame.f_code.co_filename
        if f not in files:
            return None
        base = os.path.basename(f)

        def local(frame: Any, event: str, arg: Any) -> Any:
            if event == "line" and re.match(r"(continue|break)\b|why\.append|why\[:\]|return None",
                                            linecache.getline(f, frame.f_lineno).strip()):
                lines[f"{base}:{frame.f_lineno} {frame.f_code.co_name}"] += 1
            if event == "return" and arg and frame.f_code.co_name in WHY:
                rets.append(f"{frame.f_code.co_name} -> {str(arg)[:150]}")
            return local

        return local

    sys.settrace(tr)
    try:
        yield
    finally:
        sys.settrace(None)


def leaflet_search(bench: Any, db: Path, index: Path) -> Any:
    """The leaflets beside the database, loaded the app's way; question -> the passages it would show. None: no leaflet."""
    from autorag.engine import doc_index, pdf_library

    paths = sorted(db.parent.glob("*.pdf"))
    if not paths:
        return None
    done = pdf_library.build_pdf_index(paths, index_path=index, config=bench.w.svc.load(), svc=bench.w.svc, folder="leaflets")
    print("LEAFLETS", done["indexed"], done["warnings"], flush=True)
    who = doc_index.Principal(bench.user, frozenset(), True)
    return lambda question: pdf_library.search_pdf_passages(index, question, svc=bench.w.svc, principal=who)


# ------------------------------------------------------------------------------------------------ one database
def measure(name: str, db: Path, questions: list, definitions: list, mode: str, ai: Any, server_box: list, args: Any) -> dict:
    from autorag import app_main
    from autorag.engine import answer_factory as af
    from autorag.engine import app_sources, generated_measures as gm, knowledge_build as kb, knowledge_layer as kl, layer_learn
    from autorag.engine.rights import AuthPolicySource

    began = time.monotonic()
    bench = bench_runner.Bench(db, {"dialog_way": "on"} if mode == "led" else {})
    print(f"BUILD {name} seconds={time.monotonic() - began:.0f}", flush=True)
    server = runner = None
    if not args.replay:
        server, runner = rates.serve(bench, args.model_cache.resolve())
        server_box.append(server)

    def components() -> tuple:
        return app_main.build_source_components(
            kb.KnowledgeSource(bench.src, bench.w.connect), store=bench.w.store, config=bench.w.cfg,
            config_service=bench.w.svc, pack=app_sources.assigned_pack(bench.w.cfg, bench.w.svc, None) or {},
            egress=bench.egress, audit=bench.w.audit, gate=af.make_gate(bench.w.svc, AuthPolicySource(bench.auth)), auth=bench.auth)

    knowledge = components()[2]
    learner = None
    spent = collections.Counter()
    if args.meanings:  # the admin's switch "AI suggests how people ask"
        plain = bench.w.svc.engine_setting
        bench.w.svc.engine_setting = lambda section, key: True if key == "asking_words" else plain(section, key)
        for job in ("_rates", "_states"):
            def timed(learner, *a, job=job, call=getattr(layer_learn.Learner, job)):
                start = time.monotonic()
                call(learner, *a)
                spent[job] += time.monotonic() - start
            setattr(layer_learn.Learner, job, timed)
    if args.replay:
        replay(bench, args.replay)
    else:
        words = Words()
        words.watch(layer_learn)
        learner = layer_learn.Learner(lambda: knowledge, runner, bench.w.svc)
        learner.states = lambda: components()[0].states_for_model(bench.user)
        began = time.monotonic()
        learner.learn_now()
        while time.monotonic() - began < args.learn_seconds:
            learner.step()
            status = learner.status()
            print("LEARN", name, status["state"], status["text"], flush=True)
            if status["state"] == "done":
                break
            learner.learn_now()
        learned_seconds = time.monotonic() - began
        with bench.w.store.reader_for(bench.w.store.active_generation()) as reader:
            published = [(i.subject, i.content) for i in reader.read_items() if i.kind == kl.SUGGESTION_KIND]
        print("BUILDTIME", name, "learn", round(learned_seconds), "of it for how people ask",
              {k: round(v) for k, v in spent.items()}, flush=True)
        words.write(args.out / f"words-{name}-{mode}.md", published, learned_seconds)

    # the common Yes: the recommended choices, and the name card of every table that is not about people
    print("YES recommended", knowledge.recommended(by="admin"), flush=True)
    print("YES per table", yes_per_table(knowledge, bench.user), flush=True)
    for card in gm.list_proposals(bench.w.model()):
        if card.kind == gm.P_NAMES:
            yes = card.table.split(".")[-1].casefold() not in PEOPLE_TABLES and not card.decision
            print("NAME-CARD", card.table, card.column, "yes" if yes else "left", flush=True)
            if yes:
                gm.confirm_one(bench.w.store, bench.w.model(), card.subject, gm.USE, by="admin")
    bench.engine = components()[0]
    typed = []
    if definitions:
        rates.DEFINITIONS[:] = definitions
        typed = rates.type_definitions(bench)
        for d in typed:
            print("DEFINITION", json.dumps(d), flush=True)
        if args.meanings and learner is not None:  # the words for the typed rates, then the one Yes on the list
            began = time.monotonic()
            learner.learn_now()
            learner.step()
            from autorag.ui import understood_pages as up

            rows = up.collect(knowledge, bench.user)["suggested"]
            fields = {}
            for i, row in enumerate(rows):
                fields.update({f"s_{i}": row["subject"], f"w_{i}": row["word"], f"t_{i}": "1"})
            print("MEANINGS", round(time.monotonic() - began), "s, words", len(rows), up.answer_words(knowledge, bench.user, fields),
                  flush=True)
            for row in rows:
                if row["subject"].startswith("rate:"):
                    print("RATE-WORD", row["means"][:40], "|", row["word"], flush=True)
            bench.engine = components()[0]
    try:
        leaflets = leaflet_search(bench, db, args.out / f"leaflets-{name}-{mode}.sqlite")
    except Exception as exc:  # noqa: BLE001 - a measurement gap, said
        print("LEAFLETS NOT LOADED", type(exc).__name__, exc, flush=True)
        leaflets = None
    records = []
    for n, (ident, question, sql, kind) in enumerate(questions):
        if args.only and ident not in args.only.split(","):
            continue
        with sqlite3.connect(db) as conn:
            want = [list(r) for r in conn.execute(sql).fetchall() if r[0] is not None] if sql else []
        rets: list = []
        lines: collections.Counter = collections.Counter()
        try:
            with traced(rets, lines):
                got = bench_runner.ask_one(bench.engine, None if mode == "off" else runner, bench.user, f"c{n}", question)
            verdict, read = judge(got, want, kind, bool(sql))
            seconds = got["seconds"]
            card = got["card"]
            if kind == "doc" and card["kind"] != "result" and not card["choices"]:  # the app then shows the leaflet
                found = leaflets(question) if leaflets else []
                verdict = "document" if found else "refused"
                read = f"leaflet passages {len(found)}: {found[0].text[:300]}" if found else f"no leaflet passage; {read}"
        except Exception as exc:  # noqa: BLE001 - a crash is a result
            verdict, read, seconds = "refused", f"ERROR {type(exc).__name__}: {exc}", 0
        record = {"id": ident, "question": question, "kind": kind, "verdict": verdict, "want": want, "read": read[:1500],
                  "seconds": seconds}
        if verdict != "right":
            record["rets"] = [f"{v}x {t}" for t, v in collections.Counter(rets).most_common(12)]
            record["lines"] = [f"{t} x{v}" for t, v in lines.most_common(20)]
        records.append(record)
        print(f"{verdict.upper():12} {ident} {seconds}s {question} | want={want[:2]} | {read[:500]}", flush=True)
    counts = dict(collections.Counter(r["verdict"] for r in records))
    print("COUNTS", name, mode, json.dumps(counts), flush=True)
    if server is not None:
        server.stop()
        server_box.remove(server)
    bench.close()
    return {"database": name, "mode": mode, "counts": counts, "definitions": typed, "records": records}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("contact", "other"), required=True)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--mode", choices=("off", "ai", "led"), default="off")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--learn-seconds", type=int, default=5400)
    parser.add_argument("--replay", type=Path, help="words-*.md of a run that learned: its words, no model")
    parser.add_argument("--only", default="", help="question ids")
    parser.add_argument("--meanings", action="store_true", help="the AI's words for typed rates, then the one Yes")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    logging.getLogger("autorag").setLevel(logging.ERROR)
    servers: list = []
    try:
        if args.set == "contact":
            _, questions = pieces("contact", args.out)
            runs = [("contact", args.db.resolve(), questions, DEFINITIONS)]
        else:
            import waits

            work = Path(tempfile.mkdtemp(prefix="ccwords-"))
            runs = []
            for name, make, asked in waits.SIX[:2]:  # clinic and shop
                path = work / f"{name}.sqlite"
                with contextlib.closing(sqlite3.connect(path)) as conn, conn:
                    make(conn)
                runs.append((name, path, [(f"{name}{i}", q, s, "number") for i, (q, s) in enumerate(asked)], []))
        for name, db, questions, definitions in runs:
            result = measure(name, db, questions, definitions, args.mode, None, servers, args)
            (args.out / f"ask-{name}-{args.mode}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                                                   encoding="utf-8")
        return 0
    finally:
        for server in servers:
            with contextlib.suppress(Exception):
                server.stop()


if __name__ == "__main__":
    sys.exit(main())
