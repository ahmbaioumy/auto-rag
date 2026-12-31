"""The chat with confirmation measured with the real model, through the app's own `answer`.

Each question is counted as: right_at_once | right_click (the right reading was OFFERED as a button) | refused |
caught (buttons or a sentence with "I assumed", none of them right) | wrong (a figure that is shown as the answer and is not,
or a reading without any mark, none right). The click is decided HERE from the key; the app and the model never see it, so
"offered" is not what an ordinary person gets: `first` is what the person who always takes the first button gets
(right | wrong | refused). Shown rows must be exactly the rows of the key: a list of all groups for "the highest" is wrong,
and all groups that tie at the last place of the key's own order belong to the key.
Databases: the app's own Build, then the admin's Yes to every column and link (as in the earlier measurements)."""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import time
import traceback
import unittest
from pathlib import Path
from typing import Any

import psutil
import sqlglot
from sqlglot import exp

import aiprobe as A
import notation_check as N
import runner as R

from autorag.engine.config import get_message

VERDICT = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["ONE", "ASK"]}},
           "required": ["verdict"], "additionalProperties": False}
VERDICT_ASK = ("Write no statement now. Reply ONE if the question says exactly one calculation over these tables, ASK if it "
               "could mean several or names nothing to count or add up.\nQUESTION: ")


