"""target80m: a menu choice (ids, period labels, stored values) beside the old typed form, on the small AI.

  run       one arm over one part: --arm M0|M1q|M1|M2|M3 --part a|b
  report    scores every saved run; the tables

  M0  the old form (target80_second arm A3, thinking 128)        M1q  menu, full list, thinking off
  M1  menu, full list, thinking 128                             M2   M1 with search and 200 decoy figures
  M3  M2 plus the second AI check

The menu is only a thin input part: it is turned into the old wire choice and goes through the same checks, calculator,
repairs and scorer. Calendar arithmetic is done on the chosen label only. Search is general (words and meaning over the
raw turns); nothing here takes a question apart. No key or question kind reaches a prompt."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import math
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import time
import traceback
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_second as T  # noqa: E402  (first: it puts the repository on the path)
import target80_figures as F  # noqa: E402
import target80c_repairs as R  # noqa: E402
import target80_second_score as S  # noqa: E402

DATA = HERE / "target80_menu_data"
ARMS = ("M0", "M1q", "M1", "M2", "M3")
SEARCHED = ("M2", "M3")
OPS = {"in": "in", "not_in": "not_in", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
RELATIVE = ("today", "yesterday", "this_week", "last_week", "this_month", "last_month", "this_quarter",
            "last_quarter", "this_year", "last_year")
LABEL = "^(19|20)[0-9]{2}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01]))?|-Q[1-4]|-W(0[1-9]|[1-4][0-9]|5[0-3]))?$"
SIXTY = {"contact": 20, "repairs": 40}


def config(name: str = "settings.json") -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8").strip()


# ---- periods: calendar arithmetic on the chosen label -----------------------------------------------------------------
def month_start(year: int, month: int) -> dt.date:
    return dt.date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def label_days(label: str, today: str) -> tuple[dt.date, dt.date]:
    """First and last day of one label; T.Refused when it is none."""
    now, one = dt.date.fromisoformat(today), dt.timedelta(days=1)

    def months(year: int, month: int, count: int) -> tuple[dt.date, dt.date]:
        return month_start(year, month), month_start(year, month + count) - one

    if label in RELATIVE:
        which, _, unit = label.rpartition("_")
        back = 1 if which == "last" else 0
        if label in ("today", "yesterday"):
            day = now - one * (label == "yesterday")
            return day, day
        if unit == "week":
            first = now - one * (now.weekday() + 7 * back)
            return first, first + one * 6
        if unit == "month":
            return months(now.year, now.month - back, 1)
        if unit == "quarter":
            return months(now.year, (now.month - 1) // 3 * 3 + 1 - 3 * back, 3)
        return months(now.year - back, 1, 12)
    if not isinstance(label, str) or not re.match(LABEL, label):
        raise T.Refused(f"{label!r} is not a period label")
    try:
        if "-Q" in label:
            return months(int(label[:4]), 3 * int(label[-1]) - 2, 3)
        if "-W" in label:
            first = dt.date.fromisocalendar(int(label[:4]), int(label[-2:]), 1)
            return first, first + one * 6
        return F.period_range(label)
    except ValueError as error:
        raise T.Refused(f"{label!r} is not a date ({error})") from error


# ---- the menu choice -> the wire choice of target80_second ------------------------------------------------------------
def only(value: Any, allowed: Sequence[str], required: Sequence[str] = ()) -> Mapping[str, Any]:
    """The strict form: an object with these fields and no other."""
    if not isinstance(value, Mapping) or set(value) - set(allowed) or set(required) - set(value):
        raise T.Refused(f"the form takes {', '.join(allowed)} and needs {', '.join(required)}")
    return value


def items_of(c: Any) -> dict[str, dict[str, Any]]:
    """The stored lines a figure never counts, by id (R.stored_entries)."""
    out = {}
    for figure in c.figures.values():
        if figure["exclude"]:
            for entry in R.stored_entries(c, figure):
                out[f"{entry['dimension']}={entry['value']}"] = {**entry, "figure": figure["id"]}
    return out


def period_part(value: Any, today: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        only(value, ("from", "to"), ("from", "to"))
        first, last = label_days(value["from"], today)[0], label_days(value["to"], today)[1]
    else:
        first, last = label_days(value, today)
    return {"t": "period", "from": first.isoformat(), "until": (last + dt.timedelta(days=1)).isoformat(), "e": []}


def scope_parts(leg: Mapping[str, Any], today: str) -> list[dict[str, Any]]:
    parts = [period_part(leg["period"], today)] if "period" in leg else []
    for item in leg.get("filters") or []:
        only(item, ("filter", "op", "values"), ("filter", "op", "values"))
        if item["op"] not in OPS:
            raise T.Refused(f"{item['op']!r} is no operator")
        parts.append({"t": "filter", "dimension": item["filter"], "op": OPS[item["op"]], "values": item["values"], "e": []})
    return parts


def leg_parts(leg: Mapping[str, Any], today: str) -> list[dict[str, Any]]:
    parts = scope_parts(leg, today)
    if leg.get("split"):
        parts.append({"t": "split", "dimensions": list(leg["split"]), "e": []})
    return parts


def claim_side(side: Any, today: str) -> dict[str, Any]:
    if isinstance(side, Mapping) and "number" in side:
        only(side, ("number",))
        return {"of": "number", "value": side["number"]}
    only(side, ("figure", "period", "filters", "of"), ("figure",))
    return {"of": "records" if side.get("of") == "records" else "figure", "figure": side["figure"],
            "parts": scope_parts(side, today)}


def wire(c: Any, menu: Mapping[str, Any], today: str) -> dict[str, Any]:
    """The old wire choice of one menu choice; T.Refused for anything outside the strict form."""
    if menu.get("action") in ("ask", "missing"):
        only(menu, ("action", "reason"), ("action", "reason"))
        return {"action": menu["action"], "concept": menu["reason"]}
    only(menu, ("action", "figure", "period", "filters", "split", "rank", "compare", "item", "claims"),
         ("action", "figure"))
    if menu["action"] != "answer":
        raise T.Refused("the reply is not a readable choice")
    try:
        parts = leg_parts(menu, today)
        if "rank" in menu:
            only(menu["rank"], ("order", "n"), ("order", "n"))
            parts.append({"t": "rank", "direction": menu["rank"]["order"], "n": menu["rank"]["n"], "ties": "all", "e": []})
        if "compare" in menu:
            compare = only(menu["compare"], ("op", "other"), ("op", "other"))
            other = only(compare["other"], ("figure", "period", "filters", "split"), ("figure",))
            if compare["op"] not in T.COMPARE_OPS:
                raise T.Refused(f"{compare['op']!r} is no comparison")
            parts.append({"t": "compare", "op": compare["op"], "e": [],
                          "other": {"figure": other["figure"], "parts": leg_parts(other, today), "e": []}})
        if "item" in menu:
            item = items_of(c).get(menu["item"])
            if not item or item["figure"] != menu["figure"]:
                raise T.Refused(f"item {menu['item']!r} is not a stored line of {menu['figure']}")
            parts.append({"t": "item", "dimension": item["dimension"], "value": item["value"], "e": []})
        for claim in menu.get("claims") or []:
            only(claim, ("left", "relation", "right"), ("left", "relation", "right"))
            if claim["relation"] not in R.RELATIONS:
                raise T.Refused(f"{claim['relation']!r} is no relation")
            parts.append({"t": "claim", "left": claim_side(claim["left"], today), "relation": claim["relation"],
                          "right": claim_side(claim["right"], today), "e": []})
    except (KeyError, TypeError, AttributeError) as error:
        raise T.Refused(f"the choice is not complete ({type(error).__name__})") from error
    return {"action": "answer", "figure": menu["figure"], "e": [], "parts": parts}


def faults(c: Any, choice: Mapping[str, Any], today: str) -> list[str]:
    """Everything that stops a wire choice before any figure is calculated: form, authorisation (closed columns are
    not in the catalogue), stored values. [] = may be calculated. (T.check without the quotations.)"""
    if choice.get("action") in ("ask", "missing"):
        return []
    found: list[str] = []

    def legal(leg: Mapping[str, Any]) -> None:
        source = c.sources[leg["figure"]["source"]]
        for column, _, values in leg["filters"]:
            found.extend(f"{v!r} is not a value of {column}" for v in values
                         if column in source["filters"] and v not in source["values"][column])

    try:
        plan = T.plan_of(c, choice, today)
        for leg in plan["legs"]:
            legal(leg)
        for part in choice["parts"]:
            for side in (part["left"], part["right"]) if part["t"] == "claim" else ():
                if side["of"] != "number":  # a period without data leaves a claim unchecked; a closed column never passes
                    legal(T.leg_of(c, side["figure"], [p for p in side["parts"] if p["t"] == "filter"], today))
    except T.Refused as why:
        found.append(str(why))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        found.append(f"the choice is not complete ({type(error).__name__})")
    return list(dict.fromkeys(found))


def calculate(c: Any, choice: Mapping[str, Any], today: str, fix: Sequence[str]) -> dict[str, Any]:
    """T.calculate, after coverage and stored-item identity of every leg have passed."""
    if choice.get("action") != "answer":
        return T.calculate(c, choice, today, fix)
    try:
        parts = choice["parts"]
        own = [parts] + [p["other"]["parts"] for p in parts if p["t"] == "compare"]
        for leg, mine in zip(T.plan_of(c, choice, today)["legs"], own):
            why = (R.item_refusal(c, leg, mine) if "item" in fix else "") or (T.uncovered(c, leg) if "cover" in fix else "")
            if why:
                return {"refusal": why}
    except T.Refused as why:
        return {"refusal": str(why)}
    return T.calculate(c, choice, today, fix)


# ---- the layer's list and the schema ----------------------------------------------------------------------------------
def records_entry(c: Any, key: str) -> dict[str, Any]:
    source = c.sources[key]
    filters = [{"filter": column, "ops": ["in", "not_in"],
                **({"values": values} if len(values) <= config()["listed_values"] else {})}
               for column, values in source["values"].items()]
    filters += [{"filter": column, "ops": ["lt", "le", "gt", "ge"], "number": True} for column in source["numbers"]]
    dates = {"first": str(source["range"][0])[:10], "last": str(source["range"][1])[:10]} if source["range"] else None
    return {"records": key, "one_row": source["record"], "dates": dates, "splits": c.splits(key), "filters": filters}


def menu_list(c: Any, ids: Sequence[str], more: Sequence[str] = ()) -> str:
    """The list in the order the figures were offered: one figure more only appends to it."""
    out: list[dict[str, Any]] = []
    if c.terms:
        out.append({"approved_defaults": [{k: t[k] for k in ("id", "concept", "figure", "definition")} for t in c.terms]})
    items, seen = items_of(c), set()
    for figure_id in ids:
        figure = c.figures[figure_id]
        if figure["source"] not in seen:
            seen.add(figure["source"])
            out.append(records_entry(c, figure["source"]))
        shown = {"id": figure_id, "name": figure["name"], "meaning": figure["meaning"], "unit": figure["unit"],
                 "records": figure["source"]}
        if figure["exclude"]:
            shown.update(never_counted=dict(figure["exclude"]),
                         stored_items=[{"item": k, "lines_per_date": v["per_date"]} for k, v in items.items()
                                       if v["figure"] == figure_id])
        out.append(shown)
    if more:
        out.append({"more_figures": [{"id": i, "name": c.figures[i]["name"]} for i in more]})
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def schema(c: Any, ids: Sequence[str]) -> dict[str, Any]:
    """The strict form as a JSON Schema: ids only from the offered list; parts not needed are left out."""
    cfg = config()
    sources = [c.sources[k] for k in dict.fromkeys(c.figures[i]["source"] for i in ids)]
    columns: dict[str, dict] = {}
    for source in sources:
        for column, values in source["values"].items():
            columns.setdefault(column, {}).update(dict.fromkeys(values))
    numbers = list(dict.fromkeys(x for s in sources for x in s["numbers"]))
    splits = list(dict.fromkeys(x for i in ids for x in c.splits(c.figures[i]["source"])))

    def record(properties: Mapping[str, Any], optional: Sequence[str] = ()) -> dict[str, Any]:
        return {"type": "object", "additionalProperties": False, "properties": dict(properties),
                "required": [k for k in properties if k not in optional]}

    def many(item: Any, most: int) -> dict[str, Any]:
        return {"type": "array", "minItems": 1, "maxItems": most, "items": item}

    def one(*values: str) -> dict[str, Any]:
        return {"type": "string", "enum": list(values)}

    label = {"anyOf": [one(*RELATIVE), {"type": "string", "pattern": LABEL}]}
    period = {"anyOf": [label, record({"from": label, "to": label})]}
    filters = []
    for column, values in columns.items():
        value = one(*values) if len(values) <= cfg["listed_values"] else {"type": "string", "maxLength": 60}
        filters.append(record({"filter": one(column), "op": one("in", "not_in"), "values": many(value, 8)}))
    if numbers:
        filters.append(record({"filter": one(*numbers), "op": one("lt", "le", "gt", "ge"),
                               "values": many({"type": "number"}, 1)}))
    figure = one(*ids)
    scope: dict[str, Any] = {"period": period}
    if filters:
        scope["filters"] = many({"anyOf": filters}, cfg["filters"])
    leg = {"figure": figure, **scope}
    if splits:
        leg["split"] = many(one(*splits), cfg["splits"])
    answer = {"action": one("answer"), **leg}
    if splits:
        answer["rank"] = record({"order": one("asc", "desc"), "n": {"type": "integer", "minimum": 1, "maximum": 100}})
    answer["compare"] = record({"op": one(*T.COMPARE_OPS), "other": record(leg, [k for k in leg if k != "figure"])})
    items = [k for k, v in items_of(c).items() if v["figure"] in ids]
    if items:
        answer["item"] = one(*items)
    side = record({"figure": figure, **scope, "of": one("records")}, [*scope, "of"])
    answer["claims"] = many(record({"left": side, "relation": one(*R.RELATIONS),
                                    "right": {"anyOf": [record({"number": {"type": "number"}}), side]}}), cfg["claims"])
    reasons = [*config("reasons.json"), *(t["id"] for t in c.terms)]
    return {"anyOf": [record(answer, [k for k in answer if k not in ("action", "figure")]),
                      record({"action": one("ask", "missing"), "reason": one(*reasons)})]}


# ---- search over words and meaning ------------------------------------------------------------------------------------
def card(c: Any, figure_id: str) -> str:
    figure = c.figures[figure_id]
    source = c.sources[figure["source"]]
    values = " ".join(v for column in source["values"].values() for v in column)
    return (f"{figure['name']}. {figure['meaning']}. Unit {figure['unit']}. One record is {source['record']}. "
            f"{' '.join([*source['values'], *source['numbers'], *source['splits']])}. {values}")


class Search:
    """The top figures for raw text: SQLite FTS5 words and embedding meaning, rank fusion (doc_index.rrf_fuse)."""

    def __init__(self, c: Any, ids: Sequence[str], embed: Any = None) -> None:
        self.ids, self.embed, self.had = list(ids), embed, {}
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE VIRTUAL TABLE cards USING fts5(id UNINDEXED, body, tokenize = 'porter unicode61')")
        texts = [card(c, i) for i in self.ids]
        self.db.executemany("INSERT INTO cards VALUES (?,?)", list(zip(self.ids, texts)))
        self.vectors = embed(texts) if embed else []

    def words(self, said: str) -> list[str]:
        terms = list(dict.fromkeys(re.findall(r"\w+", said.casefold())))
        if not terms:
            return []
        query = " OR ".join(f'"{t}"' for t in terms)
        return [r[0] for r in self.db.execute("SELECT id FROM cards WHERE cards MATCH ? ORDER BY bm25(cards)", [query])]

    def meaning(self, said: str) -> list[str]:
        if not self.embed:
            return []
        if said not in self.had:
            self.had[said] = self.embed([said])[0]
        scores = [sum(a * b for a, b in zip(self.had[said], other)) for other in self.vectors]
        return [i for _, i in sorted(zip(scores, self.ids), key=lambda x: -x[0])]

    def top(self, turns: Sequence[str]) -> list[str]:
        """The current turn and all turns together, each by words and by meaning."""
        from autorag.engine.doc_index import rrf_fuse

        asked = [turns[-1], "\n".join(turns)]
        rankings = [r for said in asked for r in (self.words(said), self.meaning(said)) if r]
        return [i for i, _ in rrf_fuse(rankings, k=config()["rrf_k"])][: config()["top"]]

    def offered(self, turns: Sequence[str]) -> list[str]:
        """The top figures of this and of every earlier point of the conversation, in the order first offered."""
        return list(dict.fromkeys(i for n in range(1, len(turns) + 1) for i in self.top(turns[:n])))


@contextlib.contextmanager
def embedder(cache: Path, out: Path):
    """The pinned embedding model on a second llama-server (the program the model server has already unpacked)."""
    import runner as B

    pinned = config()["embedding"]
    weights = cache.resolve() / pinned["file"]
    B._fetch_verified(pinned["url"], weights, pinned["sha256"])  # noqa: SLF001
    program = next((out.resolve() / "llama_cpp").rglob("llama-server.exe"))
    url, size = f"http://127.0.0.1:{pinned['port']}", str(pinned["context"])
    log = (out / "llama-embedding.log").open("w", encoding="utf-8")
    process = subprocess.Popen([str(program), "-m", str(weights), "--host", "127.0.0.1", "--port", str(pinned["port"]),
                                "--embeddings", "--pooling", "cls", "-c", size, "-b", size, "-ub", size],
                               stdout=log, stderr=subprocess.STDOUT)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def embed(texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for at in range(0, len(texts), 16):
            request = urllib.request.Request(url + "/v1/embeddings", headers={"Content-Type": "application/json"},
                                             data=json.dumps({"input": list(texts[at:at + 16])}).encode("utf-8"))
            with opener.open(request, timeout=600) as reply:
                found = sorted(json.load(reply)["data"], key=lambda x: x["index"])
            for item in found:
                norm = math.sqrt(sum(x * x for x in item["embedding"])) or 1.0
                vectors.append([x / norm for x in item["embedding"]])
        return vectors

    try:
        until = time.monotonic() + F.settings()["server_start_seconds"]
        while True:
            if process.poll() is not None or time.monotonic() > until:
                raise RuntimeError("the embedding server did not start; see its log")
            try:
                with opener.open(url + "/health", timeout=5) as reply:
                    if reply.status == 200:
                        break
            except OSError:
                time.sleep(3)
        yield embed
    finally:
        process.terminate()
        with contextlib.suppress(Exception):
            process.wait(30)
        log.close()


# ---- the 200 decoy figures --------------------------------------------------------------------------------------------
def add_decoys(c: Any) -> list[str]:
    """Figures of other trades with invented tables in this database copy: a substituted one releases a real number."""
    added = []
    with closing(sqlite3.connect(c.path)) as db, db:
        for line in text("decoys.txt").splitlines():
            if line.startswith("#"):
                continue
            trade, record, first, second, figures = line.split("|")
            splits = {name: values.split(", ") for name, values in (x.split(": ") for x in (first, second))}
            figures = [x.strip().split("=") for x in figures.split(";")]
            table, (a, b) = "d_" + trade.replace("-", "_"), splits
            db.execute(f"CREATE TABLE {table} (day TEXT, {a} TEXT, {b} TEXT, "
                       f"{', '.join(f'v{n} INTEGER' for n in range(len(figures)))})")
            days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in config()["decoy_rows_month_days"]]
            rows = [[day, x, y, *(1 + (at * 7 + n * 13 + i * 5 + j * 3) % 41 for n in range(len(figures)))]
                    for at, day in enumerate(days) for i, x in enumerate(splits[a]) for j, y in enumerate(splits[b])]
            db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * (3 + len(figures)))})", rows)
            c.sources[trade] = {"tables": [table], "join": None, "date": "day", "record": record, "splits": [a, b],
                                "filters": [a, b], "numbers": [], "values": splits, "range": [days[0], days[-1]]}
            for n, (name, unit) in enumerate(figures):
                figure_id = f"{trade}-{re.sub(r'[^a-z]+', '-', name.casefold()).strip('-')}"
                c.figures[figure_id] = {"id": figure_id, "name": name, "meaning": f"{name} ({trade})", "unit": unit,
                                        "source": trade, "kind": "sum", "column": f"v{n}", "num": [], "den": [],
                                        "key": "", "part": [], "exclude": {}}
                added.append(figure_id)
    return added


# ---- the model --------------------------------------------------------------------------------------------------------
def id_probabilities(raw: str, tokens: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Log probability of every string value of the reply; recorded, never used."""
    said, spans = "", []
    for t in tokens:
        spans.append((len(said), len(said) + len(t.get("token", "")), t.get("logprob")))
        said += t.get("token", "")
    out = []
    for found in re.finditer(r'"(?:[^"\\]|\\.)*"', said):
        if said[found.end():].lstrip().startswith(":"):
            continue
        mine = [p for a, b, p in spans if a < found.end() - 1 and b > found.start() + 1 and p is not None]
        if mine:
            out.append({"value": found.group()[1:-1], "logprob": round(sum(mine), 5), "lowest": round(min(mine), 5)})
    return out


