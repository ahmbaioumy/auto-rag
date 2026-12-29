"""EXPERIMENT, no product change: in which answer format does the same local model understand the questions best?

  ask --format A|B|C|D|E --set hard|new --sqlite-dir d --sentences f --out d [--limit n] [--minutes m]

  A  today's form (dialog way), ids written table.column, no "read" list; calculated by the engine's `calculate`.
  B  one SQLite SELECT from a compact schema text.   C  B + stored values found in the question + date columns.
  D  C with short thinking (cut at 200 tokens).       E  C with the 8B model.
Databases, keys and number matching: runner.py of this folder. Same visible entries for every format.
"""
from __future__ import annotations

import argparse
import collections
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
MODEL_OF = {"A": "4b", "B": "4b", "C": "4b", "D": "4b", "E": "8b", "H": "8b", "G": "8b", "G4": "4b"}
FORMS = ("G", "G4")  # the named form with exactly the context of E
# H: the one repair, the error as the database gave it, no other help
REPAIR = "That statement cannot be run: {error}\nReply with the corrected statement only."
SQL_TOKENS, THINK_TOKENS = 160, 200
FORM_TOKENS = 320  # a form says the same in more characters than a SELECT; never cut for that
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

# The same rules and the same three examples as SQL_RULES, written as the named form.
FORM_RULES = """You turn a person's question about a company's data into one JSON form; the program calculates from it.
Reply with the form only.
Use only the tables and columns of the SCHEMA, written as table.column without quotes (a table alone stands for its records).
operation: rows counts records (column = the table); different counts different values; sum, average, smallest, largest and
last are taken from column; share is the part of the whole. filters are the conditions, each column, op and value, all of
them must hold. split is what the figure is given for each of (columns, "year" or "month"); top is how many of the largest.
year and month are the period and date is the date column they are read by. per is a table: add up for each of its records
first, then take the average, smallest or largest of those totals.
Compare a text column with a stored value written exactly as stored.
Put every condition of the question into the form.
If the question cannot be answered from these tables, or it is not clear what is meant, reply exactly
{"cannot": "<word>"}
where <word> is the word that cannot be answered.

EXAMPLES on another database, with the tables clubs(club_id, district), members(member_id, club_id, tier),
visits(visit_id, member_id, visit_date, minutes):
QUESTION: How many visits were made in 2019 at clubs in Northside?
{"operation": "rows", "column": "visits", "filters": [{"column": "clubs.district", "op": "=", "value": "Northside"}], "date": "visits.visit_date", "year": 2019}
QUESTION: Which two tiers have the highest average minutes per visit?
{"operation": "average", "column": "visits.minutes", "split": ["members.tier"], "top": 2}
QUESTION: How warm is the sauna?
{"cannot": "warm"}"""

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

    def chat(self, system: str, user: str, max_tokens: int, schema: Any = None,
             more: tuple[dict[str, str], ...] = ()) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.model, "messages": [*self.messages(system, user), *more], "temperature": 0,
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


def database_error(db_path: Path, sql: str, why: str) -> str:
    """What is said back for the one repair: the database's own message (also where only sqlglot failed to read it)."""
    if why.startswith("parse: "):
        try:
            with contextlib.closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
                conn.execute("EXPLAIN " + sql)
        except Exception as error:  # noqa: BLE001
            return str(error)[:200]
    return why.split(": ", 1)[-1]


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


def confirmed_copy(database: Database, ai: Any) -> Database:
    """The same database after the admin said Yes to every column and link, so that calculate is stopped by nothing that is
    only a setting. The schema text the model reads stays the one of `database`."""
    import world as cat_world

    other = Database(database.name, database.path)
    cat_world.confirm(other.bench.w, everything=True)
    other.bench.reload()
    other.prepare(ai)
    return other


