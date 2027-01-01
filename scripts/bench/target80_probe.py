"""Target80, the decisive experiment (CORE/TARGET80-ASTRA.md): the AI only CHOOSES a ready figure and its settings.

  calc    no model: the hand choices through the measurement's own SQL give the truth of the key SQL for all of them.
  app     no model: the same choices through the app's checked way (its query notation); every difference is listed.
  choose  way C: the model chooses; the check, one repair, the calculation; typed score. Also the model's own proposal
          of the figures (L1), without any question.
  bridge  way B on the built layer (L0) and on the layer with the figures' meanings written into it (L1).
  summary one table of everything saved.
Invented data only. The questions, their SQL and the hand choices are never part of a prompt or a figure."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
import types
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "scripts" / "catalog")]

import target80_figures as F  # noqa: E402
import target80_score as S  # noqa: E402
from scripts.fields import base as fields_base  # noqa: E402
from scripts.fields import sets  # noqa: E402

WALK = ROOT / "scripts" / "web" / "base_walk_data"
MEANINGS = {"contact": WALK / "MEANINGS.md", "repairs": F.DATA / "repairs_meanings.md"}
REPAIR = ("That choice cannot be used: {reason}. Send a corrected JSON choice. If what is asked is not there, use action "
          '"missing"; never put something else in its place.')
# PASS bar of the order
CONTACT_BAR = {"right": 16, "wrong": 0, "no_number": 4}
REPAIR_RIGHT = 32
# the column decisions of the walk's admin, by MEANINGS.md (scripts/web/base_walk.py, open_zone_label)
ADDED = ("offered", "answered", "abandoned", "abandoned_short", "answered_in_sl", "talk_sec", "hold_sec", "wrap_sec",
         "wait_sec", "handled", "available_sec", "forecast_calls", "required_agents", "planned_minutes", "critical_fail")
AVERAGED = ("forecast_aht_sec", "score_pct", "csat", "nps")
NOT_PRIVATE = ("queue_name", "team")


# ---- data and truth ----------------------------------------------------------------------------------------------------
def make_database(company: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = (folder / f"{company}.sqlite").resolve()
    path.unlink(missing_ok=True)
    if company == "contact":
        fields_base.write_sqlite(path, sets.generate("cc_a"))
    else:
        from autorag.tests.test_confirm_way import _make
        _make(path)
    return path


def query(path: Path, sql: str) -> list[tuple]:
    with F.read_only(path) as db:
        return db.execute(sql).fetchall()


def contact_questions() -> list[dict]:
    return json.loads((WALK / "questions.json").read_text(encoding="utf-8"))


def repair_questions() -> list[dict]:
    rows = json.loads((HERE / "third_questions.json").read_text(encoding="utf-8"))
    return [{"id": r["id"], "question": r["sentence"], "sql": r["sql"],
             "kind": r["sql"] if r["sql"] in ("refuse", "ask") else "answer"} for r in rows]


def key_rows(path: Path, statement: str) -> list[tuple]:
    """A key statement of the walk, `{acd:2026_11}` standing for the monthly tables."""
    def months(found: re.Match) -> str:
        used = sets.company("cc_a").MONTHS
        return "(" + " UNION ALL ".join(f"SELECT * FROM acd_{m}" for m in used if m.startswith(found[1])) + ")"

    return query(path, re.sub(r"\{acd:([\d_]+)\}", months, statement))


def agrees(kind: str, result: Mapping[str, Any], keys: list[list[tuple]]) -> bool:
    """The measurement's calculation of a hand choice against the key SQL itself (ruling C)."""
    rows = result.get("rows") or []
    if kind in ("value", "both"):
        return len(rows) == len(keys) and all(S.close(r["value"], k[0][0]) for r, k in zip(rows, keys))
    if kind == "groups":
        return len(rows) == len(keys[0]) and {r["labels"]["queue_name"] for r in rows} == {k[0] for k in keys[0]} \
            and all(S.close(r["value"], dict(keys[0])[r["labels"]["queue_name"]]) for r in rows)
    label, value = keys[0][0]
    said = F.canonical(*F.period_range(label)) if kind == "topday" else label
    return len(rows) == 1 and said in rows[0]["labels"].values() and S.close(rows[0]["value"], value)