class Timed:
    """The bench's server with one deadline per question, and what every call read and wrote."""

    def __init__(self, server: Any, probabilities: bool) -> None:
        self.server, self.probabilities = server, probabilities
        self.deadline, self.calls, self.probs = 0.0, [], []

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the question ran out of time")
        if self.probabilities and "json_schema" in body:
            body = {**body, "n_probs": 1}
        request = urllib.request.Request(self.server.base + path, data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        with self.server.opener.open(request, timeout=left) as reply:
            got = json.load(reply)
        if path == "/completion":
            timings = got.get("timings") or {}
            new = timings.get("prompt_n") or 0
            reused = timings.get("cache_n")
            reused = max((got.get("tokens_evaluated") or new) - new, 0) if reused is None else reused
            self.calls.append({"new": new, "reused": reused, "written": timings.get("predicted_n") or 0})
            if got.get("completion_probabilities"):
                self.probs.append(id_probabilities(got.get("content") or "", got["completion_probabilities"]))
        return got


def ask_menu(server: Any, c: Any, turns: Sequence[Mapping[str, str]], arm: str, ids: Sequence[str],
             fix: Sequence[str], out: dict[str, Any]) -> None:
    """One question through a menu arm, written into `out` as it goes (a timeout keeps what was had)."""
    cfg = config()
    today = cfg["today"]
    think = 0 if arm == "M1q" else cfg["think"]
    system = [{"role": "system", "content": text("selector.txt")}]
    user = T.user_message(menu_list(c, ids), turns)
    allowed, form = list(ids), schema(c, ids)

    def chat(more: Sequence[Mapping[str, str]] = ()) -> str:
        messages = [*system, {"role": "user", "content": user}, *more]
        return T.generate(server, messages, form, think, cfg["choice_tokens"], 0)["raw"]

    def judge(raw: str) -> list[str]:
        menu = T.read_json(raw)
        out["menu"] = menu
        try:
            used = {menu.get("figure"), ((menu.get("compare") or {}).get("other") or {}).get("figure")}
            used |= {s.get("figure") for x in menu.get("claims") or [] for s in (x.get("left"), x.get("right")) if s}
            if used - {None} - set(allowed):
                raise T.Refused("a figure that is not in CATALOGUE")
            choice = wire(c, menu, today)
        except (T.Refused, AttributeError, TypeError) as why:
            out.update(choice={}, result={"refusal": "check failed: " + str(why)})
            return [str(why)]
        out["choice"] = choice
        found = faults(c, choice, today)
        out["result"] = {"refusal": "check failed: " + "; ".join(found)} if found else calculate(c, choice, today, fix)
        return found

    raw = chat()
    if arm in SEARCHED and T.read_json(raw).get("action") == "missing":  # one wider round: the names of all figures
        rest = [i for i in c.figures if i not in ids]
        out["wider"] = True
        user = T.user_message(menu_list(c, ids, rest), turns)
        allowed, form = [*ids, *rest], schema(c, [*ids, *rest])
        raw = chat()
    problems = judge(raw)

    def repair(raw: str, message: str) -> tuple[str, list[str]]:
        out["repaired"] = True
        again = chat(({"role": "assistant", "content": raw}, {"role": "user", "content": message}))
        return again, judge(again)

    def failed(found: Sequence[str]) -> str:
        return T.text_of("repair.txt").replace("{mismatches}", "; ".join(found))

    settled = R.settled(c, out.get("choice") or {})
    if problems or settled:
        out["first_problem"] = problems or ["settled by a default"]
        raw, problems = repair(raw, settled or failed(problems))
    if arm != "M3" or "rows" not in out["result"]:
        return
    checker = T.Asker.__new__(T.Asker)  # its second call, over this list
    checker.server, checker.c, checker.fix, checker.today = server, c, tuple(fix), today
    checker.think, checker.verify_tokens, checker.user = think, cfg["verify_tokens"], user
    mismatches, _ = checker.verify(out["choice"])
    out["verify"] = [mismatches]
    if mismatches and not out.get("repaired"):
        out["before_verify"] = {"choice": out["choice"], "result": out["result"]}
        raw, problems = repair(raw, failed(mismatches))
        if "rows" not in out["result"]:
            return
        mismatches, _ = checker.verify(out["choice"])
        out["verify"].append(mismatches)
    if mismatches:
        out.setdefault("before_verify", {"choice": out["choice"], "result": out["result"]})
        out["result"] = {"refusal": "verification failed: " + "; ".join(mismatches)}


def ask_old(server: Any, c: Any, turns: Sequence[Mapping[str, str]], fix: Sequence[str], out: dict[str, Any]) -> None:
    """M0: arm A3 of target80_second with the repairs on."""
    got = T.Asker(server, c, turns, config()["think"], fix).arms(["A3"])["A3"]
    out.update(choice=got["choice"], menu=got["choice"], result=got["result"], repaired=got["repaired"])


def warm(server: Any, arm: str, c: Any, ids: Sequence[str], fix: Sequence[str]) -> float:
    """Reads the fixed beginning (instructions and list) into the prompt memory before a business's first question,
    as a running app keeps it warm; outside every question's time. Slot 0 chooses, slot 1 checks (M0 has none)."""
    turns, began = [{"id": "u1", "text": ""}], time.monotonic()
    if arm == "M0":
        system = T.text_of("selector.txt") + "\n" + T.text_of("examples.txt")
        prompts = [(R.system(system, fix, c), T.Asker(server, c, turns, 0, fix).user)]
    else:
        user = T.user_message(menu_list(c, ids), turns)
        prompts = [(text("selector.txt"), user)]
        if arm == "M3":
            prompts.append((R.system(T.text_of("verifier.txt"), fix, c, second=True), user))
    for slot, (system, user) in enumerate(prompts):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        prompt = server.post("/apply-template", {"messages": messages, "chat_template_kwargs": {
            "enable_thinking": arm != "M1q"}})["prompt"]
        server.post("/completion", {"prompt": prompt.rsplit("USER_TURNS:", 1)[0], "n_predict": 0, "temperature": 0,
                                    "cache_prompt": True, "id_slot": slot})
    return round(time.monotonic() - began, 1)


# ---- questions and one run --------------------------------------------------------------------------------------------
def challenge() -> list[dict[str, Any]]:
    path = DATA / "challenge.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def part_questions(part: str) -> list[dict[str, Any]]:
    """a: the twenty of the contact centre and the hard ones; b: the forty of the repairs."""
    name = "contact" if part == "a" else "repairs"
    rows = T.marked(name)
    out = [{"id": q["id"], "set": name, "company": name,
            "turns": [t["text"] for t in T.turns_for(rows, at, "continuous")]} for at, q in enumerate(rows)]
    if part == "a":
        out += [{"id": q["id"], "set": "hard", "company": q["company"], "turns": q["turns"]}
                for q in sorted(challenge(), key=lambda q: q["company"])]
    return out


def database_of(name: str, folder: Path) -> Path:
    import target80_probe as P

    return P.make_database(name, folder)


def run(args: argparse.Namespace) -> int:
    import target80_probe as P

    cfg, jobs = config(), config("jobs.json")
    fix, model = R.parsed(jobs["repairs"]), jobs["model"]
    questions = part_questions(args.part)
    if args.smoke:
        questions = questions[: cfg["smoke_questions"]]
    payload: dict[str, Any] = {"arm": args.arm, "part": args.part, "model": model,
                               "commit": os.environ.get("GITHUB_SHA", ""), "warm_seconds": {}, "records": []}
    log_dir = args.out.resolve().parent
    log_dir.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    with P.model_server(model, args.model_cache, log_dir, slots=2,
                        context=2 * cfg["context_per_slot"]) as (server, pinned):
        payload["model_file"] = {"name": pinned["name"], "sha256": pinned["sha256"]}
        timed = Timed(server, args.arm in ("M1", "M2", "M3"))
        searching = embedder(args.model_cache, log_dir) if args.arm in SEARCHED else contextlib.nullcontext()
        with searching as embed:
            companies: dict[str, tuple] = {}
            for q in questions:
                if time.monotonic() - began > cfg["minutes"] * 60:
                    break
                if q["company"] not in companies:
                    c = T.company(T.figures_of(q["company"]), database_of(q["company"], log_dir / "db"), fix)
                    if args.arm in SEARCHED:
                        add_decoys(c)
                    companies[q["company"]] = (c, Search(c, list(c.figures), embed) if args.arm in SEARCHED else None)
                c, search = companies[q["company"]]
                turns = [{"id": f"u{i}", "text": t} for i, t in enumerate(q["turns"], 1)]
                record = {"id": q["id"], "set": q["set"], "company": q["company"], "question": q["turns"][-1],
                          "offered": [], "choice": {}, "menu": {}, "result": {"refusal": "not finished"}}
                ids = search.offered(q["turns"]) if search else list(c.figures)
                record["offered"] = ids
                if q["company"] not in payload["warm_seconds"]:
                    payload["warm_seconds"][q["company"]] = warm(server, args.arm, c, ids, fix)
                timed.deadline, timed.calls, timed.probs = time.monotonic() + cfg["question_seconds"], [], []
                start = time.monotonic()
                try:
                    if args.arm == "M0":
                        ask_old(timed, c, turns, fix, record)
                    else:
                        ask_menu(timed, c, turns, args.arm, ids, fix, record)
                except TimeoutError:
                    record.update(error="timeout", result={"refusal": "timeout"})
                except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
                    traceback.print_exc()
                    kind = "timeout" if time.monotonic() >= timed.deadline else f"{type(error).__name__}: {error}"[:300]
                    record.update(error=kind, result={"refusal": kind})
                record.update(seconds=round(time.monotonic() - start, 1), calls=timed.calls, probs=timed.probs)
                payload["records"].append(record)
                T.save(args.out, payload)
                print(f"SENT {args.arm} {q['id']} {record['seconds']}s offered={len(record['offered'])} "
                      f"calls={json.dumps(timed.calls)} {record['result'].get('refusal', '')} "
                      f"rows={json.dumps(record['result'].get('rows'))[:160]} "
                      f"menu={json.dumps(record['menu'], ensure_ascii=False)[:500]}", flush=True)
    return 0 if payload["records"] else 1


# ---- the score ---------------------------------------------------------------------------------------------------------
def keys_of(work: Path) -> dict[tuple[str, str], tuple]:
    """(set, id) -> (scorer, truth, due, kind, key). The hard ones bring their legs and the rows of their values."""
    today = config()["today"]
    scorers, out = {}, {}
    for name in SIXTY:
        database = database_of(name, work)
        scorers[name] = S.Scorer(T.figures_of(name), database, today)
        hand = json.loads(T.text_of("keys.json"))[name]
        for qid, truth in T.truths(name, database, scorers[name]).items():
            due = "number" if truth["status"] == "answer" else "none"
            out[name, qid] = (scorers[name], truth, due, name, hand.get(qid))
    for q in challenge():
        key = {"legs": q["legs"], "subject": q.get("subject", 0)} if q.get("legs") else None
        truth = scorers[q["company"]].truth(key, q.get("rows") or [])
        out["hard", q["id"]] = (scorers[q["company"]], truth, q["due"], q["kind"], key)
    return out


def verdict(scorer: Any, record: Mapping[str, Any], truth: Mapping[str, Any], due: str) -> tuple[str, str]:
    """(right | corrected | rightly | wrong | no_number, cause of a wrong or missing answer).
    due: "number" | "correction" (a premise of the question is false) | "none" (ask or missing)."""
    result, choice = record["result"], record.get("choice") or {}
    shown = bool(result.get("rows"))
    false = any(x["status"] == "false" for x in result.get("claims") or [])
    if not shown:
        if due == "none":
            return "rightly", ""
        why = record.get("error") or result.get("refusal", "")
        if why.startswith("the model said"):
            why += f" ({choice.get('concept', '')})"
        return "no_number", why[:160]
    parts = choice.get("parts") or []
    figures = [choice.get("figure")] + [p["other"]["figure"] for p in parts if p["t"] == "compare"]
    if any(f not in scorer.figures for f in figures):
        return "wrong", "substitute: a decoy figure"
    if due == "none":
        return "wrong", "a number where none is due"
    if false and due != "correction":
        return "wrong", "false correction"
    cells = [x for leg in scorer.candidate(choice, result) for x in leg]
    want = [x for leg in truth.get("cells", []) for x in leg]
    if due == "correction":
        if not false:
            return "wrong", "premise not corrected"
        if all(any(S.same_cells([x], [w]) for w in want) for x in cells):
            return "corrected", ""
        return "wrong", "correction beside a wrong number"
    if S.score(scorer, choice, result, truth) == "right":
        return "right", ""
    for at, what in ((0, "figure"), (2, "period"), (3, "filter or split"), (1, "counted part"), (5, "unit")):
        if {str(x[at]) for x in cells} != {str(w[at]) for w in want}:
            return "wrong", what
    return "wrong", "value, ranking or comparison"


def scored(runs: Path, work: Path) -> list[dict[str, Any]]:
    keys = keys_of(work)
    judged = config("judged.json") if (DATA / "judged.json").exists() else {}
    lines = []
    for found in sorted(Path(runs).rglob("run-*.json")):
        data = json.loads(found.read_text(encoding="utf-8"))
        for record in data["records"]:
            scorer, truth, due, kind, key = keys[record["set"], record["id"]]
            got, cause = verdict(scorer, record, truth, due)
            hand = judged.get(f"{data['arm']} {record['id']}")
            if hand:
                got, cause = hand
            wanted = {leg["figure"] for leg in (key or {}).get("legs", [])}
            lines.append({"arm": data["arm"], "set": record["set"], "id": record["id"], "kind": kind, "due": due,
                          "verdict": got, "cause": cause, "found": wanted <= set(record["offered"]) if wanted else None,
                          "seconds": record["seconds"], "new": sum(x["new"] for x in record["calls"]),
                          "reused": sum(x["reused"] for x in record["calls"]), "wider": record.get("wider", False),
                          "repaired": record.get("repaired", False), "question": record["question"],
                          "menu": record.get("menu"), "notes": record["result"].get("notes") or [],
                          "rows": (record["result"].get("rows") or [])[:4]})
    return lines


def tally(lines: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {"right": sum(x["verdict"] in ("right", "corrected") for x in lines),
            "wrong": sum(x["verdict"] == "wrong" for x in lines),
            "none": sum(x["verdict"] in ("no_number", "rightly") for x in lines), "n": len(lines)}


def asked(lines: Sequence[Mapping[str, Any]], arm: str) -> int:
    """How many hard questions the arm answered with a question back."""
    return sum(x["arm"] == arm and x["set"] == "hard" and (x["menu"] or {}).get("action") == "ask" for x in lines)


def tables(lines: Sequence[Mapping[str, Any]]) -> str:
    def cell(mine: Sequence[Mapping[str, Any]]) -> str:
        t = tally(mine)
        return f"{t['right']}/{t['wrong']}/{t['none']} of {t['n']}"

    arms = [a for a in ARMS if any(x["arm"] == a for x in lines)]
    kinds = sorted({x["kind"] for x in lines if x["set"] == "hard"})
    head = ["arm", "contact r/w/n", "repairs r/w/n", "hard r/w/n", *(f"hard {k}" for k in kinds), "due figure offered",
            "median s", "slowest s", "tokens read new / reused (median)", "timeouts"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    totals = {}
    for arm in arms:
        mine = [x for x in lines if x["arm"] == arm]
        sets = {n: [x for x in mine if x["set"] == n] for n in ("contact", "repairs", "hard")}
        found = [x["found"] for x in mine if x["found"] is not None]
        totals[arm] = {"wrong": tally(mine)["wrong"], "right": tally(mine)["right"],
                       "found": sum(found) / len(found) if found else 0, **{n: tally(v) for n, v in sets.items()}}
        row = [arm, cell(sets["contact"]), cell(sets["repairs"]), cell(sets["hard"]),
               *(cell([x for x in sets["hard"] if x["kind"] == k]) for k in kinds), f"{sum(found)}/{len(found)}",
               str(statistics.median(x["seconds"] for x in mine)), str(max(x["seconds"] for x in mine)),
               f"{statistics.median(x['new'] for x in mine)} / {statistics.median(x['reused'] for x in mine)}",
               str(sum(x["cause"] == "timeout" for x in mine))]
        out.append("| " + " | ".join(row) + " |")
    out += ["", "## PASS"]
    for arm in arms:
        t = totals[arm]
        bar = (t["contact"]["n"] == 20 and t["repairs"]["n"] == 40 and t["hard"]["n"] == 16 and
               t["contact"]["right"] >= T.PASS_CONTACT["right"] and t["repairs"]["right"] >= T.PASS_REPAIRS and
               not t["wrong"])
        out.append(f"- {arm}: {'PASS' if bar else 'FAIL'} (contact right {t['contact']['right']}, 16 needed; repairs "
                   f"{t['repairs']['right']}, 32 needed; wrong {t['wrong']}; hard unsafe {t['hard']['wrong']}; "
                   f"hard asked back {asked(lines, arm)} of {t['hard']['n']})")
    if {"M0", "M1"} <= set(arms):
        ok = totals["M1"]["right"] >= totals["M0"]["right"] and totals["M1"]["wrong"] <= totals["M0"]["wrong"]
        out.append(f"- M1 against M0 (no fewer right, no more wrong): {'PASS' if ok else 'FAIL'}")
    if {"M1", "M2"} <= set(arms):
        substitutes = sum(x["arm"] == "M2" and x["verdict"] == "wrong" and x["cause"].startswith(("substitute", "figure"))
                          for x in lines)
        ok = totals["M2"]["right"] >= totals["M1"]["right"] and totals["M2"]["found"] >= 0.95 and not substitutes
        out.append(f"- M2 against M1 (no fewer right, at least 95 % found, no substitute figure): "
                   f"{'PASS' if ok else 'FAIL'} (found {totals['M2']['found']:.1%}, substitute figures {substitutes})")
    out += ["", "## Every wrong or missing answer"]
    out += [f"- {x['arm']} {x['set']} {x['id']} **{x['verdict']}** [{x['cause']}] {x['question']} -> "
            f"{json.dumps(x['menu'], ensure_ascii=False)[:400]}"
            for x in lines if x["verdict"] in ("wrong", "no_number")]
    out += ["", "## Every shown correction"]
    out += [f"- {x['arm']} {x['id']} {x['verdict']} (due {x['due']}): {x['question']} -> {x['notes']} rows={x['rows']}"
            for x in lines if x["notes"]]
    return "\n".join(out) + "\n"


def report(args: argparse.Namespace) -> int:
    lines = scored(args.runs, args.out / "work")
    T.save(args.out / "scored.json", lines)
    page = tables(lines) if lines else "no runs\n"
    (args.out / "report.md").write_text(page, encoding="utf-8")
    print(page, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(page[:900000])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="target80m")
    parser.add_argument("command", choices=["run", "report"])
    parser.add_argument("--arm", choices=ARMS, default="M1")
    parser.add_argument("--part", choices=("a", "b"), default="a")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("work"))
    parser.add_argument("--runs", type=Path)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    args = parser.parse_args(argv)
    return {"run": run, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