def form_schema(database: Database) -> dict[str, Any]:
    """Everything `calculate` takes, over the listed names."""
    from autorag.engine import catalogue as cg
    from autorag.engine import generated_measures as gm

    listed = database.listed
    every = [e["id"] for e in listed]
    columns = [e["id"] for e in listed if e["kind"] == gm.COLUMN]
    tables = [e["id"] for e in listed if e["kind"] == gm.TABLE]
    dates = [e["id"] for e in listed if e["kind"] == gm.COLUMN and e["role"] == gm.R_DATE]

    def one(values: list[str]) -> dict[str, Any]:
        return {"type": "string", "enum": values or [cg.NONE]}

    condition = {"type": "object", "additionalProperties": False, "required": ["column", "op", "value"],
                 "properties": {"column": one(columns), "op": one(list(cg.COMPARISONS)),
                                "value": {"type": "string", "maxLength": 60}}}
    form = {"type": "object", "additionalProperties": False, "required": ["operation", "column"], "properties": {
        "operation": one(list(gm.OPERATIONS)), "column": one(every),
        "filters": {"type": "array", "maxItems": 4, "items": condition},
        "split": {"type": "array", "maxItems": 2, "items": one([*columns, *tables, cg.YEAR, cg.MONTH])},
        "top": {"type": "integer"}, "date": one(dates), "year": {"type": "integer"},
        "month": {"type": "integer"}, "per": one(tables)}}
    cannot = {"type": "object", "additionalProperties": False, "required": ["cannot"],
              "properties": {"cannot": {"type": "string", "maxLength": 40}}}
    return {"anyOf": [form, cannot]}


def form_system(database: Database) -> str:
    from autorag.engine import generated_measures as gm

    computed = [e["id"] for e in database.listed if e["kind"] == gm.PRODUCT]
    schema = database.sql_system.split("\n\nSCHEMA\n", 1)[1]
    return (FORM_RULES + "\n\nSCHEMA\n" + schema + "\n" + database.date_line
            + ("\nCOMPUTED COLUMNS: " + "; ".join(computed) if computed else ""))


def form_answer(database: Database, form: dict[str, Any], kind: str, key: list[tuple[Any, ...]]) \
        -> tuple[str, str, list[tuple[Any, ...]]]:
    done = limited(database._rows, dict(form))  # noqa: SLF001
    return verdict_of(kind, done["columns"], done["rows"], done["why"], key), done["why"], done["rows"]


class Names:
    """The listed ids and the links of one database, for the translation of a SELECT."""

    def __init__(self, database: Database) -> None:
        from autorag.engine import generated_measures as gm

        by_id = {e.id: e for e in database.catalogue.entries}
        short = database._table  # noqa: SLF001
        self.tables: dict[str, str] = {}
        self.columns: dict[tuple[str, str], str] = {}
        self.products: dict[tuple[str, frozenset], str] = {}
        self.ids: set[str] = set()
        for item in database.listed:
            entry, table = by_id[item["id"]], short(item["table"]).casefold()
            if entry.kind == gm.TABLE:
                self.tables[table] = entry.id
            elif entry.kind == gm.COLUMN:
                self.columns[table, entry.column.casefold()] = entry.id
                if entry.role == gm.R_ID:
                    self.ids.add(entry.id)
            elif len(entry.parts) == 2:
                self.products[table, frozenset(c.casefold() for c, _ in entry.parts)] = entry.id
        self.links: dict[frozenset, tuple[str, str]] = {}  # the two ends -> (child table, parent table)
        for link in getattr(database.catalogue, "layer", ()):
            if link.kind == gm.LINK and link.state != "rejected":
                parent, _, column = str(link.to).rpartition(".")
                child, parent = short(link.table).casefold(), short(parent).casefold()
                self.links[frozenset({(child, link.column.casefold()), (parent, column.casefold())})] = (child, parent)
        # primary keys and link columns: a SELECT joins and groups by them though the list may not show them
        self.keys: dict[tuple[str, str], str] = {}  # (table, column) -> the table whose record it names
        with contextlib.closing(sqlite3.connect(f"file:{database.path.as_posix()}?mode=ro", uri=True)) as conn:
            for table in self.tables:
                primary = [r[1].casefold() for r in conn.execute(f'PRAGMA table_info("{table}")') if r[5]]
                if len(primary) == 1:
                    self.keys[table, primary[0]] = table
        for ends, (child, parent) in self.links.items():
            for table, column in ends:
                if table == child:
                    self.keys[table, column] = parent
                else:
                    self.keys.setdefault((table, column), table)


class Cannot(Exception):
    pass


def _render(node: Any) -> str:
    return node.sql(dialect="sqlite")


