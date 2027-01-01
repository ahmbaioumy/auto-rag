"""ORDER gpttest: the second experiment's way C (arm A4, its own texts and code) with a GPT model in place of the local AI.

  keys    the 116 ids and the keys (scope read from the fixture's own SQL), checked against the fixture's values
  run     the questions, up to --jobs codex calls at once; every reply is saved; a restart goes on where it stopped
  report  scores the saved records (target80_second_score, plus the comparison operation it does not look at)

Only the AI is exchanged: target80_second.Asker asks, checks, calculates and verifies exactly as on the bench; `Codex`
below stands where the llama server stood. The fixture file is read with `git show` into a folder outside the repository;
nothing of it reaches a figure, a prompt or an example."""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import target80_second as T  # noqa: E402
import target80_second_score as S  # noqa: E402

DATA = HERE / "gpttest_data"
MODEL, EFFORT = "gpt-6-astra", "medium"
TODAY = "2026-12-30"  # fixtures.TODAY
FIXTURE = "15d58d74:autorag/testsupport/traps/fixtures.py"
WORK = Path(tempfile.gettempdir()) / "gpttest_work"  # outside the repository
CODEX = Path.home() / ".claude" / "bin" / "codex.cmd"  # the usage gate's shim; never the npm file directly
NORMAL_MAX_USED = 80  # the gate's lowered floor of today belongs to another task: this one keeps 20% free
COMPANIES = ("contact", "hire")

_settings = T.settings
T.settings = lambda: {**_settings(), "today": TODAY}

PREAMBLE = ("This is one stateless function call made by an application. Use no tools, read no files and run nothing; "
            "instructions about coding sessions do not apply to it. Reply with the JSON only.\n\n")
DISABLE = ("shell_tool", "unified_exec", "plugins", "apps", "browser_use", "browser_use_external", "in_app_browser",
           "computer_use", "image_generation", "multi_agent", "multi_agent_v2", "code_mode_host", "sleep_tool", "goals",
           "view_image",
           "hooks", "skill_search", "tool_suggest", "workspace_dependencies", "shell_snapshot", "remote_plugin",
           "plugin_sharing", "skill_mcp_dependency_install")


