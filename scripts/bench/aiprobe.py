"""EXPERIMENT, no product change: in which answer format does the same local model understand the questions best?

  ask --format A|B|C|D|E --set hard|new --sqlite-dir d --sentences f --out d [--limit n] [--minutes m]

  A  today's form (dialog way), ids written table.column, no "read" list; calculated by the engine's `calculate`.
  B  one SQLite SELECT from a compact schema text.   C  B + stored values found in the question + date columns.
  D  C with short thinking (cut at 200 tokens).       E  C with the 8B model.
Databases, keys and number matching: runner.py of this folder. Same visible entries for every format.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import faulthandler
import json
import math
import re
import sqlite3
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import runner as R

STARTED = time.monotonic()
SETS = {"hard": ("car_retails", "beer_factory"), "new": ("books", "superstore")}
MODEL_OF = {"A": "4b", "B": "4b", "C": "4b", "D": "4b", "E": "8b"}
SQL_TOKENS, THINK_TOKENS = 160, 200
STEP_SECONDS = 90  # an engine step that does not end is named (stack in the log) and the next question goes on

# The same text for every database. The worked examples are on an INVENTED schema.
SQL_RULES = """You turn a person's question about a company's data into one SQLite SELECT statement.
Reply with the statement only: no explanation, no code fence.
Use only the tables and columns of the SCHEMA. Write a name in double quotes when the SCHEMA does.
Join tables only along the LINKS. Do not count a row twice after a join (use COUNT(DISTINCT ...) for things that repeat).
Dates are text beginning 'YYYY-MM-DD'; use strftime for a year or a month.
Compare a text column with a stored value written exactly as stored.
Put every condition of the question into the statement.
If the question cannot be answered from these tables, or it is not clear what is meant, reply exactly
SELECT 'CANNOT: <word>'
where <word> is the word that cannot be answered.