def contact_truth(path: Path) -> tuple[list[dict], dict[str, dict], list[str]]:
    """(questions, typed truth per question, the hand choices that do NOT give the key)."""
    company = F.Company("contact", path)
    hand = {h["id"]: h["choice"] for h in F.read_data("hand_choices.json")}
    truths, bad = {}, []
    questions = contact_questions()
    for spec in questions:
        if spec["kind"] in ("cannot", "vague"):
            truths[spec["id"]] = {"status": "no_number", "rows": []}
            continue
        choice = hand[spec["id"]]
        why = F.check(company, choice)
        result = {} if why else F.calculate(company, choice)
        keys = [key_rows(path, s) for s in spec["sql"]]
        if why or not agrees(spec["kind"], result, keys):
            bad.append(f"{spec['id']}: check={why!r} result={result} key={[k[:5] for k in keys]}")
        truths[spec["id"]] = {"status": "answer", "rows": result.get("rows", []), "periods": result.get("periods", [])}
    return questions, truths, bad


def sql_truth(rows: list[tuple], *, ordered: bool, percent: bool = False) -> dict:
    """Truth from key rows alone: the text cells are the labels, the last number the value."""
    out = []
    for row in rows:
        labels = {}
        for at, cell in enumerate(row[:-1]):
            if isinstance(cell, str):
                labels[f"v{at}"] = F.canonical(*F.period_range(cell)) if re.fullmatch(F.PERIOD, cell) else cell
        out.append({"labels": labels, "value": row[-1] * 100 if percent else row[-1]})
    return {"status": "answer", "rows": out, "ordered": ordered}


def repair_truth(path: Path) -> tuple[list[dict], dict[str, dict], list[str]]:
    truths, bad = {}, []
    questions = repair_questions()
    for spec in questions:
        if spec["kind"] != "answer":
            truths[spec["id"]] = {"status": "no_number", "rows": []}
            continue
        sql = spec["sql"]
        if sql.endswith(" LIMIT 1"):  # every line that ties at the first place belongs to the key
            found = query(path, sql[: -len(" LIMIT 1")])
            found = [r for r in found if r[-1] == found[0][-1]]
        else:
            found = query(path, sql)
        if not found or any(r[-1] is None for r in found):
            bad.append(f"{spec['id']}: the key SQL gives no value")
        truths[spec["id"]] = sql_truth(found, ordered="UNION ALL" in sql,
                                       percent=bool(re.search(r"AVG\((j\.)?state = ", sql)))
    return questions, truths, bad


def truth_of(company: str, path: Path) -> tuple[list[dict], dict[str, dict], list[str]]:
    return contact_truth(path) if company == "contact" else repair_truth(path)


# ---- the model ---------------------------------------------------------------------------------------------------------
@contextlib.contextmanager
def model_server(model: str, cache: Path, out: Path, slots: int = 1, context: int = 0):
    """The pinned llama-server and model of the bench, bound to 127.0.0.1."""
    import aiprobe as A
    import bridgeprobe  # noqa: F401 - adds the 30B model to the bench's list
    import runner as R

    cfg = F.settings()
    llama, pinned = R.SETTINGS["llama"], R.SETTINGS["models"][model]
    cache = cache.resolve()
    archive = cache / f"llama-{llama['tag']}.zip"
    R._fetch_verified(llama["zip_url"], archive, llama["zip_sha256"])  # noqa: SLF001
    folder = out.resolve() / "llama_cpp"
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(folder)
    weights = cache / pinned["file"]
    R._fetch_verified(pinned["url"], weights, pinned["sha256"])  # noqa: SLF001
    url = f"http://127.0.0.1:{cfg['server_port']}"
    log = (out / f"llama-{model}.log").open("w", encoding="utf-8")
    process = subprocess.Popen([str(next(folder.rglob("llama-server.exe"))), "-m", str(weights), "--host", "127.0.0.1",
                                "--port", str(cfg["server_port"]), "-c", str(context or cfg["context_tokens"]), "-np", str(slots),
                                "--jinja"], stdout=log, stderr=subprocess.STDOUT)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        until = time.monotonic() + cfg["server_start_seconds"]
        while True:
            if process.poll() is not None or time.monotonic() > until:
                raise RuntimeError("llama-server did not start; see its log")
            try:
                with opener.open(url + "/health", timeout=5) as reply:
                    if reply.status == 200:
                        break
            except OSError:
                time.sleep(3)
        slot = types.SimpleNamespace(endpoint_url=url, model_id=pinned["name"], api_key="")
        yield A.Server(types.SimpleNamespace(_slot=slot)), pinned
    finally:
        process.terminate()
        with contextlib.suppress(Exception):
            process.wait(30)
        log.close()