def with_ties(path: Path, sql: str, key: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """The key of a ranked question with every row that ties at its last place: the same statement without its LIMIT, cut
    where the order's figure changes. Unchanged when the statement has no such form."""
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
        limit, order = tree.args.get("limit"), tree.args.get("order")
        if not isinstance(tree, exp.Select) or limit is None or order is None or tree.args.get("offset"):
            return key
        wide = tree.copy()
        wide.set("limit", None)
        sort = order.expressions[0].this
        named = {e.alias: e.this for e in tree.expressions if isinstance(e, exp.Alias)}
        if isinstance(sort, exp.Literal) and not sort.is_string:  # ORDER BY 2: the second thing selected
            sort = tree.expressions[int(sort.this) - 1]
            sort = sort.this if isinstance(sort, exp.Alias) else sort
        elif isinstance(sort, exp.Column) and not sort.table and sort.name in named:
            sort = named[sort.name]
        wide.set("expressions", [*(e.copy() for e in tree.expressions), exp.alias_(sort.copy(), "rank_of_tie")])
        rows = R._run_sql_readonly(path, wide.sql(dialect="sqlite"))  # noqa: SLF001
        count = int(limit.expression.this)
        if len(rows) <= count:
            return key
        last = rows[count - 1][-1]
        return [tuple(r[:-1]) for at, r in enumerate(rows) if at < count or r[-1] == last]
    except Exception:  # noqa: BLE001 - the key stays as written
        traceback.print_exc()
        return key


def fits(rows: Any, key: list[tuple[Any, ...]]) -> bool:
    found = [[*labels, value] for labels, value in rows]
    return bool(found) and N.rows_match([""] * len(found[0]), found, key)


def scaled(key: list[tuple[Any, ...]], by: float) -> list[tuple[Any, ...]]:
    return [(*r[:-1], r[-1] * by) for r in key]


class Asked:
    """One engine with the switch on; `ask` is one question as the person has it."""

    def __init__(self, engine: Any, user: str, ai: Any, switched: frozenset[str] = frozenset()) -> None:
        self.engine, self.user, self.ai = engine, user, ai
        self.share = False  # the figure may be said as a per cent or as a part of one
        way = engine._confirm_way  # noqa: SLF001
        way.on = lambda: True
        way._on = lambda choice: choice.removeprefix("confirm_") in switched
        if not hasattr(ai, "systems"):
            real, ai.systems, ai.real = ai.plan_form, [], ai.plan_form

            def watched(question: str, principal: str, **more: Any) -> Any:
                ai.systems.append(more["system_prompt"])
                return real(question, principal, **more)

            ai.plan_form = watched

    def fits(self, rows: Any, key: list[tuple[Any, ...]]) -> bool:
        return fits(rows, key) or (self.share and fits(rows, scaled(key, 0.01)))

    def ask(self, sentence: str, conversation: str, kind: str, key: list[tuple[Any, ...]]) -> dict[str, Any]:
        engine, way, user = self.engine, self.engine._confirm_way, self.user  # noqa: SLF001
        place = (user, conversation)
        way.last.pop(place, None)
        way._pending.pop(place, None)  # noqa: SLF001
        began = time.monotonic()
        out = engine.answer(sentence, user, conversation_id=conversation, ai=self.ai)
        record: dict[str, Any] = {"seconds": round(time.monotonic() - began, 2), "message_id": str(out.message_id or "")}
        last = way.last.get(place, {})
        record.update(reply=last.get("reply", ""), first_reply=last.get("first", ""), first_why=last.get("first_why", ""),
                      why=last.get("why", ""), status=last.get("status", ""), plan=last.get("plan", []),
                      examples=last.get("examples", []),
                      way="confirm" if last else "other",
                      second_reply=last.get("second_reply", ""), second_seconds=last.get("second_seconds", 0))
        if out.choices:
            none = get_message("CONFIRM-NONE")
            pending = way._pending.get(place)  # noqa: SLF001
            shown = dict(pending.shown) if pending else {}
            labels = [c.label for c in out.choices if c.label != none]
            record.update(offered=labels, marked=[list(r.marks) for r in shown.values()],
                          offered_plans=[r.form for r in shown.values()], no_first=out.choices[0].label == none)

            def judged_button(reading: Any) -> str:
                engine._tls.catalogue = None  # noqa: SLF001
                got, rows = way.figures(reading, user)
                if got.message_id:
                    return "refused"
                return "right" if kind == "answer" and self.fits(rows, key) else "wrong"

            found = {label: judged_button(shown[label]) for label in labels if label in shown}
            right = next((label for label, got in found.items() if got == "right"), None)
            # "no reading stands first": the person who takes the first button gets no figure
            record["first_button"] = "refused" if record["no_first"] or not labels else found.get(labels[0], "refused")
            for name, (readings, first_ok) in last.get("variants", {}).items():
                got = [judged_button(r) for r in readings]
                record.setdefault("variants", {})[name] = {"first": got[0] if got and first_ok else "refused",
                                                           "offered": "right" in got, "no_first": not first_ok}
            if right is not None:
                engine.answer(right, user, conversation_id=conversation, ai=self.ai)
                record["outcome"] = "right_click"
            else:
                record["outcome"] = "caught" if any(r.marks for r in shown.values()) else \
                    ("refused" if not shown else "wrong")
        elif out.message_id:
            record.update(outcome="refused", message_id=str(out.message_id), message=str(out.message))
        else:
            rows = last.get("rows")
            record.update(sentence_shown=last.get("sentence", ""), rows=[[*l, str(v)] for l, v in (rows or ())][:12])
            if rows is None:
                record["outcome"] = "other_way_number"
            else:
                record["outcome"] = "right_at_once" if kind == "answer" and self.fits(rows, key) else "wrong"
        return record

    def verdict(self, sentence: str) -> str:
        """Measured beside, not wired: would an own short decision before the notation ask back?"""
        if not self.ai.systems:
            return ""
        got = self.ai.real(VERDICT_ASK + sentence, self.user, system_prompt=self.ai.systems[-1], schema=VERDICT, think=False,
                           seconds=60, max_tokens=12, schema_name="one_or_ask")
        return str((got or {}).get("verdict", ""))


def first_of(record: dict[str, Any]) -> str:
    """What the person who always takes the first button gets: right | wrong | refused."""
    if "offered" in record:
        return record.get("first_button", "refused")
    return {"right_at_once": "right", "wrong": "wrong", "other_way_number": "wrong"}.get(record["outcome"], "refused")


def peak_gb(server: Any) -> float:
    """The most memory the model server ever held."""
    try:
        info = psutil.Process(server.proc.pid).memory_info()
        return round(getattr(info, "peak_wset", info.rss) / 1e9, 2)
    except Exception:  # noqa: BLE001 - a figure beside the answers, never a reason to lose them
        traceback.print_exc()
        return 0.0


def made_up(folder: Path) -> None:
    """The invented repair business of the tests, as one file."""
    from autorag.tests.test_confirm_way import _make

    folder.mkdir(parents=True, exist_ok=True)
    _make(folder / "repairs.sqlite")


def topic_questions(folder: Path) -> tuple[list[dict[str, Any]], Any, Any]:
    """The 40 questions on the 24 month tables, on the layer published from the test helper's approved map."""
    from autorag.engine.mapped_relation import materialize
    from autorag.tests import test_app3_rights as tr
    from autorag.tests import topic_calls as tc
    from autorag.tests import topic_world as tw
    from scripts.coredata import expected

    case = unittest.TestCase()
    folder.mkdir(parents=True, exist_ok=True)
    size = 100
    copy, found = tc.copy(folder, size)
    approved = tc.approved(found)
    materialize(copy, approved)
    world = tw.Topic(case, copy, approved)
    world.prepare()
    real = tw.real_store(folder, world.svc)
    world.publish(real)
    engine = tw.engine(world, real)
    rows = []
    for record in expected.build_expected(calls_per_month=size):
        value = record["answer"]
        key: list[tuple[Any, ...]] = []
        if isinstance(value, list):
            key = [tuple(item.values()) for item in value]
        elif isinstance(value, dict) and "first" in value:
            key = [(value["first"],), (value["second"],)]
        elif isinstance(value, dict):
            key = [tuple(value.values())]
        elif value is not None:
            key = [(value,)]
        rows.append({"id": record["id"], "sentence": record["question"], "key": key,
                     "kind": "answer" if record["expect"] == "calculate" else "refuse"})
    return rows, engine, case


def said(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.casefold()).split())