# ---- the fixture -------------------------------------------------------------------------------------------------------
def fixtures():
    folder = WORK / "fixture"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "trap_fixtures.py"
    if not path.exists():
        path.write_bytes(subprocess.run(["git", "-C", str(HERE), "show", FIXTURE], capture_output=True, check=True).stdout)
    import importlib.util

    spec = importlib.util.spec_from_file_location("trap_fixtures", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["trap_fixtures"] = module
    spec.loader.exec_module(module)
    return module


def databases(fx) -> dict[str, Path]:
    out = {}
    for name in COMPANIES:
        out[name] = WORK / "db" / f"{name}.sqlite"
        if not out[name].exists():
            out[name].parent.mkdir(parents=True, exist_ok=True)
            fx.write_database(name, out[name])
    return out


def company(name: str, path: Path) -> T.F.Company:
    return T.company(DATA / f"{name}.json", path)


# ---- the 116 -----------------------------------------------------------------------------------------------------------
def chosen(fx) -> list:
    """All traps of both businesses, then twins in file order, the same number from each, until 116."""
    traps = [q for q in fx.questions() if q.kind == "trap"]
    need = 116 - len(traps)
    twins = {n: [q for q in fx.questions() if q.kind == "twin" and q.business == n][: need // 2] for n in COMPANIES}
    picked = {q.id for q in [*traps, *twins["contact"], *twins["hire"]]}
    out = [q for q in fx.questions() if q.id in picked]
    assert len(out) == 116
    return out


# ---- the keys, read from the fixture's SQL ------------------------------------------------------------------------------
class NoFigure(Exception):
    """The frozen figures cannot say this key."""


ROWS = {"calls": "call-records", "contracts": "contracts", "workshop_bills": "bills"}
SUMS = {("calls", "offered"): "calls-offered", ("calls", "answered"): "calls-answered",
        ("calls", "handled"): "calls-handled", ("calls", "talk_seconds"): "talk-time", ("budget", "amount_aed"): "budget",
        ("contracts", "returned"): "returned-contracts", ("contracts", "rental_days"): "rental-days"}
AVERAGES = {("calls", "wait_seconds"): "average-wait", ("calls", "talk_seconds"): "average-talk",
            ("contracts", "rental_days"): "average-rental-days"}
DISTINCTS = {"customer_no": "customers", "renter_no": "renters", "mechanic_name": "mechanics"}
MONEY = {"contracts": "rental", "workshop_bills": "workshop"}
RATIOS = {("calls", "answered", "offered"): ["answer-rate"], ("calls", "handled", "answered"): ["handled-rate"],
          ("contracts", "returned", ""): ["return-rate"]}
PARTS = {("calls", "answered"): "calls-answered", ("calls", "handled"): "calls-handled",
         ("calls", "offered"): "calls-offered", ("contracts", "returned"): "returned-contracts"}
FLAGS = (("in", 1), (">", 0), (">=", 1), ("not_in", 0))  # every way to say "the 0/1 column is 1"


def where_of(text: str) -> tuple[list | None, dict]:
    period, where, ends = None, {}, {}
    for part in text.split(" AND "):
        column, op, value = re.fullmatch(r"\s*(\w+) (>=|<|=) '?([^']*)'?\s*", part).groups()
        if op == "=":
            where[column] = int(value) if value.isdigit() else value
        else:
            ends[op] = value
    if ends:
        period = [ends[">="], ends["<"]]
    return period, where


def leg(figure: str, period, where: dict, op: str = "in", split=(), rank=None) -> dict:
    out = {"figure": figure, "period": period, "split": list(split), "rank": rank, "where": {}}
    for column, value in where.items():
        if value == 1 and op != "in":
            out["where"][column] = [[op, 0 if op in (">", "not_in") else 1]]
        else:
            out["where"][column] = [value]
    return out


def legs_for(table: str, what: str, period, where: dict) -> list[dict]:
    """The single-leg ways the figures can say `SELECT what FROM table WHERE period AND where`."""
    where = dict(where)
    currency = where.pop("currency", None)
    if table == "budget" and where.get("line") == "Total":
        del where["line"]  # both Total lines added = all other lines of the month, which is what the figure counts
    figures: list[tuple[str, dict]] = []
    if what == "COUNT(*)":
        figures.append((ROWS[table], where))
        flags = [c for c in where if where[c] == 1]
        for column in flags:  # "answered calls": the records where it is 1 = the sum of the column
            if (table, column) in PARTS:
                figures.append((PARTS[table, column], {k: v for k, v in where.items() if k != column}))
    elif found := re.fullmatch(r"COALESCE\(SUM\((\w+)\), 0\)", what):
        column = found[1]
        if column == "amount" and currency:
            figures.append((f"{MONEY[table]}-amount-{currency.lower()}", where))
        elif (table, column) in SUMS:
            figures.append((SUMS[table, column], where))
            if (table, column) in PARTS:
                figures.append((ROWS[table], {**where, column: 1}))
    elif found := re.fullmatch(r"AVG\((\w+)\)", what):
        column = found[1]
        if column == "amount" and currency:
            figures.append((f"average-{MONEY[table]}-{currency.lower()}", where))
        elif (table, column) in AVERAGES:
            figures.append((AVERAGES[table, column], where))
            if column == "talk_seconds" and where.get("answered") == 1:  # average-talk is already per answered call
                figures.append(("average-talk", {k: v for k, v in where.items() if k != "answered"}))
    elif found := re.fullmatch(r"COUNT\(DISTINCT (\w+)\)", what):
        figures.append((DISTINCTS[found[1]], where))
    out = []
    for figure, own in figures:
        flagged = any(own[c] == 1 for c in own)
        out += [leg(figure, period, own, op) for op, _ in (FLAGS if flagged else FLAGS[:1])]
    return out


def specs(sql: str) -> list[dict]:
    """Every accepted way to say one key statement: [{"legs": [...], "op": "", "scale": 1}]."""
    if found := re.fullmatch(r"SELECT 1\.0 \* \(.*\) / (\d+)", sql):
        return []  # talk time in minutes or hours: no figure has that unit
    if found := re.fullmatch(r"SELECT \((.*)\) - \((.*)\)", sql):
        first, second = specs(found[1]), specs(found[2])
        return [{"legs": [a["legs"][0], b["legs"][0]], "op": "difference"} for a in first for b in second]
    if found := re.fullmatch(r"SELECT SUM\((\w+)\) FROM queue_report WHERE report_month = '([\d-]+)'(?: AND queue = '(\w+)')?",
                             sql):
        column, month, queue = found.groups()
        first = dt.date.fromisoformat(month)
        period = [month, (first + dt.timedelta(days=32)).replace(day=1).isoformat()]
        figure = {"staffed_hours": "staffed-hours", "talk_minutes": "talk-minutes"}[column]
        return [{"legs": [leg(figure, period, {"queue": queue} if queue else {})], "op": ""}]
    if "LIMIT 1 OFFSET" in sql:
        return []  # one of the two lines called Total: never counted by the budget figure
    if found := re.fullmatch(r"SELECT substr\(\w+, 1, 7\) FROM (\w+) WHERE (.*) GROUP BY 1 ORDER BY (.*) (ASC|DESC) LIMIT 1",
                             sql):
        table, condition, score, order = found.groups()
        period, where = where_of(condition)
        rank = ["asc" if order == "ASC" else "desc", 1]
        if score == "COUNT(*)":
            figures = [ROWS[table], *(["calls-offered"] if table == "calls" else [])]
        elif score == "1.0 * SUM(answered) / COUNT(*)":
            figures = ["answer-rate"]
        else:
            column = re.fullmatch(r"SUM\((\w+)\)", score)[1]
            currency = where.pop("currency", None)
            figures = [f"{MONEY[table]}-amount-{currency.lower()}" if column == "amount" else SUMS[table, column]]
        return [{"legs": [leg(f, period, where, split=["month"], rank=rank)], "op": ""} for f in figures]
    if found := re.fullmatch(r"SELECT 1\.0 \* SUM\((\w+)\) / (?:SUM\((\w+)\)|COUNT\(\*\)) FROM (\w+) WHERE (.*)", sql):
        top, bottom, table, condition = found.groups()
        period, where = where_of(condition)
        bottom = bottom or ""
        out = [{"legs": [leg(f, period, where)], "op": ""} for f in RATIOS.get((table, top, bottom), [])]
        under = [SUMS[table, bottom]] if bottom else [ROWS[table]]
        out += [{"legs": [leg(PARTS[table, top], period, where), leg(u, period, where)], "op": "percent_of"} for u in under]
        return out
    what, table, condition = re.fullmatch(r"SELECT (.*) FROM (\w+) WHERE (.*)", sql).groups()
    period, where = where_of(condition)
    return [{"legs": [one], "op": ""} for one in legs_for(table, what, period, where)]


def choice_of(spec: dict) -> dict:
    """A key said in the wire contract (to check the keys against the calculator; never part of a prompt)."""
    e = [{"turn": "u1", "quote": "x"}]

    def parts(one: dict) -> list[dict]:
        out: list[dict] = []
        if one["period"]:
            out.append({"t": "period", "from": one["period"][0], "until": one["period"][1], "e": e})
        for column, wanted in one["where"].items():
            op, value = wanted[0] if isinstance(wanted[0], list) else ("in", wanted[0])
            out.append({"t": "filter", "dimension": column, "op": op, "values": [value], "e": e})
        if one["split"]:
            out.append({"t": "split", "dimensions": one["split"], "e": e})
        if one["rank"]:
            out.append({"t": "rank", "direction": one["rank"][0], "n": one["rank"][1], "ties": "all", "e": e})
        return out

    first = spec["legs"][0]
    out = {"action": "answer", "figure": first["figure"], "e": e, "parts": parts(first)}
    for other in spec["legs"][1:]:
        out["parts"].append({"t": "compare", "op": spec["op"], "e": e,
                             "other": {"figure": other["figure"], "e": e, "parts": parts(other)}})
    return out


def accepted(c: T.F.Company, sql: str, value) -> tuple[list[dict], list[str]]:
    """The accepted specs of one fixture key with the rows the scorer wants; values are the FIXTURE's own.

    Only a ranked key's month value and the two legs of a comparison come from the calculator, and the month (or the
    derived number) must then be the fixture's."""
    good, faults = [], []
    for spec in specs(sql):
        figure = c.figures.get(spec["legs"][0]["figure"])
        if figure is None:
            faults.append(f"no figure {spec['legs'][0]['figure']}")
            continue
        scale = 100 if figure["unit"] == "percent" else 1
        got = T.calculate(c, choice_of(spec), TODAY)
        rows = got.get("rows")
        if not rows:
            if value in (0, None) or got.get("refusal") == "no data for this choice":
                continue  # the calculator says no number where the key's line does not exist
            faults.append(f"{spec['legs'][0]['figure']}: {got.get('refusal')}")
            continue
        if isinstance(value, str):  # ranked month
            if [r["group"] for r in rows] != [[value]]:
                faults.append(f"{spec['legs'][0]['figure']}: month {[r['group'] for r in rows]} not {value}")
                continue
            spec["rows"] = [[(value, rows[0]["value"])]]
        elif spec["op"]:
            derived = got["derived"][0]["value"]
            want = value * 100 if spec["op"] == "percent_of" else value
            if not S.close(derived, want):
                faults.append(f"{spec['op']}: {derived} not {want}")
                continue
            spec["derived"] = want
            spec["rows"] = [[(r["value"],)] for r in rows]
        else:
            if not S.close(rows[0]["value"], value * scale):
                faults.append(f"{spec['legs'][0]['figure']}: {rows[0]['value']} not {value * scale}")
                continue
            spec["rows"] = [[(value * scale,)]]
        good.append(spec)
    return good, faults


def keys(fx, dbs: dict[str, Path]) -> dict[str, dict]:
    out = {}
    companies = {n: company(n, dbs[n]) for n in COMPANIES}
    for q in chosen(fx):
        entry = {"business": q.business, "trap": q.trap, "kind": q.kind, "question": q.text,
                 "due": {fx.NUMBER: "number", fx.ASK: "ask", fx.WHY_NOT: "decline"}[q.outcome],
                 "about": q.ask_about or q.reason, "specs": [], "values": [], "unsayable": [], "faults": []}
        for label, python, sql in q.keys:
            value = python(dt.date.fromisoformat(TODAY))
            good, faults = accepted(companies[q.business], sql(dt.date.fromisoformat(TODAY)), value)
            entry["values"].append([label, value])
            entry["specs"] += good
            entry["faults"] += faults
            if not good:
                entry["unsayable"].append(label)
        out[q.id] = entry
    return out


def make_keys(args) -> int:
    fx = fixtures()
    found = keys(fx, databases(fx))
    DATA.joinpath("keys.json").write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ids = [f"{i}\t{k['business']}\t{k['kind']}\t{k['trap']}\t{k['due']}" for i, k in found.items()]
    DATA.joinpath("ids.txt").write_text("\n".join(ids) + "\n", encoding="utf-8")
    count = lambda **w: sum(all(k[a] == b for a, b in w.items()) for k in found.values())
    print("ids", len(found), {f"{n} {k}": count(business=n, kind=k) for n in COMPANIES for k in ("trap", "twin")})
    for i, k in found.items():
        if k["faults"]:
            print("FAULT", i, k["faults"])
        if k["due"] == "number" and not k["specs"]:
            print("NO FIGURE CAN SAY THE KEY", i, k["question"], k["values"])
    return 0


# ---- the model: codex in the llama server's place ------------------------------------------------------------------------
class Blocked(Exception):
    """No call was made or no answer came (gate, quota, network): the question stays open for the next run."""


class Invalid(Exception):
    """The model used a tool, a command or a file."""


def strict(schema):
    """The bench's schema as an OpenAI output schema: maxLength is not taken, the root must be an object."""
    if isinstance(schema, dict):
        return {k: strict(v) for k, v in schema.items() if k != "maxLength"}
    return [strict(v) for v in schema] if isinstance(schema, list) else schema


def wire(schema):
    if "anyOf" in schema and "type" not in schema:
        return {"type": "object", "additionalProperties": False, "required": ["choice"],
                "properties": {"choice": strict(schema)}}, True
    return strict(schema), False


def prompt_of(messages) -> str:
    text = PREAMBLE + messages[1]["content"]
    for message in messages[2:]:
        text += ("\n\nYOUR PREVIOUS REPLY:\n" if message["role"] == "assistant" else "\n\n") + message["content"]
    return text


def catalog_file() -> Path:
    """The CLI's own model list with gpt-6-astra stripped of code mode, agents, patch tool, search and its system text."""
    path = WORK / "config" / "catalog.json"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        npm = Path(os.environ["APPDATA"]) / "npm" / "codex.cmd"  # reads a local list, no model call
        raw = subprocess.run([str(npm), "debug", "models"], capture_output=True, check=True).stdout
        model = next(m for m in json.loads(raw)["models"] if m["slug"] == MODEL)
        model.update(tool_mode=None, multi_agent_version=None, experimental_supported_tools=[],
                     apply_patch_tool_type=None, supports_search_tool=False, shell_type="disabled",
                     base_instructions="", model_messages=None, node_repl_disabled=True)
        path.write_text(json.dumps({"models": [model]}), encoding="utf-8")
    return path


def command(system_file: Path, schema_file: Path, empty: Path) -> list[str]:
    out = [str(CODEX), "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
           "-s", "read-only", "-C", empty.as_posix(), "-m", MODEL, "--output-schema", schema_file.as_posix()]
    for setting in (f"model_reasoning_effort={EFFORT}", f"model_catalog_json={catalog_file().as_posix()}",
                    f"model_instructions_file={system_file.as_posix()}", "web_search=disabled", "project_doc_max_bytes=0",
                    "include_permissions_instructions=false", "include_environment_context=false",
                    "include_apps_instructions=false", "include_collaboration_mode_instructions=false",
                    "skills.include_instructions=false"):
        out += ["-c", setting]
    for feature in DISABLE:
        out += ["--disable", feature]
    return [*out, "-"]


def sessions() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"


def rollout_of(thread: str) -> Path | None:
    return next(iter(sessions().rglob(f"rollout-*{thread}.jsonl")), None) if thread else None


def limits_of(path: Path) -> dict | None:
    last = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if '"rate_limits"' in line:
            try:
                got = json.loads(line)["payload"]["rate_limits"]
                if got.get("primary") and got.get("secondary"):
                    last = got
            except (ValueError, KeyError, AttributeError):
                pass
    return last


def usage_now() -> dict | None:
    """Used percent of both windows from the newest rollout that says it (a passed window counts as 0)."""
    for path in sorted(sessions().rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        if limits := limits_of(path):
            return {name: 0 if limits[name]["resets_at"] <= time.time() else limits[name]["used_percent"]
                    for name in ("primary", "secondary")}
    return None


def tool_uses(events: list[dict], rollout: Path | None) -> list[str]:
    used = [e["item"]["type"] for e in events
            if e.get("type", "").startswith("item.") and e["item"]["type"] not in ("agent_message", "reasoning", "error")]
    for line in rollout.read_text(encoding="utf-8", errors="replace").splitlines() if rollout else ():
        try:
            payload = json.loads(line).get("payload") or {}
        except ValueError:
            continue
        if str(payload.get("type", "")).endswith(("_call", "_call_output")):
            used.append(payload["type"])
    return used


def codex_call(system: str, prompt: str, schema: dict, folder: Path) -> dict:
    """One fresh codex exec. Raises Blocked when no usable answer can have been given."""
    if used := usage_now():
        if max(used.values()) > NORMAL_MAX_USED:
            raise Blocked(f"usage {used} is over {NORMAL_MAX_USED}%")
    else:
        raise Blocked("no readable usage record")
    folder.mkdir(parents=True, exist_ok=True)
    empty = Path(tempfile.mkdtemp(prefix="gpttest_empty_"))
    (folder / "system.txt").write_text(system, encoding="utf-8")
    (folder / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
    began = time.monotonic()
    try:
        done = subprocess.run(command(folder / "system.txt", folder / "schema.json", empty), input=prompt.encode("utf-8"),
                              capture_output=True, timeout=600, cwd=empty)
    except subprocess.TimeoutExpired as error:
        raise Blocked("no answer in 600 s") from error
    seconds = round(time.monotonic() - began, 1)
    events = []
    for line in done.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("{"):
            events.append(json.loads(line))
    thread = next((e.get("thread_id") for e in events if e.get("type") == "thread.started"), "")
    said = [e["item"]["text"] for e in events
            if e.get("type") == "item.completed" and e["item"]["type"] == "agent_message"]
    turn = next((e for e in events if e.get("type") == "turn.completed"), None)
    if done.returncode or turn is None or not said:
        why = [e for e in events if e.get("type") in ("error", "turn.failed")]
        raise Blocked(f"exit {done.returncode}: {json.dumps(why)[:600]} {done.stderr.decode('utf-8', 'replace')[-600:]}")
    rollout = rollout_of(thread)
    return {"said": said[-1], "seconds": seconds, "usage": turn.get("usage") or {}, "thread": thread,
            "tools": tool_uses(events, rollout), "rollout_found": rollout is not None,
            "limits": limits_of(rollout) if rollout else None}


class Codex:
    """`server.post` of target80_second.generate (thinking budget 0): the template step carries the messages on."""

    def __init__(self, replies: Path, call=codex_call) -> None:
        self.replies, self.call, self.lock = replies, call, threading.Lock()

    def post(self, path: str, body: dict) -> dict:
        if path == "/apply-template":
            return {"prompt": json.dumps(body["messages"])}
        messages = json.loads(body["prompt"])
        system, prompt = messages[0]["content"], prompt_of(messages)
        schema, wrapped = wire(body["json_schema"])
        key = hashlib.sha256(json.dumps([MODEL, EFFORT, system, prompt, schema], sort_keys=True).encode()).hexdigest()[:24]
        saved = self.replies / f"{key}.json"
        if saved.exists():
            got = json.loads(saved.read_text(encoding="utf-8"))
        else:
            got = self.call(system, prompt, schema, WORK / "calls" / key)
            T.save(saved, {**got, "system": system, "prompt": prompt})
        if got["tools"]:
            raise Invalid(f"tool use: {got['tools']}")
        content = got["said"]
        if wrapped:
            content = json.dumps(T.read_json(content).get("choice") or {}, ensure_ascii=False)
        usage = got["usage"]
        return {"content": content, "stop_type": "eos", "tokens_evaluated": usage.get("input_tokens"),
                "timings": {"predicted_n": usage.get("output_tokens")}, "gpt_seconds": got["seconds"]}


# ---- the run ------------------------------------------------------------------------------------------------------------
def ask(server: Codex, c: T.F.Company, question: str) -> dict:
    """One question as its own conversation (none of these needs an earlier one), arm A4."""
    turns = [{"id": "u1", "text": question}]
    got = T.Asker(server, c, turns, 0).arms(["A4"])["A4"]
    return {"choice": got["choice"], "result": got["result"], "checks": got.get("checks"), "verify": got.get("verify"),
            "repaired": got["repaired"], "replies": [x["raw"] for x in got["calls"]], "calls": len(got["calls"])}


def run(args) -> int:
    fx = fixtures()
    dbs = databases(fx)
    frozen = json.loads((DATA / "keys.json").read_text(encoding="utf-8"))
    out = args.out
    wanted = args.ids.split(",") if args.ids else list(frozen)
    todo = [i for i in wanted if not (out / "records" / f"{i}.json").exists()]
    companies = {n: company(n, dbs[n]) for n in COMPANIES}
    catalog_file()
    stop = threading.Event()

    def one(qid: str) -> None:
        if stop.is_set():
            return
        k = frozen[qid]
        spent: list[float] = []
        server = Codex(out / "replies")
        post = server.post

        def timed(path: str, body: dict) -> dict:
            got = post(path, body)
            if "gpt_seconds" in got:
                spent.append(got["gpt_seconds"])
            return got

        server.post = timed
        try:
            record = ask(server, companies[k["business"]], k["question"])
        except Blocked as why:
            stop.set()
            print(f"BLOCKED at {qid}: {why}", flush=True)
            return
        except Invalid as why:
            record = {"crash": f"invalid answer, {why}"}
        except Exception as error:  # noqa: BLE001 - a crash is a result of the question
            traceback.print_exc()
            record = {"crash": f"{type(error).__name__}: {error}"[:300]}
        record = {"id": qid, "question": k["question"], "seconds": round(sum(spent), 1), **record}
        T.save(out / "records" / f"{qid}.json", record)
        print(f"DONE {qid} {record['seconds']}s calls={record.get('calls')} {record.get('crash', '')} "
              f"{(record.get('result') or {}).get('refusal', '')} rows="
              f"{json.dumps((record.get('result') or {}).get('rows'))[:150]}", flush=True)

    with futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(one, todo))
    left = [i for i in wanted if not (out / "records" / f"{i}.json").exists()]
    print(f"RUN: {len(wanted) - len(left)} of {len(wanted)} done, {len(left)} open; usage {usage_now()}", flush=True)
    return 3 if left else 0


# ---- scoring ------------------------------------------------------------------------------------------------------------
def matches(scorer: S.Scorer, choice: dict, result: dict, specs_: list[dict]) -> bool:
    """The number is one of the accepted readings, with its scope; for a comparison also the operation and result."""
    for spec in specs_:
        rows = [[(r[0], r[1]) if len(r) == 2 else (r[0],) for r in part] for part in spec["rows"]]
        truth = scorer.truth({"legs": spec["legs"]}, rows)
        if S.score(scorer, choice, result, truth) != "right":
            continue
        ops = [p["op"] for p in choice.get("parts") or [] if p["t"] == "compare"]
        if not spec["op"]:
            if not ops:
                return True
        elif ops == [spec["op"]] and result.get("derived") and S.close(result["derived"][0]["value"], spec["derived"]):
            return True
    return False


def all_true(scorer: S.Scorer, choice: dict, result: dict, specs_: list[dict]) -> bool:
    """Every shown figure is one of the accepted ones, also when several stand side by side."""
    true = []
    for spec in specs_:
        rows = [[(r[0], r[1]) if len(r) == 2 else (r[0],) for r in part] for part in spec["rows"]]
        true += [cell for part in scorer.truth({"legs": spec["legs"]}, rows)["cells"] for cell in part]
    shown = [cell for part in scorer.candidate(choice, result) for cell in part]
    return bool(shown) and all(any(S.same_cells([a], [b]) for b in true) for a in shown)


def kind_of(scorer: S.Scorer, k: dict, record: dict) -> str:
    """right | wrong | true_but_due | stopped (due a number) | held (due ask or decline: judged by hand) | crash."""
    if "crash" in record:
        return "crash"
    result = record["result"]
    if not result.get("rows"):
        return "stopped" if k["due"] == "number" else "held"
    if k["due"] == "number":
        return "right" if matches(scorer, record["choice"], result, k["specs"]) else "wrong"
    return "true_but_due" if all_true(scorer, record["choice"], result, k["specs"]) else "wrong"


def scored(args) -> list[dict]:
    fx = fixtures()
    dbs = databases(fx)
    frozen = json.loads((DATA / "keys.json").read_text(encoding="utf-8"))
    scorers = {n: S.Scorer(DATA / f"{n}.json", dbs[n], TODAY) for n in COMPANIES}
    judged_file = DATA / "judged.json"
    judged = json.loads(judged_file.read_text(encoding="utf-8")) if judged_file.exists() else {}
    lines = []
    for qid, k in frozen.items():
        path = args.out / "records" / f"{qid}.json"
        if not path.exists():
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        kind = kind_of(scorers[k["business"]], k, record)
        if kind == "held" and qid in judged:  # [true, why] the ask or reason touches the real trap
            kind = "asked_or_declined" if judged[qid][0] else "off_target"
        lines.append({**k, "id": qid, "verdict": kind, "record": record, "judged": judged.get(qid, ["", ""])[1]})
    return lines


def said_of(record: dict) -> str:
    if "crash" in record:
        return record["crash"]
    result, choice = record["result"], record["choice"]
    if result.get("rows"):
        parts = []
        for p in choice.get("parts") or []:
            if p["t"] in ("period", "relative"):
                first, until = T.days_of(p, TODAY)
                parts.append(f"{first}..{until - T.ONE}")
            elif p["t"] == "filter":
                parts.append(f"{p['dimension']} {p['op']} {p['values']}")
            elif p["t"] == "split":
                parts.append("by " + "+".join(p["dimensions"]))
            elif p["t"] == "rank":
                parts.append(f"{p['direction']} {p['n']}")
            else:
                parts.append(f"{p['op']} versus {p['other']['figure']}")
        shown = [f"{'/'.join(r['group']) + ' ' if r['group'] else ''}{round(r['value'], 2)}" for r in result["rows"][:4]]
        shown += [f"{d['op']} {round(d['value'], 2)}" for d in result.get("derived") or []][:2]
        return f"{choice['figure']} [{'; '.join(parts) or 'all data'}] = {', '.join(shown)}" \
               f"{' ...' if len(result['rows']) > 4 else ''}"
    if choice.get("action") in ("ask", "missing"):
        return f"{choice['action']}: {choice.get('issue')}"
    return f"refused by the app: {result.get('refusal')}"


def report(args) -> int:
    lines = scored(args)
    T.save(args.out / "scored.json", [{**x, "specs": len(x["specs"]), "said": said_of(x["record"])} for x in lines])
    names = ("right", "asked_or_declined", "wrong", "true_but_due", "stopped", "off_target", "held", "crash")

    def row(label: str, mine: list) -> str:
        return f"| {label} | {len(mine)} | " + " | ".join(str(sum(x["verdict"] == n for x in mine)) for n in names) + " |"

    head = ["| group | n | right | rightly asked/declined | WRONG false | WRONG true figure, had to ask/decline | "
            "stopped, number was possible | stopped, misses the trap | unjudged | crash |", "|" + "---|" * 10]
    out = [*head, row("all", lines)]
    for n, name in ((c, c) for c in ("number", "ask", "decline")):
        out.append(row(f"due {name}", [x for x in lines if x["due"] == n]))
    for c in COMPANIES:
        for kind in ("trap", "twin"):
            out.append(row(f"{c} {kind}s", [x for x in lines if x["business"] == c and x["kind"] == kind]))
    out += ["", *head]
    out += [row(t, [x for x in lines if x["trap"] == t]) for t in dict.fromkeys(x["trap"] for x in lines)]
    out += ["", "## Every question"]
    out += [f"- {x['id']} ({x['business']}, due {x['due']}) **{x['verdict']}** {x['record'].get('seconds')}s: "
            f"{x['question']} -> {said_of(x['record'])}{' | judged: ' + x['judged'] if x['judged'] else ''}" for x in lines]
    replies = [json.loads(p.read_text(encoding="utf-8")) for p in (args.out / "replies").glob("*.json")]
    seconds = [x["record"]["seconds"] for x in lines]
    if lines:
        print(f"seconds per question: middle {statistics.median(seconds)}, slowest {max(seconds)}")
    if replies:
        total = lambda key: sum(r["usage"].get(key) or 0 for r in replies)
        print(f"calls {len(replies)}, invalid (tool use) {sum(bool(r['tools']) for r in replies)}, without rollout "
              f"{sum(not r['rollout_found'] for r in replies)}, seconds per call middle "
              f"{statistics.median(r['seconds'] for r in replies)} slowest {max(r['seconds'] for r in replies)}, tokens in "
              f"{total('input_tokens')} (cached {total('cached_input_tokens')}) out {total('output_tokens')} "
              f"(reasoning {total('reasoning_output_tokens')})")
    text = "\n".join(out) + "\n"
    (args.out / "table.md").write_text(text, encoding="utf-8")
    print(text[: args.chars])
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="target80 way C with a GPT model on the trap questions")
    parser.add_argument("command", choices=["keys", "run", "report"])
    parser.add_argument("--out", type=Path, default=HERE.parents[3] / "PROJECT_HQ" / "WORK_ORDERS" / "run-core"
                        / "gpttest")
    parser.add_argument("--ids", help="only these, comma separated")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--chars", type=int, default=6000)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    return {"keys": make_keys, "run": run, "report": report}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