def constructs(tree: Any) -> list[str]:
    """What a SELECT holds that the form has no place for, all of them."""
    from sqlglot import expressions as exp

    found: set[str] = set()
    if not isinstance(tree, exp.Select):
        found.add("UNION / compound select")
    compound = (exp.Union, exp.Except, exp.Intersect)
    if tree.find(exp.Subquery) or any(x is not tree and not isinstance(x.parent, compound) for x in tree.find_all(exp.Select)):
        found.add("subquery")
    for node_type, name in ((exp.Union, "UNION / compound select"), (exp.With, "WITH"), (exp.Case, "CASE"),
                            (exp.Having, "HAVING"), (exp.Window, "window"), (exp.Or, "OR"), (exp.In, "IN"),
                            (exp.Like, "LIKE"), (exp.Between, "BETWEEN"), (exp.Is, "IS NULL"), (exp.Exists, "EXISTS")):
        if tree.find(node_type):
            found.add(name)
    if any(s.args.get("distinct") for s in tree.find_all(exp.Select)):
        found.add("SELECT DISTINCT")
    if any(tree.find(t) for t in (exp.Add, exp.Sub, exp.Div, exp.Mod)):
        found.add("arithmetic")
    for node in tree.find_all(exp.Func):
        if isinstance(node, (exp.Connector, exp.Case, exp.Exists)):
            continue
        text = _render(node)
        name = text.split("(")[0].strip().upper()
        if "(" in text and re.fullmatch(r"[A-Z_0-9]+", name) and name not in ("COUNT", "SUM", "AVG", "MIN", "MAX", "ROUND", "CAST",
                                                               "STRFTIME"):
            found.add(f"function {name}")
    return sorted(found)


def translate(sql: str, names: Names) -> tuple[dict[str, Any] | None, list[str]]:
    """(the form that says the whole SELECT, []) or (None, what stands in the way). Nothing is dropped or guessed."""
    import sqlglot

    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
        steps = _two_steps(tree)
        blocked = constructs(steps[1] if steps else tree)
        if blocked:
            return None, blocked
        return (_per_form(*steps, names) if steps else _form_of(tree, names)), []
    except Cannot as why:
        return None, [str(why)]
    except Exception as error:  # noqa: BLE001
        traceback.print_exc()
        return None, [f"translator error: {type(error).__name__}"]


def _two_steps(tree: Any) -> tuple[str, Any] | None:
    """(operation, inner SELECT) of "SELECT AVG|MIN|MAX(x) FROM (SELECT SUM(..) AS x .. GROUP BY one key)", else None."""
    from sqlglot import expressions as exp

    if not isinstance(tree, exp.Select) or any(tree.args.get(k) for k in ("joins", "where", "group", "order", "limit")) \
            or len(tree.expressions) != 1:
        return None
    source, figure = tree.find(exp.From), tree.expressions[0]
    while isinstance(figure, (exp.Alias, exp.Round)):
        figure = figure.this
    operation = {exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}.get(type(figure))
    if operation is None or source is None or not isinstance(source.this, exp.Subquery):
        return None
    inner = source.this.this
    if not isinstance(inner, exp.Select) or any(inner.args.get(k) for k in ("having", "order", "limit")):
        return None
    group = inner.args.get("group")
    sums = [e.alias for e in inner.expressions if isinstance(e, exp.Alias) and isinstance(e.this, exp.Sum)]
    wanted = figure.this.name.casefold() if isinstance(figure.this, exp.Column) else ""
    if group is None or len(group.expressions) != 1 or [a.casefold() for a in sums] != [wanted]:
        return None
    return operation, inner


def _per_form(operation: str, inner: Any, names: Names) -> dict[str, Any]:
    """The form's `per`: added up for each record of a table, then averaged (or the smallest, largest) over those."""
    from sqlglot import expressions as exp

    key = inner.args["group"].expressions[0]
    out = _form_of(inner, names)
    used = {t.alias_or_name.casefold(): t.name.casefold() for t in inner.find_all(exp.Table)}
    table = used.get(key.table.casefold()) if key.table else next(
        (t for t in used.values() if (t, key.name.casefold()) in names.keys), None)
    thing = names.keys.get((table, key.name.casefold()))
    if thing not in names.tables:
        raise Cannot("added up for something that is no table")
    out.update(operation=operation, split=[], per=names.tables[thing], top=0)
    return out