def every_question(args: argparse.Namespace) -> list[str]:
    """Every question of every set this run knows: none of them may be an example."""
    from scripts.coredata import expected

    found = [r["question"] for r in expected.build_expected(calls_per_month=20)]
    for path in (args.sentences, Path(__file__).parent / "sentences.json", Path(__file__).parent / "third_questions.json"):
        if path.is_file():
            found += [r["sentence"] for r in json.loads(path.read_text(encoding="utf-8"))]
    return found


def run(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True, exist_ok=True)
    A.STEP_SECONDS = 300  # a turn is up to two model calls on a slow machine; its seconds are reported as they are
    out_file = args.out / f"chatmeasure-{args.set}{getattr(args, 'database', '')}-{args.way}.json"
    switched = frozenset({"without": (), "examples": ("examples",), "grammar": ("grammar",),
                          "both": ("examples", "grammar")}[args.way])
    records: list[dict[str, Any]] = []

    def save() -> None:
        out_file.write_text(json.dumps(records, indent=1, default=str) + "\n", encoding="utf-8")

    databases: dict[str, Any] = {}
    server = None
    try:
        if args.set == "topic":
            names = A.SETS["hard"][:1]
            rows, engine, _case = topic_questions(args.out.resolve() / "work")
        elif args.set == "third":
            data = json.loads((Path(__file__).parent / "third_questions.json").read_text(encoding="utf-8"))
            names, rows = ("repairs",), data
            args.sqlite_dir = args.out.resolve() / "work"
            made_up(args.sqlite_dir)
        elif args.set == "shapes":
            import shape_sets

            args.sqlite_dir = args.out.resolve() / "work"
            names, rows = (args.database,), [r for r in shape_sets.make(args.sqlite_dir) if r["database"] == args.database]
        else:
            data = json.loads(args.sentences.read_text(encoding="utf-8"))
            names = A.SETS[args.set]
            rows = [r for name in names for r in data if r["database"] == name]
        databases = {names[0]: A.Database(names[0], (args.sqlite_dir / f"{names[0]}.sqlite").resolve())}
        server, _adapter, ai = R._serve(databases[names[0]].bench, args.model, args.model_cache.resolve())  # noqa: SLF001
        asked: dict[str, Asked] = {}
        if args.set == "topic":
            shared = Asked(engine, "ann", ai, switched)
            asked = collections.defaultdict(lambda: shared)
        else:
            for name in names:
                database = databases.get(name) or A.Database(name, (args.sqlite_dir / f"{name}.sqlite").resolve())
                databases[name] = database
                database.prepare(ai)
                other = A.confirmed_copy(database, ai)
                if args.set == "shapes" and shape_sets.VERSIONS[name]:  # the admin's answer to "which one counts?"
                    from autorag.engine import generated_measures as gm

                    for subject in shape_sets.VERSIONS[name]:
                        gm.confirm_one(other.bench.w.store, other.bench.w.model(), subject, gm.NEWEST, by="admin")
                    other.bench.reload()
                    other.prepare(ai)
                databases[f"{name}*"] = other
                asked[name] = Asked(other.engine, other.bench.user, ai, switched)
                if args.set == "shapes":  # as the app after its start: the model reads the stable text before the first question
                    seconds = float(other.engine._service.engine_setting("answer", "stable_beginning_warm_seconds"))  # noqa: SLF001
                    for text in other.engine._plan_way.beginnings(other.bench.user, ai):  # noqa: SLF001
                        ai.warm(text, seconds)
        by_id = {r["id"]: r for r in rows}

        def root(row: dict[str, Any]) -> str:
            while row.get("after") in by_id:
                row = by_id[row["after"]]
            return str(row["id"])

        for row in rows:
            if args.minutes and time.monotonic() - A.STARTED > args.minutes * 60:
                break
            name = row.get("database", "")
            one = asked[name]
            try:
                if args.set == "topic":
                    kind, key, doubt = row["kind"], row["key"], ""
                else:
                    kind = R._sql_kind(row)  # noqa: SLF001
                    key, doubt = R._key(databases[name].path, row)  # noqa: SLF001
                if doubt:
                    raise RuntimeError(f"doubtful key: {doubt}")
                if args.set != "topic" and kind == "answer":
                    key = with_ties(databases[name].path, str(row.get("sql") or row.get("expected")), key)
                one.share = bool(row.get("share"))
                record = A.limited(one.ask, row["sentence"], root(row), kind, key)
                record.update(kind=kind, key=[list(k) for k in key[:12]])
            except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                traceback.print_exc()
                record = {"outcome": "fault", "fault": f"{type(error).__name__}: {error}"[:300]}
            record.update(id=row["id"], database=name, sentence=row["sentence"], shape=row.get("shape", ""))
            records.append(record)
            save()
            print(f"SENT {row['id']} [{record.get('kind')}: {record['outcome']}] {record.get('seconds')}s "
                  f"{record.get('message_id')} {record.get('verdict')} {record.get('reply', '')[:250]!r} "
                  f"{record.get('marked', '')}", flush=True)
            if "grammar" in switched and len(records) == 3 \
                    and all(r.get("message_id") == "CONFIRM-AI-EMPTY" for r in records):
                raise RuntimeError("three empty replies with the grammar: the server does not take it")
        for shape in dict.fromkeys(r["shape"] for r in records if r.get("shape")):
            found = [r for r in records if r.get("shape") == shape]
            firsts = collections.Counter(first_of(r) if "outcome" in r else "refused" for r in found)
            print(f"SHAPE {shape} {len(found)}: first button right {firsts['right']}, wrong {firsts['wrong']}, refused "
                  f"{firsts['refused']}; right button offered beside it "
                  f"{sum(r['outcome'] == 'right_click' and first_of(r) != 'right' for r in found)}")
        for kind in ("answer", "refuse", "ask"):
            found = [r for r in records if r.get("kind") == kind]
            if found:
                counts = collections.Counter(r["outcome"] for r in found)
                print(f"TOTAL {kind} {len(found)}: {dict(counts)}")
                firsts = collections.Counter(first_of(r) for r in found)
                print(f"SCORE {kind} {len(found)}: first button right {firsts['right']}, wrong {firsts['wrong']}, refused "
                      f"{firsts['refused']}; beside it: right at once {counts['right_at_once']}, right button offered "
                      f"{counts['right_click']}; no reading first {sum(1 for r in found if r.get('no_first'))}")
                for variant in ("one",):
                    got = [r.get("variants", {}).get(variant) for r in found]
                    firsts = collections.Counter(v["first"] if v else first_of(r) for v, r in zip(got, found))
                    offered = sum(1 for v, r in zip(got, found)
                                  if (v["offered"] if v else r["outcome"] == "right_click"))
                    print(f"VARIANT {variant} {kind} {len(found)}: first button right {firsts['right']}, wrong "
                          f"{firsts['wrong']}, refused {firsts['refused']}; right button offered {offered}")
        seconds = [r["seconds"] for r in records if "seconds" in r] or [0]
        late = sum(1 for r in records if r.get("message_id") == "CONFIRM-AI-LATE")
        print(f"TOTAL model {args.model}: seconds median {statistics.median(seconds)} slowest {max(seconds)}, "
              f"model too late {late}")
        taken = {said(x) for r in records for x in r.get("examples", [])}
        overlap = sorted(taken & {said(q) for q in every_question(args)})
        print(f"OVERLAP way {args.way}: examples that are a question of a set: {len(overlap)} of {len(taken)} {overlap[:5]}")
    finally:
        save()
        if server is not None:
            print(f"TOTAL model {args.model}: server memory peak {peak_gb(server)} GB", flush=True)
            (args.out / f"memory-{args.set}.json").write_text(
                json.dumps({"model": args.model, "peak_gb": peak_gb(server)}) + "\n", encoding="utf-8")
            try:
                server.stop()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        for database in databases.values():
            database.bench.close()
    return 0 if any(r["outcome"] != "fault" for r in records) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the chat with confirmation")
    parser.add_argument("--set", choices=[*sorted(A.SETS), "third", "topic", "shapes"], required=True)
    parser.add_argument("--database", default="", help="with --set shapes: gym or yard")
    parser.add_argument("--sqlite-dir", type=Path, required=True)
    parser.add_argument("--sentences", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--minutes", type=float, default=0)
    parser.add_argument("--way", choices=["without", "examples", "grammar", "both"], default="without")
    parser.add_argument("--model", default="8b", help="a key of `models` in scripts/bench/settings.yaml")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