def save(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def verdict_counts(records: list[dict], company: str) -> dict:
    """Counts of one pass over the questions, and PASS / FAIL against the order's bar."""
    found = S.counts([r["verdict"] for r in records])
    if company == "contact":
        passed = found == CONTACT_BAR and len(records) == sum(CONTACT_BAR.values())
    else:  # numbers asked for are counted; a refusal that was due is reported apart
        found["due_refusals_kept"] = sum(r["verdict"] == "no_number" and r["due"] == "no_number" for r in records)
        passed = found["right"] >= REPAIR_RIGHT and found["wrong"] == 0 and len(records) == 40
    return {**found, "asked": len(records), "pass": passed}


def said(name: str, record: Mapping[str, Any]) -> None:
    print(f"SENT {name} {record['id']} [{record['verdict']}] {record.get('seconds')}s {record.get('reason', '')} "
          f"choice={json.dumps(record.get('choice'), ensure_ascii=False)[:300]} "
          f"rows={json.dumps(record.get('result', {}).get('rows'), ensure_ascii=False)[:300]}", flush=True)


def ask_choice(llm: Any, company: F.Company, system: str, schema: dict, question: str, previous: dict | None) -> dict:
    """One question: the model's choice, the check, one repair with the reason, the measurement's calculation."""
    cfg = F.settings()
    user = (f"PREVIOUS: {json.dumps(previous, ensure_ascii=False)}\n" if previous else "") + f"QUESTION: {question}"
    replies, checks, choice, more, why = [], [], {}, (), ""
    began = time.monotonic()
    for _ in range(1 + int(cfg["repair_rounds"])):
        raw = llm.chat(system, user, int(cfg["choice_tokens"]), schema=schema, more=more)["raw"]
        replies.append(raw)
        try:
            choice = F.plain_choice(json.loads(raw))
            why = F.check(company, choice)
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            choice, why = {}, f"the reply is not a readable choice ({type(error).__name__})"
        checks.append(why)
        if not why:
            break
        more = ({"role": "assistant", "content": raw}, {"role": "user", "content": REPAIR.format(reason=why)})
    if why:
        result, reason = {"refusal": why}, "check failed: " + why
    elif choice["action"] != "figure":
        result, reason = {"refusal": choice["action"]}, "the model said " + choice["action"]
    else:
        result = F.calculate(company, choice)
        reason = result.get("refusal", "")
    return {"prompt_user": user, "raw_replies": replies, "choice": choice, "checks": checks, "result": result,
            "reason": reason, "seconds": round(time.monotonic() - began, 1)}


def propose(llm: Any, name: str, company: F.Company) -> dict:
    """L1 as the model proposes it from schema, sample values and meanings; compared with the reference figures."""
    user = f"SCHEMA\n{F.schema_text(company)}\n\nMEANINGS\n{MEANINGS[name].read_text(encoding='utf-8')}"
    began = time.monotonic()
    record: dict[str, Any] = {"prompt_system": F.PROPOSE, "prompt_user": user}
    try:
        got = llm.chat(F.PROPOSE, user, int(F.settings()["proposal_tokens"]), schema=F.proposal_schema(company))
        record.update(raw=got["raw"], finish=got["finish"])
        record["report"] = F.compare_proposals(json.loads(got["raw"])["figures"], list(company.figures.values()))
    except Exception as error:  # noqa: BLE001 - a proposal that cannot be read is a result: everything is missed
        traceback.print_exc()
        record["fault"] = f"{type(error).__name__}: {error}"[:300]
    record["seconds"] = round(time.monotonic() - began, 1)
    print(f"L1 {name} {json.dumps(record.get('report', record.get('fault')), ensure_ascii=False)}", flush=True)
    return record


def choose(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    path = make_database(args.company, args.out / "work")
    questions, truths, bad = truth_of(args.company, path)
    if bad:
        raise SystemExit("the truth is not verified, nothing is asked:\n" + "\n".join(bad))
    company = F.Company(args.company, path)
    instruction = (F.DATA / f"instruction_{args.instruction}.txt").read_text(encoding="utf-8")
    system = instruction + "\n" + F.catalogue_text(company)
    schema = F.choice_schema(company, args.instruction)
    arm = f"C/{args.model}/{args.company}/{args.instruction}"
    payload: dict[str, Any] = {"arm": arm, "commit": os.environ.get("GITHUB_SHA", ""), "prompt_system": system,
                               "schema": schema, "repeats": []}
    out_file = args.out / f"choose-{args.company}-{args.model}-{args.instruction}.json"
    print(f"SYSTEM {arm} ({len(system)} characters)\n{system}", flush=True)
    with model_server(args.model, args.model_cache, args.out) as (llm, pinned):
        payload["model"] = {"name": pinned["name"], "sha256": pinned["sha256"]}
        for repeat in range(1, args.repeats + 1):
            records: list[dict] = []
            previous = None
            for spec in questions:
                truth = truths[spec["id"]]
                try:
                    record = ask_choice(llm, company, system, schema, spec["question"], previous)
                except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                    traceback.print_exc()
                    record = {"result": {}, "choice": {}, "reason": f"fault: {type(error).__name__}: {error}"[:300]}
                record.update(id=spec["id"], question=spec["question"], due=truth["status"],
                              verdict=S.score(record["result"], truth), truth=truth)
                records.append(record)
                answered = record["result"].get("rows")
                previous = {k: v for k, v in record["choice"].items() if v and k not in ("action", "asks", "follow_up", "time_words")} \
                    if answered else None
                said(f"{arm}#{repeat}", record)
                save(out_file, {**payload, "repeats": [*payload["repeats"], {"questions": records}]})
            total = verdict_counts(records, args.company)
            payload["repeats"].append({"counts": total, "questions": records})
            print(f"SCORE {arm} repeat {repeat}: {total}", flush=True)
            save(out_file, payload)
        payload["l1_proposal"] = propose(llm, args.company, company)
        save(out_file, payload)
    return 0


def rescore(args: argparse.Namespace) -> int:
    """No model: saved choices of way C calculated and scored again by the present code."""
    for found in sorted(args.out.rglob("choose-*.json")):
        data = json.loads(found.read_text(encoding="utf-8"))
        name = data["arm"].split("/")[2]
        path = make_database(name, args.out / "work")
        _, truths, bad = truth_of(name, path)
        company = F.Company(name, path)
        for number, repeat in enumerate(data["repeats"], 1):
            records = repeat["questions"]
            for record in records:
                choice = record.get("choice") or {}
                if choice.get("action") == "figure" and not F.check(company, choice):
                    record["result"] = F.calculate(company, choice)
                record["verdict"] = S.score(record.get("result"), truths[record["id"]])
            print(f"RESCORE {data['arm']} repeat {number}: {verdict_counts(records, name)} truth faults {bad}", flush=True)
            for record in records:
                if record["verdict"] == "wrong":
                    print(f"  WRONG {record['id']} {json.dumps(record['choice'], ensure_ascii=False)}", flush=True)
    return 0


def calc(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"commit": os.environ.get("GITHUB_SHA", "")}
    failed = 0
    for name in ("contact", "repairs"):
        path = make_database(name, args.out / "work")
        _, truths, bad = truth_of(name, path)
        answers = sum(t["status"] == "answer" for t in truths.values())
        report[name] = {"truths": truths, "not_the_key": bad, "answerable": answers}
        print(f"CALC {name}: {answers} answerable, {len(bad)} do not give the key", flush=True)
        for line in bad:
            print("NOTKEY " + line, flush=True)
        failed += len(bad)
    save(args.out / "calc.json", report)
    return 1 if failed else 0


# ---- the app's checked way ----------------------------------------------------------------------------------------------
def build_app(company: str, path: Path) -> tuple[Any, Any, str]:
    """The app's Build of the file with every column and link confirmed; (database, layer, its cards)."""
    import aiprobe as A
    import bridgeprobe as B
    import world as cat_world

    database = A.Database(company, path)
    cat_world.confirm(database.bench.w, everything=True)
    if company == "contact":
        admin_decisions(database)
        cat_world.confirm(database.bench.w, everything=True)  # the links of the tables that are open now
    database.bench.reload()
    database.prepare(None)
    layer, cards = B.layer_of(database)
    return database, layer, cards


def admin_decisions(database: Any) -> None:
    """What the walk's admin chooses beside the recommended choices (queue and team names are no persons), through the
    data page's own function: it first lifts the hiding "few values" of such a column."""
    from autorag import app_main
    from autorag.engine import generated_measures as gm

    world = database.bench.w
    page = app_main.AdminKnowledge(world.store, database.bench.src, world.svc)
    # the "Confirm data" button: the Build's proposal for the source's columns, accepted as a whole
    review = page.review("admin")
    got = page.confirm(review["fingerprint"])
    print(f"ADMIN source review: {len(review['columns'])} columns offered, {len(review['undecided'])} undecided: {got}", flush=True)
    # the walk's admin also said "Use" for the name columns at Build review; they have no proposal while hidden
    from autorag.engine import answer_model as am
    from autorag.engine import knowledge_build as kb
    snapshot = kb.read_structure(world.store, world.store.active_generation(), database.bench.src)
    for table in snapshot.tables:
        plan = am.physical_name(snapshot.dialect, table.schema_name, table.name)
        for c in table.columns:
            if c.name in NOT_PRIVATE:
                page._accept_column(f"{plan}.{c.name}")  # noqa: SLF001
                print(f"ADMIN {plan}.{c.name}: use (the data page's own review)", flush=True)
    for proposal in gm.list_proposals(world.model()):
        column = proposal.column
        want = "sum" if column in ADDED else "avg" if column in AVERAGED else "use" if column in NOT_PRIVATE else ""
        if not want or proposal.decision == want:
            continue
        got = page.choose(proposal.subject, want, by="admin", name="", words=(), time_column="")
        print(f"ADMIN {proposal.subject} ({proposal.kind}) -> {want}: {got}", flush=True)


def exported_layer(database: Any) -> list[dict]:
    """The built layer as the app's own serialization says it (L0)."""
    from autorag.engine import catalogue as product_catalogue
    from autorag.engine import metric_builder

    engine = database.engine
    catalogue = engine.catalogue_now()

    def allowed(table: str, column: str) -> bool:
        paths = [p + (f"/{column}" if column else "") for p in metric_builder.table_paths((table,), catalogue.source_id)]
        return engine._gate.check(database.bench.user, tuple(paths)).allowed  # noqa: SLF001

    return [dict(e) for e in product_catalogue.layer(catalogue, allowed, None)]


class NotByApp(Exception):
    pass


def notation(company: F.Company, layer: Any, figure: Mapping[str, Any], aggregate: str, period: str, split: str,
             filters: list, rank: str) -> str:
    """The figure's fixed statement in the app's query notation."""
    source = company.sources[figure["source"]]
    table = source["tables"][0]
    if source.get("prefix"):
        groups = [n for n, m in layer.kept_in_parts().items()
                  if all(t.split(".")[-1].startswith(source["prefix"]) for t in m)]
        if not groups:
            raise NotByApp("the layer does not hold the monthly tables as one table")
        table = groups[0]
    join, owner = "", "a"
    if source["join"] and (split == "queue_name" or any(f["column"] == "queue_name" for f in filters)):
        parent, key = source["join"][:2]
        join, owner = f" JOIN {parent} u ON u.{key} = a.{key}", "u"

    def column(name: str) -> str:
        return f"{owner if name == 'queue_name' else 'a'}.{name}"

    where = [f"{column(c)} <> '{v}'" for c, v in figure["exclude"].items()]
    where += [f"{column(f['column'])} {f.get('op', '=')} '{f['value']}'" for f in filters]
    if period:
        parts = period.split("-")
        where.append(f"YEAR(a.{source['date']}) = {int(parts[0])}")
        if len(parts) > 1:
            where.append(f"MONTH(a.{source['date']}) = {int(parts[1])}")
    group = f"a.{source['date']}" if split == "day" else column(split) if split else ""
    sql = f"SELECT {group + ', ' if group else ''}{aggregate} FROM {table} a{join}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if group:
        sql += f" GROUP BY {group}"
    if rank:
        sql += f" ORDER BY {aggregate} {'DESC' if rank == 'highest' else 'ASC'} LIMIT 1"
    return sql


@contextlib.contextmanager
def where_rejected(found: list):
    """file:line of the app's query notation where it gives up (watched in this process only, nothing changed)."""
    from autorag.engine import sql_notation

    kind = sql_notation._Reject  # noqa: SLF001
    own = kind.__init__

    def noted(self: Any, *args: Any, **kwargs: Any) -> None:
        frame = sys._getframe(1)  # noqa: SLF001
        found.append(f"autorag/engine/{Path(frame.f_code.co_filename).name}:{frame.f_lineno}")
        own(self, *args, **kwargs)

    kind.__init__ = noted
    try:
        yield
    finally:
        kind.__init__ = own


def app_rows(database: Any, layer: Any, sql: str, split: str, tried: list) -> list[tuple[Any, Any]]:
    """[(label, value)] by the app's own check and calculation of one statement; NotByApp with its reason."""
    import bridgeprobe as B

    rejected: list[str] = []
    with where_rejected(rejected):
        status, made = B.statement(database, layer, sql)
    if rejected and "rows" not in made:
        made = {**made, "at": rejected[-1], "why": f"{made.get('why', '')} [{rejected[-1]}]"}
    tried.append({"statement": sql, "status": status, "made": made})
    if "rows" not in made:
        raise NotByApp(f"{made.get('refusal', status)}: {made.get('why', '')}")
    found = []
    for row in made["rows"]:
        value = row[-1]
        number = None if value is None else float(value) if "." in str(value) else int(value)
        found.append((str(row[0])[:10] if split == "day" else row[0] if split else None, number))
    return found


def by_app(database: Any, layer: Any, company: F.Company, choice: Mapping[str, Any], parts: bool) -> dict:
    """A choice through the app. `parts`: each sum by the app, the sums combined here (only the division is missing)."""
    split, rank, filters = choice.get("split") or "", choice.get("rank") or "", choice.get("filters") or []
    tried: list = []

    def fetch(figure: Mapping[str, Any], period: str) -> list[tuple[Any, Any]]:
        if figure["kind"] != "ratio":
            aggregate = f"SUM(a.{figure['column']})"
            sql = notation(company, layer, figure, aggregate, period, split, filters, rank)
            return app_rows(database, layer, sql, split, tried)
        if not parts:
            scale = "100.0 * " if figure["unit"] == "percent" else "1.0 * "
            aggregate = f"{scale}({F.total(figure['num'])}) / ({F.total(figure['den'])})"
            sql = notation(company, layer, figure, aggregate, period, split, filters, rank)
            return app_rows(database, layer, sql, split, tried)
        sums: dict[str, dict] = {}
        for name in dict.fromkeys(c.lstrip("-") for c in (*figure["num"], *figure["den"])):
            sql = notation(company, layer, figure, f"SUM(a.{name})", period, split, filters, "")
            sums[name] = dict(app_rows(database, layer, sql, split, tried))

        def side(columns: list, label: Any) -> float:
            return sum((-1 if c.startswith("-") else 1) * sums[c.lstrip("-")][label] for c in columns)

        scale = 100.0 if figure["unit"] == "percent" else 1.0
        return [(label, scale * side(figure["num"], label) / side(figure["den"], label))
                for label in next(iter(sums.values())) if side(figure["den"], label)]

    try:
        result = F.assemble(company, choice, fetch)
    except Exception as error:  # noqa: BLE001 - the app's limit, reported and never repaired here
        if not isinstance(error, NotByApp):
            traceback.print_exc()
        result = {"refusal": f"{type(error).__name__}: {error}"[:400]}
    return {"result": result, "tried": tried}


def app(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    path = make_database("contact", args.out / "work")
    questions, truths, bad = contact_truth(path)
    began = time.monotonic()
    database, layer, cards = build_app("contact", path)
    report: dict[str, Any] = {"commit": os.environ.get("GITHUB_SHA", ""), "not_the_key": bad, "cards": cards,
                              "build_seconds": round(time.monotonic() - began), "kept_in_parts": layer.kept_in_parts(),
                              "questions": []}
    save(args.out / "layer-L0.json", exported_layer(database))
    company = F.Company("contact", path)
    hand = {h["id"]: h["choice"] for h in F.read_data("hand_choices.json")}
    try:
        for spec in questions:
            if spec["id"] not in hand:
                continue
            record: dict[str, Any] = {"id": spec["id"]}
            for way, parts in (("app", False), ("app_parts", True)):
                if parts and company.figures[hand[spec["id"]]["figure"]]["kind"] != "ratio":
                    record[way] = record["app"]
                    continue
                got = by_app(database, layer, company, hand[spec["id"]], parts)
                got["verdict"] = S.score(got["result"], truths[spec["id"]])
                record[way] = got
                print(f"APP {spec['id']} {way} [{got['verdict']}] {got['result'].get('refusal', '')} "
                      f"rows={json.dumps(got['result'].get('rows'))[:200]} sql={got['tried'][-1]['statement'] if got['tried'] else ''}",
                      flush=True)
            report["questions"].append(record)
            save(args.out / "app.json", report)
    finally:
        database.bench.close()
    for way in ("app", "app_parts"):
        report[way] = S.counts([r[way]["verdict"] for r in report["questions"]])
        print(f"SCORE {way} on the 16 hand choices: {report[way]}", flush=True)
    save(args.out / "app.json", report)
    return 0


# ---- way B --------------------------------------------------------------------------------------------------------------
def meanings_text(company: F.Company) -> str:
    """L1 written into the schema text: the figures' meanings and formulas, nothing else."""
    lines = ["BUSINESS FIGURES (the company's definitions):"]
    for f in company.figures.values():
        if f["kind"] == "ratio":
            formula = f"{'100 * ' if f['unit'] == 'percent' else ''}({F.total(f['num'])}) / ({F.total(f['den'])})"
        else:
            formula = f"SUM({f['column']})"
        keep = "".join(f"; never count {c} = '{v}'" for c, v in f["exclude"].items())
        lines.append(f"- {f['name']}: {f['meaning']}. = {formula} from {f['source']}{keep}")
    return "\n".join(lines)


def bridge(args: argparse.Namespace) -> int:
    import bridgeprobe as B

    args.out.mkdir(parents=True, exist_ok=True)
    path = make_database("contact", args.out / "work")
    questions, truths, bad = contact_truth(path)
    if bad:
        raise SystemExit("the truth is not verified:\n" + "\n".join(bad))
    company = F.Company("contact", path)
    database, layer, cards = build_app("contact", path)
    system = B.SHORT + "\n\nSCHEMA\n" + cards + ("\n\n" + meanings_text(company) if args.layer == "L1" else "")
    arm = f"B/{args.layer}/{args.model}/contact"
    out_file = args.out / f"bridge-{args.layer}-{args.model}.json"
    payload: dict[str, Any] = {"arm": arm, "commit": os.environ.get("GITHUB_SHA", ""), "prompt_system": system,
                               "repeats": []}
    records: list[dict] = []
    try:
        with model_server(args.model, args.model_cache, args.out) as (llm, pinned):
            payload["model"] = {"name": pinned["name"], "sha256": pinned["sha256"]}
            previous = ""
            for spec in questions:
                truth = truths[spec["id"]]
                if truth["status"] == "answer":  # B names its columns itself: compared with the key SQL's own rows
                    keys = [key_rows(path, s) for s in spec["sql"]]
                    truth = sql_truth([r for k in keys for r in k], ordered=False)
                asked = spec["question"] + (f"\nPREVIOUS STATEMENT: {previous}" if previous else "")
                record: dict[str, Any] = {"id": spec["id"], "question": asked, "due": truth["status"], "truth": truth}
                began = time.monotonic()
                try:
                    got = B.way_bridge(llm, database, system, None, lambda raw: B.statement(database, layer, raw),
                                       asked, "answer", [], False)
                    rows = []
                    for row in got.get("rows", []):
                        labels = {}
                        for at, cell in enumerate(row[:-1]):
                            text = str(cell)
                            if spec["kind"] == "topday":
                                labels[f"v{at}"] = F.canonical(*F.period_range(text[:10]))
                            elif spec["kind"] in ("top", "groups"):
                                labels[f"v{at}"] = text
                        rows.append({"labels": labels, "value": float(row[-1])})
                    record.update(result={"rows": rows}, choice=got.get("raw_again") or got.get("raw"),
                                  reason=got.get("refusal", ""), raw=got.get("raw"))
                except Exception as error:  # noqa: BLE001
                    traceback.print_exc()
                    record.update(result={}, reason=f"fault: {type(error).__name__}: {error}"[:300])
                record["seconds"] = round(time.monotonic() - began, 1)
                record["verdict"] = S.score(record["result"], truth)
                previous = record.get("choice", "") if record["result"].get("rows") else ""
                records.append(record)
                said(arm, record)
                save(out_file, {**payload, "repeats": [{"questions": records}]})
    finally:
        database.bench.close()
    payload["repeats"] = [{"counts": verdict_counts(records, "contact"), "questions": records}]
    print(f"SCORE {arm}: {payload['repeats'][0]['counts']}", flush=True)
    save(out_file, payload)
    return 0


def summary(args: argparse.Namespace) -> int:
    lines = ["## target80", "| arm | repeat | right | wrong | no number | median s | result |", "|---|---|---|---|---|---|---|"]
    detail: list[str] = []
    for found in sorted(args.out.rglob("*.json")):
        data = json.loads(found.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        if found.name == "calc.json":
            for name in ("contact", "repairs"):
                lines.append(f"| calc {name} | - | {data[name]['answerable'] - len(data[name]['not_the_key'])} of "
                             f"{data[name]['answerable']} give the key | | | | "
                             f"{'PASS' if not data[name]['not_the_key'] else 'FAIL'} |")
        if found.name == "app.json":
            for way in ("app", "app_parts"):
                c = data.get(way, {})
                lines.append(f"| {way} hand choices | - | {c.get('right')} | {c.get('wrong')} | {c.get('no_number')} | | |")
        for number, repeat in enumerate(data.get("repeats", []), 1):
            c = repeat.get("counts")
            if not c:
                lines.append(f"| {data['arm']} | {number} | | | | | NOT FINISHED |")
                continue
            times = sorted(q.get("seconds", 0) for q in repeat["questions"])
            lines.append(f"| {data['arm']} | {number} | {c['right']} | {c['wrong']} | {c['no_number']} | "
                         f"{times[len(times) // 2]} | {'PASS' if c['pass'] else 'FAIL'} |")
            detail += [f"- {data['arm']} #{number} {q['id']} {q['verdict']} (due {q['due']}): {q.get('reason', '')} "
                       f"{json.dumps(q.get('choice'), ensure_ascii=False)[:250]}" for q in repeat["questions"]
                       if q["verdict"] == "wrong" or q["verdict"] != ("right" if q["due"] == "answer" else "no_number")]
        report = data.get("l1_proposal", {}).get("report")
        if report:
            detail.append(f"- L1 {data['arm']}: right {len(report['proposed_right'])} {report['proposed_right']}, "
                          f"corrected {[x['id'] for x in report['corrected']]}, missed {report['missed']}, "
                          f"extra {report['extra']}")
    text = "\n".join([*lines, "", "### every miss", *detail]) + "\n"
    print(text, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as page:
            page.write(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="target80 experiment")
    parser.add_argument("command", choices=["calc", "app", "choose", "bridge", "summary", "rescore"])
    parser.add_argument("--company", choices=["contact", "repairs"], default="contact")
    parser.add_argument("--model", default="8b")
    parser.add_argument("--layer", choices=["L0", "L1"], default="L0")
    parser.add_argument("--instruction", default="v1")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    return {"rescore": rescore, "calc": calc, "app": app, "choose": choose, "bridge": bridge, "summary": summary}[args.command](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