def _conjuncts(node: Any) -> list[Any]:
    from sqlglot import expressions as exp

    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [] if node is None else [node]


def _form_of(tree: Any, names: Names) -> dict[str, Any]:
    from sqlglot import expressions as exp

    joins = tree.args.get("joins") or []
    source = tree.find(exp.From)
    if source is None:
        raise Cannot("no FROM")
    used: dict[str, str] = {}  # alias -> table
    for item in (source.this, *(j.this for j in joins)):
        if not isinstance(item, exp.Table) or item.name.casefold() not in names.tables:
            raise Cannot("table not in the list")
        if item.name.casefold() in used.values():
            raise Cannot("self join")
        used[item.alias_or_name.casefold()] = item.name.casefold()

    def place(column: Any) -> tuple[str, str]:
        name = column.name.casefold()
        if column.table:
            table = used.get(column.table.casefold())
        else:
            table = next((t for t in used.values() if (t, name) in names.columns), None)
        if table is None or (table, name) not in names.columns:
            raise Cannot("column not in the list")
        return table, name

    def ident(column: Any) -> str:
        return names.columns[place(column)]

    def end(column: Any) -> tuple[str, str]:
        """(table, column) of any column, listed or a key."""
        name = column.name.casefold()
        table = used.get(column.table.casefold()) if column.table else next(
            (t for t in used.values() if (t, name) in names.columns or (t, name) in names.keys), None)
        if table is None:
            raise Cannot("column not in the list")
        return table, name

    def unlisted_key(column: Any) -> bool:
        where = end(column)
        return where not in names.columns and where in names.keys

    up: dict[str, set[str]] = collections.defaultdict(set)
    conditions: list[Any] = []

    def joined(node: Any) -> bool:
        if not (isinstance(node, exp.EQ) and isinstance(node.this, exp.Column) and isinstance(node.expression, exp.Column)):
            return False
        one, two = end(node.this), end(node.expression)
        if one[0] == two[0]:
            raise Cannot("column compared with column")
        link = names.links.get(frozenset({one, two}))
        if link is None:
            raise Cannot("join not along a known link")
        up[link[0]].add(link[1])
        return True

    for join in joins:
        if join.args.get("side"):
            raise Cannot("outer join")
        if join.args.get("on") is None:
            raise Cannot("join without ON")
        conditions += [c for c in _conjuncts(join.args["on"]) if not joined(c)]
    where = tree.args.get("where")
    conditions += [c for c in _conjuncts(where.this if where else None) if not joined(c)]

    def above(table: str, seen: set[str]) -> set[str]:
        for parent in up.get(table, ()):
            if parent not in seen:
                seen.add(parent)
                above(parent, seen)
        return seen

    leaf = next((t for t in used.values() if set(used.values()) <= above(t, {t})), None)
    if leaf is None:
        raise Cannot("join repeats rows")

    out: dict[str, Any] = {"filters": [], "split": [], "year": 0, "month": 0, "top": 0}
    dated = re.compile(r"^STRFTIME\('(%Y|%Y-%m|%m)',\s*(.+)\)$", re.IGNORECASE)

    def date_of(node: Any) -> tuple[str, str] | None:
        """(format, column id) of strftime('%Y', '%Y-%m' or '%m', column)."""
        if not dated.match(_render(node)):
            return None
        column = node.find(exp.Column)
        return (dated.match(_render(node)).group(1), ident(column)) if column is not None else None

    signs = {exp.EQ: "=", exp.NEQ: "!=", exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">="}
    turned = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
    opened: dict[tuple[str, int], set[str]] = {}  # date ranges by (column, year): both ends = that year
    months: list[tuple[str, int]] = []
    for node in conditions:
        op = signs.get(type(node))
        if op is None:
            raise Cannot(f"condition {type(node).__name__}")
        left, right = node.this, node.expression
        if isinstance(left, (exp.Literal, exp.Neg)):
            left, right, op = right, left, turned.get(op, op)
        if not isinstance(right, (exp.Literal, exp.Neg)):
            raise Cannot("column compared with column" if isinstance(right, exp.Column) else "computed condition")
        value = _render(right) if isinstance(right, exp.Neg) else str(right.this)
        day = re.fullmatch(r"(\d{4})-(01-01|12-31)(?: 00:00:00| 23:59:59)?", value)
        if day and op != "=" and isinstance(left, exp.Column):
            year = int(day.group(1)) - (1 if op == "<" and day.group(2) == "01-01" else 0)
            if (op, day.group(2)) in ((">=", "01-01"), (">", "12-31")):
                opened.setdefault((ident(left), year + (op == ">")), set()).add("from")
                continue
            if (op, day.group(2)) in (("<=", "12-31"), ("<", "01-01")):
                opened.setdefault((ident(left), year), set()).add("to")
                continue
        period = date_of(left)
        if period:
            form, column = period
            if form == "%m":  # one month, meant of the year that another condition on the same date names
                if op != "=" or not value.isdigit() or months:
                    raise Cannot("date condition other than one year or month")
                months.append((column, int(value)))
                continue
            found = re.fullmatch(r"(\d{4})" if form == "%Y" else r"(\d{4})-(\d\d)", value)
            if op != "=" or not found:
                raise Cannot("date condition other than one year or month")
            if out["year"]:
                raise Cannot("two periods")
            out["year"], out["date"] = int(found.group(1)), column
            out["month"] = int(found.group(2)) if form == "%Y-%m" else 0
        elif isinstance(left, exp.Column):
            column = ident(left)
            if any(f["column"] == column for f in out["filters"]):
                raise Cannot("two conditions on one column")
            out["filters"].append({"column": column, "op": op, "value": value})
        else:
            raise Cannot("computed condition")

    for (column, year), ends in opened.items():
        if ends != {"from", "to"} or out["year"]:
            raise Cannot("date condition other than one year or month")
        out["year"], out["date"] = year, column

    for column, month in months:
        if not out["year"] or out["month"] or out["date"] != column:
            raise Cannot("a month without its year")
        out["month"] = month

    aliases = {s.alias.casefold(): s.this for s in tree.expressions if isinstance(s, exp.Alias)}

    def plain(node: Any) -> Any:
        while True:
            if isinstance(node, (exp.Alias, exp.Paren, exp.Round, exp.Cast)):
                node = node.this
            elif isinstance(node, exp.Column) and not node.table and node.name.casefold() in aliases:
                node = aliases[node.name.casefold()]
            else:
                return node

    chosen = [plain(s) for s in tree.expressions]
    figures = [s for s in chosen if isinstance(s, exp.AggFunc)]
    listed = [s for s in chosen if not isinstance(s, exp.AggFunc)]
    group, order, limit = tree.args.get("group"), tree.args.get("order"), tree.args.get("limit")
    first = order.expressions[0] if order else None
    ordered = plain(first.this) if first is not None else None
    if len({_render(f) for f in figures}) > 1:
        raise Cannot("two figures")
    figure = figures[0] if figures else (ordered if group and isinstance(ordered, exp.AggFunc) else None)
    if figure is None:
        raise Cannot("no figure (rows or values listed)")
    argument = figure.this
    if isinstance(figure, exp.Count):
        if isinstance(argument, exp.Distinct):
            if len(argument.expressions) != 1 or not isinstance(argument.expressions[0], exp.Column):
                raise Cannot("count of different combinations")
            out["operation"], out["column"] = "different", ident(argument.expressions[0])
        else:
            if isinstance(argument, exp.Column) and place(argument)[0] != leaf:
                raise Cannot("figure over repeated rows")
            out["operation"], out["column"] = "rows", names.tables[leaf]
    else:
        operation = {exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}.get(type(figure))
        if operation is None:
            raise Cannot(f"aggregate {type(figure).__name__}")
        while isinstance(argument, exp.Paren):
            argument = argument.this
        if isinstance(argument, exp.Column):
            table = place(argument)[0]
            out["column"] = ident(argument)
        elif isinstance(argument, exp.Mul) and isinstance(argument.this, exp.Column) \
                and isinstance(argument.expression, exp.Column):
            one, two = place(argument.this), place(argument.expression)
            table = one[0]
            out["column"] = names.products.get((table, frozenset({one[1], two[1]}))) if one[0] == two[0] else None
            if not out["column"]:
                raise Cannot("arithmetic")
        else:
            raise Cannot("arithmetic")
        if operation in ("sum", "average") and table != leaf:
            raise Cannot("figure over repeated rows")
        out["operation"] = operation

    grouped: list[tuple[str, str]] = []  # (table, column id)
    keyed: list[tuple[str, str]] = []  # (table, the table its unlisted key names)
    for node in group.expressions if group else ():
        node = plain(node)
        period = date_of(node)
        if period:
            out["split"].append("year" if period[0] == "%Y" else "month")
            out["date"] = period[1]
        elif isinstance(node, exp.Column) and unlisted_key(node):
            keyed.append((end(node)[0], names.keys[end(node)]))
        elif isinstance(node, exp.Column):
            grouped.append((place(node)[0], ident(node)))
        else:
            raise Cannot("computed group")
    shown = [n for n in listed if isinstance(n, exp.Column) and not unlisted_key(n)]
    for table, thing in keyed:  # the key only keeps equal names apart: the name shown is the split, else the record itself
        if not any(t in (table, thing) for t, _ in grouped):
            named = [(place(n)[0], ident(n)) for n in shown if place(n)[0] in (table, thing)]
            if named:
                grouped.extend(named)
            elif thing in names.tables:
                out["split"].append(names.tables[thing])
            else:
                raise Cannot("column not in the list")
    for table, column in grouped:  # a name and its key: the form splits by the name, the engine takes care of the key
        if column not in names.ids or not any(t == table and c not in names.ids for t, c in grouped):
            out["split"].append(column)
    for node in listed:
        if not group:
            raise Cannot("a column listed beside the figure")
        if date_of(node) is None and not (isinstance(node, exp.Column) and (
                unlisted_key(node) or place(node)[0] in {t for t, _ in grouped})):
            raise Cannot("a column listed that is not grouped")
    if limit is not None:
        many = int(limit.expression.this)
        if group:
            if first is None:
                raise Cannot("LIMIT without ORDER BY")
            if _render(ordered) != _render(figure):
                raise Cannot("ordered by something else than the figure")
            if not first.args.get("desc"):
                raise Cannot("smallest first")
            out["top"] = many
    if tree.args.get("offset"):
        raise Cannot("OFFSET")
    return out