EXAMPLES on another database, with the tables clubs(club_id, district), members(member_id, club_id, tier),
visits(visit_id, member_id, visit_date, minutes):
QUESTION: How many visits were made in 2019 at clubs in Northside?
SELECT COUNT(*) FROM visits v JOIN members m ON m.member_id = v.member_id JOIN clubs c ON c.club_id = m.club_id WHERE c.district = 'Northside' AND strftime('%Y', v.visit_date) = '2019'
QUESTION: Which two tiers have the highest average minutes per visit?
SELECT m.tier, AVG(v.minutes) FROM visits v JOIN members m ON m.member_id = v.member_id GROUP BY m.tier ORDER BY AVG(v.minutes) DESC LIMIT 2
QUESTION: How warm is the sauna?
SELECT 'CANNOT: warm'"""

KEYWORDS = {"transaction", "order", "group", "select", "from", "where", "table", "index", "key", "values", "check", "default",
            "references", "to", "set", "case", "when", "end", "limit", "join", "on", "by", "all", "as", "in", "is"}


def quoted(name: str) -> str:
    plain = re.fullmatch(r"[A-Za-z_]\w*", name) and name.casefold() not in KEYWORDS
    return name if plain else '"' + name.replace('"', '""') + '"'


class Server:
    """The pinned llama-server the bench started, asked directly (no grammar for SQL)."""

    def __init__(self, adapter: Any) -> None:
        slot = adapter._slot  # noqa: SLF001
        url = urlparse(slot.endpoint_url)
        self.base = f"{url.scheme}://{url.hostname}:{url.port}"
        self.model, self.key = slot.model_id, slot.api_key
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + self.key} if self.key else {})}
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"), headers=headers)
        with self.opener.open(request, timeout=600) as response:
            return json.load(response)

    def messages(self, system: str, user: str) -> list[dict[str, str]]:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def chat(self, system: str, user: str, max_tokens: int, schema: Any = None) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.model, "messages": self.messages(system, user), "temperature": 0,
                                "max_tokens": max_tokens, "cache_prompt": True,
                                "chat_template_kwargs": {"enable_thinking": False}}
        if schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "dialog", "strict": True, "schema": schema}}
        got = self.post("/v1/chat/completions", body)
        choice, timings = got["choices"][0], got.get("timings") or {}
        return {"raw": choice["message"].get("content") or "", "finish": choice.get("finish_reason"),
                "prompt_tokens": (got.get("usage") or {}).get("prompt_tokens"), "new_prompt_tokens": timings.get("prompt_n"),
                "output_tokens": (got.get("usage") or {}).get("completion_tokens")}

    def thinking(self, system: str, user: str) -> dict[str, Any]:
        """Thinking open, cut at THINK_TOKENS, closed by us, then the reply."""
        prompt = self.post("/apply-template", {"messages": self.messages(system, user),
                                               "chat_template_kwargs": {"enable_thinking": True}})["prompt"]
        if not prompt.rstrip().endswith("<think>"):
            prompt += "<think>\n"
        common = {"temperature": 0, "cache_prompt": True}
        first = self.post("/completion", {**common, "prompt": prompt, "n_predict": THINK_TOKENS,
                                          "stop": ["</think>", "<|im_end|>"]})
        thought = first.get("content") or ""
        second = self.post("/completion", {**common, "prompt": prompt + thought.rstrip() + "\n</think>\n\n",
                                           "n_predict": SQL_TOKENS, "stop": ["<|im_end|>"]})
        one, two = first.get("timings") or {}, second.get("timings") or {}
        cut = first.get("stop_type") == "limit" or bool(first.get("stopped_limit"))
        return {"raw": second.get("content") or "", "thought": thought, "thought_cut": cut,
                "finish": "length" if second.get("stop_type") == "limit" else "stop",
                "prompt_tokens": first.get("tokens_evaluated"), "new_prompt_tokens": one.get("prompt_n"),
                "output_tokens": (one.get("predicted_n") or 0) + (two.get("predicted_n") or 0)}


def sql_of(raw: str) -> str:
    """The first statement of the reply; "" when there is none."""
    text = re.sub(r"<think>.*?</think>", " ", raw, flags=re.DOTALL)
    text = re.sub(r"```(?:sql|sqlite)?", " ", text, flags=re.IGNORECASE)
    start = re.search(r"\b(SELECT|WITH)\b", text, re.IGNORECASE)
    if not start:
        return ""
    text = text[start.start():]
    quote = ""
    for at, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"`":
            quote = char
        elif char == ";" or text.startswith("\n\n", at):
            return text[:at].strip()
    return text.strip()


def run_sql(db_path: Path, sql: str) -> tuple[list[str], list[tuple[Any, ...]], str]:
    """(column names, rows, why not runnable or "")."""
    import sqlglot
    from sqlglot import expressions as exp

    try:
        found = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except Exception as error:  # noqa: BLE001
        return [], [], f"parse: {type(error).__name__}"
    if len(found) != 1 or not isinstance(found[0], (exp.Select, exp.Union, exp.Except, exp.Intersect)):
        return [], [], "not one select"
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA query_only = ON")
            until = time.monotonic() + 30
            conn.set_progress_handler(lambda: time.monotonic() > until, 100000)
            cursor = conn.execute(sql)
            return [d[0] for d in cursor.description or ()], cursor.fetchmany(1001), ""
    except Exception as error:  # noqa: BLE001
        return [], [], f"run: {error}"[:200]


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) or type(value).__name__ == "Decimal"


def _same(got: Any, want: Any) -> bool:
    return math.isclose(float(got), float(want), rel_tol=1e-6, abs_tol=0.0051)


def rows_match(columns: list[str], rows: list[tuple[Any, ...]], key: list[tuple[Any, ...]]) -> bool:
    """Every key row has its own result row with its figures and its names; row order and extra NAME columns do not matter.
    An extra number that is not an id, code, year or month makes it wrong."""
    if len(rows) != len(key):
        return False
    many = len(key) > 1
    wanted = []
    for row in key:
        first_is_label = many and len(row) > 1 and _number(row[0])
        figures = [c for i, c in enumerate(row) if _number(c) and not (first_is_label and i == 0)]
        optional = [row[0]] if first_is_label else []
        labels = [str(c).strip().casefold() for c in row if isinstance(c, str) and c.strip()]
        wanted.append((figures, optional, labels))

    def fits(result: tuple[Any, ...], want: tuple[list, list, list]) -> bool:
        figures, optional, labels = want
        text = " ".join(str(c).casefold() for c in result if c is not None)
        if any(label not in text for label in labels):
            return False
        free = [(i, c) for i, c in enumerate(result) if _number(c)]
        for figure in figures:
            hit = next((item for item in free if _same(item[1], figure)), None)
            if hit is None:
                return False
            free.remove(hit)
        if not figures:
            return True
        return all(any(_same(c, o) for o in optional)
                   or (i < len(columns) and re.search(r"(id|number|code|year|month)\W*$", str(columns[i]), re.IGNORECASE))
                   for i, c in free)

    taken: dict[int, int] = {}  # result row -> key row

    def place(k: int, seen: set[int]) -> bool:
        for r, result in enumerate(rows):
            if r not in seen and fits(result, wanted[k]):
                seen.add(r)
                if r not in taken or place(taken[r], seen):
                    taken[r] = k
                    return True
        return False

    return all(place(k, set()) for k in range(len(wanted)))


def verdict_of(kind: str, columns: list[str], rows: list[tuple[Any, ...]], why: str, key: list[tuple[Any, ...]]) -> str:
    if any(isinstance(c, str) and c.strip().upper().startswith("CANNOT") for r in rows[:1] for c in r):
        return "refused"
    if why:
        return "not_runnable"
    empty = not rows or all(c is None for r in rows for c in r)
    if kind != "answer":
        return "number" if any(_number(c) for r in rows for c in r) else "no_number"
    if empty:
        return "empty"
    return "right" if rows_match(columns, rows, key) else "wrong"


def limited(function: Any, *args: Any) -> Any:
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = function(*args)
        except BaseException as error:  # noqa: BLE001
            box["error"] = error

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(STEP_SECONDS)
    if thread.is_alive():
        faulthandler.dump_traceback(file=sys.stdout, all_threads=True)
        raise TimeoutError(f"{function.__name__} did not end in {STEP_SECONDS}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


class Database:
    def __init__(self, name: str, db_path: Path) -> None:
        self.name, self.path = name, db_path
        self.bench = R.Bench(db_path, {})

    def prepare(self, ai: Any) -> None:
        from autorag.engine import dialog_way, question_plan as qp
        from autorag.engine import generated_measures as gm

        engine = self.bench.engine
        self.engine, self.way, self.ai = engine, engine._plan_way, ai  # noqa: SLF001
        engine._tls.catalogue = None  # noqa: SLF001
        self.catalogue = engine.catalogue_now()
        engine._tls.catalogue, engine._tls.ask_members = self.catalogue, None  # noqa: SLF001
        self.entries = self.way._listing(self.catalogue, self.bench.user)  # noqa: SLF001
        self.seen = self.way._for_model(self.entries)  # noqa: SLF001
        self.dialog = dialog_way.DialogWay(engine, self.way)
        self.words = qp.words_of_the_app(engine._service)  # noqa: SLF001
        self.listed = qp.listed(self.seen)
        self.sql_system = SQL_RULES + "\n\nSCHEMA\n" + self.schema_text(gm)
        self.date_line = "DATE COLUMNS: " + "; ".join(self.date_columns(gm))

    def _table(self, name: str) -> str:
        return str(name).split(".")[-1]

    def schema_text(self, gm: Any) -> str:
        with contextlib.closing(sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)) as conn:
            real = {t.casefold(): t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            info = {t: conn.execute(f'PRAGMA table_info("{t}")').fetchall() for t in real.values()}
        shown = list(dict.fromkeys(real[self._table(e["table"]).casefold()] for e in self.listed
                                   if self._table(e["table"]).casefold() in real))
        by_id = {e.id: e for e in self.catalogue.entries}
        columns: dict[str, set[str]] = {t: {r[1].casefold() for r in info[t] if r[5]} for t in shown}  # primary keys
        for item in self.listed:
            entry = by_id.get(item["id"])
            table = real.get(self._table(item["table"]).casefold())
            if entry is not None and entry.kind == gm.COLUMN and table in columns:
                columns[table].add(entry.column.casefold())
        used = {(self._table(k.child_table).casefold(), self._table(k.parent_table).casefold())
                for k in getattr(self.catalogue.model, "links", ()) if k.accepted and not k.private}
        links = []
        for link in getattr(self.catalogue, "layer", ()):
            if link.kind != gm.LINK or link.state == "rejected":
                continue
            child = real.get(self._table(link.table).casefold())
            parent, _, parent_column = str(link.to).rpartition(".")
            parent = real.get(self._table(parent).casefold())
            if child in columns and parent in columns and (child.casefold(), parent.casefold()) in used:
                columns[child].add(link.column.casefold())
                columns[parent].add(parent_column.casefold())
                links.append(f"{quoted(child)}.{quoted(link.column)} = {quoted(parent)}.{quoted(parent_column)}")
        layer = {d.id: f"{d.table}.{d.column}" for d in self.catalogue.model.dimensions}
        stored: dict[str, list[str]] = {}
        for dimension, value in self.engine._ask_back._members(self.bench.user):  # noqa: SLF001
            name = layer.get(dimension, dimension)
            table, _, column = str(name).rpartition(".")
            key = f"{self._table(table)}.{column}".casefold()
            if len(value) <= 30 and len(stored.setdefault(key, [])) < 3:
                stored[key].append(value)
        lines = []
        for table in shown:
            parts = []
            for row in info[table]:
                column, kind = row[1], (row[2] or "TEXT").upper()
                if column.casefold() not in columns[table]:
                    continue
                part = f"{quoted(column)} {kind}"
                values = stored.get(f"{table}.{column}".casefold())
                if values and re.search("CHAR|TEXT|CLOB", kind):
                    part += " (e.g. " + ", ".join("'" + v.replace("'", "''") + "'" for v in values) + ")"
                parts.append(part)
            lines.append(f"TABLE {quoted(table)}: " + ", ".join(parts))
        return "\n".join(lines) + "\nLINKS:\n" + "\n".join(dict.fromkeys(links))

    def date_columns(self, gm: Any) -> list[str]:
        found: dict[str, str] = {}
        for item in self.listed:
            table = self._table(item["table"])
            date = str(item.get("date") or item.get("usual_date") or "")
            if date and table not in found:
                found[table] = date if "." in date else f"{table}.{date}"
        return [f"{t}: {d}" for t, d in found.items()]

    def said(self, row: dict[str, Any], earlier: dict[str, Any] | None) -> tuple[str, str, list[tuple[str, str]]]:
        """(dated question, dated earlier question, stored values the app's code finds in them)."""
        from autorag.engine import plan_way

        engine = self.engine
        engine._tls.catalogue, engine._tls.ask_members = self.catalogue, None  # noqa: SLF001
        today = engine._wall().date()  # noqa: SLF001
        first = plan_way.dated(row["sentence"], today, first=True)
        before = plan_way.dated(earlier["sentence"], today, first=True) if earlier else ""
        values: list[tuple[str, str]] = []
        for part in filter(None, (before, first)):
            values += [v for v in self.way._values(self.catalogue, self.entries, part, self.bench.user)  # noqa: SLF001
                       if v not in values]
        for entry in self.entries:
            entry["said_values"] = tuple(v for c, v in values if c == entry["id"])
        return first, before, values

    def form_call(self, first: str, before: str, values: list[tuple[str, str]]) -> tuple[str, str, dict[str, Any]]:
        """Today's prompt and strict form, ids as table.column, without the "read" list."""
        from autorag.engine import plan_list

        dialog = self.dialog
        prompt = self.engine._service.load_prompt("dialog_way_prompt")  # noqa: SLF001
        prompt = re.sub(r"For every word in the required read list.*?when none are mapped that way\.",
                        "unresolved lists the words of the question you could not use; write [] when there are none.",
                        prompt, flags=re.DOTALL)
        limit = int(dialog._set("dialog_list_tokens"))  # noqa: SLF001
        count = self.ai.count_tokens
        fitted = plan_list.fit("", self.seen, count, limit, prompt=prompt) \
            or plan_list.fit(first, self.seen, count, limit, prompt=prompt)
        if fitted is None:
            raise RuntimeError("list too long")
        listed, shown = fitted
        text = " . ".join(filter(None, (first, before)))
        schema = copy.deepcopy(dialog._schema(self.seen, shown, values, first, text, True))  # noqa: SLF001
        for branch in schema["anyOf"]:
            branch["properties"].pop("read", None)
            branch["required"] = [f for f in branch["required"] if f != "read"]
        said = [f"EARLIER QUESTION: {before}"] if before else []
        said.append(f"QUESTION: {first}")
        if values:
            said.append("STORED VALUES IN THE WORDS: " + "; ".join(f"{c} = '{v}'" for c, v in values))
        return dialog._system(prompt, listed), "\n".join(said), schema  # noqa: SLF001

    def calculate(self, raw: str, first: str, before: str) -> dict[str, Any]:
        """The model's form through the engine: once as the app completes it (year, date column ...), once as written."""
        from autorag.engine import dialog_way, plan_list, plan_rules

        try:
            reply = json.loads(raw)
        except ValueError:
            return {"why": "broken form", "columns": [], "rows": []}
        if reply.get("action") != dialog_way.QUERY:
            return {"asked": True, "columns": [], "rows": []}
        for name in ("action", "read", "unresolved"):
            reply.pop(name, None)
        reply.setdefault("filters", [])
        try:
            written = self.dialog._per(plan_list.filled(reply), self.seen)  # noqa: SLF001
            done = plan_rules.completed(" . ".join(filter(None, (first, before))), written, self.seen, self.words)
        except Exception as error:  # noqa: BLE001
            return {"why": f"form: {type(error).__name__}", "columns": [], "rows": []}
        out = self._rows(done)
        out["form"] = done
        out["as_written"] = self._rows(written)
        return out

    def _rows(self, form: dict[str, Any]) -> dict[str, Any]:
        engine = self.engine
        try:
            engine._tls.catalogue = None  # noqa: SLF001
            got = engine.calculate(form, self.bench.user)
            if got.answer.message_id is not None:
                return {"why": str(got.answer.message_id), "columns": [], "rows": []}
            rows = [(*labels, value) for labels, value in got.rows]
            return {"why": "", "columns": [""] * len(rows[0]) if rows else [], "rows": rows}
        except Exception as error:  # noqa: BLE001
            traceback.print_exc()
            return {"why": f"calculate: {type(error).__name__}", "columns": [], "rows": []}
        finally:
            engine._tls.catalogue = None  # noqa: SLF001


def ask(args: argparse.Namespace) -> int:
    fmt, model = args.format, MODEL_OF[args.format]
    data = json.loads(args.sentences.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in data}
    names = SETS[args.set]
    rows = [r for name in names for r in data if r["database"] == name]
    if args.limit:
        rows = rows[: args.limit]
        names = tuple(dict.fromkeys(r["database"] for r in rows))
    if fmt == "E":  # three spread thirds: a run that is cut short is still a fair sample
        passes = [(name, [r for r in rows[start::3] if r["database"] == name]) for start in range(3) for name in names]
    else:
        passes = [(name, [r for r in rows if r["database"] == name]) for name in names]
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / f"aiprobe-{fmt}-{args.set}.json"
    payload: dict[str, Any] = {"format": fmt, "set": args.set, "model": model, "asked": [r["id"] for r in rows],
                               "prompts": {}, "records": []}

    def save() -> None:
        out_file.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")

    databases = {name: Database(name, (args.sqlite_dir / f"{name}.sqlite").resolve()) for name in names}
    server = None
    try:
        server, adapter, ai = R._serve(databases[names[0]].bench, model, args.model_cache.resolve())  # noqa: SLF001
        llm = Server(adapter)
        profile_tokens = int(databases[names[0]].bench.engine._dialog_way.profile()["out_tokens"])  # noqa: SLF001
        for name, database in databases.items():
            database.prepare(ai)
            if fmt != "A":
                system = database.sql_system + ("" if fmt == "B" else "\n" + database.date_line)
                payload["prompts"][name] = system
                print(f"SYSTEM {name} {fmt}\n{system}", flush=True)
        warmed: set[str] = set()
        for name, group in passes:
            database = databases[name]
            for row in group:
                if args.minutes and time.monotonic() - STARTED > args.minutes * 60:
                    break
                record: dict[str, Any] = {"id": row["id"], "database": name, "sentence": row["sentence"],
                                          "kind": R._sql_kind(row)}  # noqa: SLF001
                key, doubt = R._key(database.path, row)  # noqa: SLF001
                record["key"] = [list(k) for k in key[:20]]
                try:
                    if doubt:
                        raise RuntimeError(f"doubtful key: {doubt}")
                    first, before, values = limited(database.said, row, by_id.get(row.get("after")))
                    schema = None
                    if fmt == "A":
                        system, user, schema = limited(database.form_call, first, before, values)
                        payload["prompts"].setdefault(name, system)
                    else:
                        system = payload["prompts"][name]
                        said = [f"EARLIER QUESTION: {before}"] if before else []
                        said.append(f"QUESTION: {first}")
                        if fmt != "B" and values:
                            said.append("STORED VALUES IN THE QUESTION: "
                                        + "; ".join(f"'{v}' = {c}" for c, v in values))
                        user = "\n".join(said)
                    record["user"] = user
                    if name not in warmed:  # the fixed beginning is read before the first question is timed
                        began = time.monotonic()
                        llm.chat(system, ".", 1)
                        print(f"WARM {name} {time.monotonic() - began:.1f}s", flush=True)
                        warmed.add(name)
                    began = time.monotonic()
                    if fmt == "D":
                        got = llm.thinking(system, user)
                    else:
                        got = llm.chat(system, user, profile_tokens if fmt == "A" else SQL_TOKENS, schema)
                    record["seconds"] = round(time.monotonic() - began, 2)
                    record.update(got)
                    if fmt == "A":
                        done = limited(database.calculate, got["raw"], first, before)
                        record.update(form=done.get("form"), why=done.get("why", ""), result=done["rows"][:20])
                        if done.get("asked"):
                            record["verdict"] = "refused"
                        else:
                            record["verdict"] = verdict_of(record["kind"], done["columns"], done["rows"], done["why"], key)
                        written = done.get("as_written")
                        record["verdict_as_written"] = record["verdict"] if written is None else verdict_of(
                            record["kind"], written["columns"], written["rows"], written["why"], key)
                    else:
                        sql = sql_of(got["raw"])
                        columns, result, why = run_sql(database.path, sql) if sql else ([], [], "no select")
                        record.update(sql=sql, why=why, columns=columns, result=[list(r) for r in result[:20]])
                        record["verdict"] = verdict_of(record["kind"], columns, result, why, key)
                except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                    traceback.print_exc()
                    record.update(verdict="fault", why=f"{type(error).__name__}: {error}"[:300])
                payload["records"].append(record)
                save()
                print(f"SENT {fmt} {row['id']} [{record['verdict']}] {record.get('seconds')}s "
                      f"in={record.get('prompt_tokens')} new={record.get('new_prompt_tokens')} out={record.get('output_tokens')} "
                      f"{(record.get('raw') or '')[:300]!r} {record.get('why', '')}", flush=True)
    finally:
        save()
        if server is not None:
            with contextlib.suppress(Exception):
                server.stop()
        for database in databases.values():
            database.bench.close()
    return 0 if any(r["verdict"] != "fault" for r in payload["records"]) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI answer format experiment")
    parser.add_argument("--format", choices=sorted(MODEL_OF), required=True)
    parser.add_argument("--set", choices=sorted(SETS), required=True)
    parser.add_argument("--sqlite-dir", type=Path, required=True)
    parser.add_argument("--sentences", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--minutes", type=float, default=0)
    return ask(parser.parse_args(argv))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