def translated(record: dict[str, Any], sql: str, database: Database, confirmed: Database, names: Names) -> dict[str, Any]:
    """Would "the model writes SQL, the app translates and calculates" keep this statement?"""
    columns, rows, why = run_sql(database.path, sql) if sql else ([], [], "no select")
    if why:
        return {"outcome": "not a runnable select"}
    if record.get("verdict") == "refused":
        return {"outcome": "says it cannot"}
    form, blocked = translate(sql, names)
    if form is None:
        return {"outcome": "not translatable", "constructs": blocked}
    done = limited(confirmed._rows, dict(form))  # noqa: SLF001
    if done["why"]:
        return {"outcome": "engine refuses", "form": form, "why": done["why"]}
    nothing = not rows or all(c is None for r in rows for c in r)
    same = nothing and all(r[-1] in (None, 0) for r in done["rows"]) or not nothing \
        and rows_match(done["columns"], done["rows"], rows)
    return {"outcome": "same" if same else "different figure", "form": form,
            "calculated": [list(r) for r in done["rows"][:10]]}


def keys(args: argparse.Namespace) -> int:
    """No model: which key statements can the form say, and does calculate then give the key's figure?"""
    data = json.loads(args.sentences.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for name in SETS[args.set]:
        database = Database(name, (args.sqlite_dir / f"{name}.sqlite").resolve())
        database.prepare(None)
        other = confirmed_copy(database, None)
        names = Names(other)
        for row in data:
            if row["database"] != name or R._sql_kind(row) != "answer":  # noqa: SLF001
                continue
            record: dict[str, Any] = {"id": row["id"], "database": name, "sql": str(row.get("sql") or row.get("expected"))}
            try:
                record.update(translated(record, record["sql"], database, other, names))
            except Exception as error:  # noqa: BLE001
                traceback.print_exc()
                record.update(outcome="fault", why=f"{type(error).__name__}: {error}"[:200])
            out.append(record)
            print(f"KEY {row['id']} [{record['outcome']}] {record.get('constructs', '')} {record.get('why', '')} "
                  f"{json.dumps(record.get('form'))}", flush=True)
            (args.out / f"aiprobe-keys-{args.set}.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        database.bench.close()
        other.bench.close()
    return 0


def ask(args: argparse.Namespace) -> int:
    fmt, model = args.format, MODEL_OF[args.format]
    data = json.loads(args.sentences.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in data}
    names = SETS[args.set]
    rows = [r for name in names for r in data if r["database"] == name]
    if args.limit:
        rows = rows[: args.limit]
        names = tuple(dict.fromkeys(r["database"] for r in rows))
    if model == "8b":  # three spread thirds: a run that is cut short is still a fair sample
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
    confirmed: dict[str, Database] = {}
    try:
        server, adapter, ai = R._serve(databases[names[0]].bench, model, args.model_cache.resolve())  # noqa: SLF001
        llm = Server(adapter)
        profile_tokens = int(databases[names[0]].bench.engine._dialog_way.profile()["out_tokens"])  # noqa: SLF001
        for name, database in databases.items():
            database.prepare(ai)
            if fmt in FORMS or fmt in ("E", "H"):
                confirmed[name] = confirmed_copy(database, ai)
            if fmt != "A":
                system = form_system(database) if fmt in FORMS \
                    else database.sql_system + ("" if fmt == "B" else "\n" + database.date_line)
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
                        if fmt in FORMS:
                            schema = form_schema(confirmed[name])
                        cap = profile_tokens if fmt == "A" else FORM_TOKENS if fmt in FORMS else SQL_TOKENS
                        got = llm.chat(system, user, cap, schema)
                    if fmt == "H":
                        first_sql = sql_of(got["raw"])
                        _, _, error = run_sql(database.path, first_sql) if first_sql else ([], [], "no SELECT statement")
                        if error:
                            record.update(first_raw=got["raw"], first_why=error, repaired=True)
                            again = llm.chat(system, user, SQL_TOKENS, more=(
                                {"role": "assistant", "content": got["raw"]},
                                {"role": "user", "content": REPAIR.format(error=database_error(database.path, first_sql, error))}))
                            again["output_tokens"] = (again["output_tokens"] or 0) + (got["output_tokens"] or 0)
                            got = again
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
                    elif fmt in FORMS:
                        try:
                            form = json.loads(got["raw"])
                        except ValueError:
                            form = None
                        if form is None:
                            record.update(verdict="not_runnable", why="broken form")
                        elif "cannot" in form:
                            record.update(verdict="refused", form=form)
                        else:
                            verdict, why, result = form_answer(confirmed[name], form, record["kind"], key)
                            record.update(form=form, verdict=verdict, why=why, result=result[:20])
                            record["verdict_as_set_up"] = form_answer(database, form, record["kind"], key)[0]
                        record.setdefault("verdict_as_set_up", record["verdict"])
                    else:
                        sql = sql_of(got["raw"])
                        columns, result, why = run_sql(database.path, sql) if sql else ([], [], "no select")
                        record.update(sql=sql, why=why, columns=columns, result=[list(r) for r in result[:20]])
                        record["verdict"] = verdict_of(record["kind"], columns, result, why, key)
                except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                    traceback.print_exc()
                    record.update(verdict="fault", why=f"{type(error).__name__}: {error}"[:300])
                if fmt in ("E", "H") and "sql" in record:  # afterwards, without the model
                    try:
                        record["translation"] = translated(record, record["sql"], database, confirmed[name],
                                                           Names(confirmed[name]))
                    except Exception as error:  # noqa: BLE001
                        traceback.print_exc()
                        record["translation"] = {"outcome": "fault", "why": f"{type(error).__name__}: {error}"[:200]}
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
        for database in (*databases.values(), *confirmed.values()):
            database.bench.close()
    return 0 if any(r["verdict"] != "fault" for r in payload["records"]) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI answer format experiment")
    parser.add_argument("--format", choices=(*sorted(MODEL_OF), "keys"), required=True)
    parser.add_argument("--set", choices=sorted(SETS), required=True)
    parser.add_argument("--sqlite-dir", type=Path, required=True)
    parser.add_argument("--sentences", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--minutes", type=float, default=0)
    args = parser.parse_args(argv)
    return keys(args) if args.format == "keys" else ask(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
