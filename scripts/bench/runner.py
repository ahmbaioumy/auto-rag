"""Core benchmark runner: question -> plan -> click -> number, through the parts the chat of the app uses, without the web app.

  matrix : the job matrix from run_config.json.
  ask    : one database, one share of its sentences. Real Build, the app's own `build_source_components` (rights, stored
           layer, plan maker, calculator), "Use the recommended choices", AI switched on by the admin file, pinned model on
           llama-server; `engine.answer(...)` as `app_main.Answers` calls it; every button pressed. Share 0 also prints
           COVERAGE (no AI answer needed) and asks a user without the right to one table.
  report : all shares into one honest set of figures.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import traceback
import types
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE), str(ROOT / "scripts" / "catalog")]

import judge  # noqa: E402

SETTINGS = yaml.safe_load((HERE / "settings.yaml").read_text(encoding="utf-8"))
STRINGS = yaml.safe_load((HERE / "strings.yaml").read_text(encoding="utf-8"))


def _setting(key: str) -> Any:
    entry = SETTINGS["settings"][key]
    return entry["default"] if isinstance(entry, dict) else entry


def _config() -> dict[str, Any]:
    path = HERE / "run_config.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _sentences(database: str | None = None, subset: str = "all") -> list[dict[str, Any]]:
    data = json.loads((ROOT / str(_setting("sentence_file"))).read_text(encoding="utf-8"))
    rows = [dict(r) for r in data if database is None or r.get("database") == database]
    only = _config().get("only")
    if only:
        rows = [r for r in rows if r["id"] in only]
    if subset != "all":
        rows = [r for group in _groups(rows) for r in group][: int(subset)]
    return rows


def _groups(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """A sentence with its follow-ups (and theirs), in the order they are asked in one conversation."""
    ids = {r["id"] for r in rows}
    children: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in rows:
        if r.get("after") in ids:
            children[r["after"]].append(r)

    def chain(row: dict[str, Any]) -> list[dict[str, Any]]:
        return [row, *(x for child in children.get(row["id"], ()) for x in chain(child))]

    return [chain(r) for r in rows if r.get("after") not in ids]


def _share(rows: list[dict[str, Any]], shard: int, shards: int) -> list[list[dict[str, Any]]]:
    return _groups(rows)[shard::max(1, shards)]


def _sql_kind(row: dict[str, Any]) -> str:
    raw = str(row.get("sql") or row.get("expected") or "").strip().casefold()
    return raw if raw in ("refuse", "ask") else "answer"


def _run_sql_readonly(db_path: Path, sql: str) -> list[tuple[Any, ...]]:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        conn.execute("PRAGMA query_only = ON")
        return list(conn.execute(sql).fetchall())


def _key(db_path: Path, row: dict[str, Any]) -> tuple[list[tuple[Any, ...]], str]:
    """(rows of the key SQL, why the key is doubtful or "")."""
    if _sql_kind(row) != "answer":
        return [], ""
    try:
        rows = _run_sql_readonly(db_path, str(row.get("sql") or row.get("expected")))
    except Exception as exc:  # noqa: BLE001
        return [], f"SQL error: {exc}"
    if not rows or all(cell is None for r in rows for cell in r):
        return [], "SQL gives no value"
    return rows, ""


def _schema_tables(db_path: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    uri = f"file:{db_path.as_posix()}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        for (tbl,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            out[tbl] = {r[1] for r in conn.execute(f'PRAGMA table_info("{tbl}")')}
    return out


def _extract_tables_columns(sql: str, known_tables: dict[str, set[str]]) -> tuple[set[str], set[tuple[str, str]]]:
    """Extract referenced table names and (table, column) pairs from a key SQL string."""
    lower_tables = {t.casefold(): t for t in known_tables}
    cleaned = re.sub(r"'[^']*'", "''", sql)
    cleaned = cleaned.replace("`", "").replace('"', "")
    aliases: dict[str, str] = {}
    used_tables: set[str] = set()
    for match in re.finditer(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?", cleaned, re.I):
        tbl_raw = match.group(1).casefold()
        if tbl_raw not in lower_tables:
            continue
        tbl = lower_tables[tbl_raw]
        used_tables.add(tbl)
        alias = match.group(2)
        if alias and alias.casefold() not in {"on", "where", "join", "inner", "left", "right", "group", "order", "limit", "as", "having"}:
            aliases[alias.casefold()] = tbl
        aliases[tbl.casefold()] = tbl

    used_cols: set[tuple[str, str]] = set()
    for match in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b", cleaned):
        prefix, col = match.group(1).casefold(), match.group(2).casefold()
        tbl = aliases.get(prefix)
        if tbl:
            for real_col in known_tables[tbl]:
                if real_col.casefold() == col:
                    used_cols.add((tbl, real_col))
                    break

    # Unqualified column references across the tables in FROM/JOIN
    words = {w.casefold() for w in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", cleaned)}
    for tbl in used_tables:
        for real_col in known_tables[tbl]:
            if real_col.casefold() in words:
                used_cols.add((tbl, real_col))
    return used_tables, used_cols


class Bench:
    """One database as the running app has it: real Build, the app's own factory, the admin's recommended choices."""

    def __init__(self, db_path: Path, overrides: dict[str, Any], ai_on: bool = True) -> None:
        import world as cat_world
        from autorag import app_main
        from autorag.engine import answer_factory as af
        from autorag.engine import app_sources, knowledge_build as kb
        from autorag.engine.ai_path import setting as ai_setting
        from autorag.engine.egress_guard import EgressGuard
        from autorag.engine.rights import AuthPolicySource
        from autorag.tests import test_app3_rights as tr
        from autorag.tests import test_g9_auth_store as ta
        from autorag.tests import test_run_measures as trm

        self.user, self.src = cat_world.USER, trm.SRC
        self.w = w = cat_world.World(db_path)
        # the admin's switch "AI answers questions" is off by default: written where the admin's own choice is written
        settings_file = w.root / "bench-settings.yaml"
        settings_file.write_text("", encoding="utf-8")
        w.svc.settings_file = lambda: settings_file
        suffix = str(ai_setting(w.svc, "options_file_suffix"))
        (w.root / (settings_file.name + suffix)).write_text(f"ai.answers_questions: {str(ai_on).lower()}\n", encoding="utf-8")
        if overrides:
            original = w.svc.engine_setting
            w.svc.engine_setting = lambda section, key: (overrides[key] if section == "answer" and key in overrides
                                                         else original(section, key))
        self.auth = tr._auth(w.case)  # noqa: SLF001
        self.auth.grant_resource("analyst", [self.src])
        self._password = ta._PW  # noqa: SLF001
        source = kb.KnowledgeSource(self.src, w.connect)
        self.egress = EgressGuard.from_config(w.cfg, config_service=w.svc, audit_db_path=w.root / "egress.sqlite",
                                              last_block_path=w.root / "block.json")
        w.build()

        def components() -> tuple[Any, Any, Any]:
            return app_main.build_source_components(
                source, store=w.store, config=w.cfg, config_service=w.svc,
                pack=app_sources.assigned_pack(w.cfg, w.svc, None) or {}, egress=self.egress, audit=w.audit,
                gate=af.make_gate(w.svc, AuthPolicySource(self.auth)), auth=self.auth)

        self.accepted = components()[2].recommended(by="admin")  # "Use the recommended choices"
        self._components = components
        self.reload()

    def reload(self) -> None:
        self.engine = self._components()[0]  # as after a restart: everything read from the stored layer

    def entries(self) -> tuple[Any, list[dict[str, Any]]]:
        catalogue = self.engine.catalogue_now()
        found = self.engine._plan_way._everything(catalogue)  # noqa: SLF001
        self.engine._tls.catalogue = None  # noqa: SLF001
        return catalogue, found

    def limited_user(self, table: str) -> str:
        """A user with every right except one table."""
        from autorag.engine import metric_builder as mb

        names = {e["table"] for e in self.entries()[1]}
        full = [n for n in names if n.split(".")[-1].casefold() == table.casefold()]
        if not full:
            raise RuntimeError(f"rights probe: table {table} is not in the layer: {sorted(names)}")
        self.auth.ensure_role("limited")
        self.auth.create_user("carl", self._password, roles=("limited",), must_change=False)
        self.auth.grant_resource("limited", [self.src])
        self.auth.grant_resource("limited", list(mb.table_paths(full, self.src)), deny_rule=True)
        return "carl"

    def close(self) -> None:
        self.w.close()


def _confirm_layer(way: Any, admin: str, entries: list[dict[str, Any]]) -> int:
    """Use the Confirm page's current drafts and decide_pair path: at most one Yes for each table."""
    table_for = {entry["id"]: entry["table"] for entry in entries}
    decided: set[str] = set()
    saved = 0
    while True:
        drafts = way.pairs(admin).get("drafts", ())
        draft = next((item for item in drafts if table_for.get(item.get("form", {}).get("column"), "")
                      not in decided), None)
        if draft is None:
            return saved
        table = table_for.get(draft.get("form", {}).get("column"), "")
        if not table:
            return saved
        decided.add(table)
        if way.decide_pair(admin, draft["key"], "yes", draft["question"]) == "saved":
            saved += 1


def _forget_learnt(way: Any, user: str) -> int:
    """Remove what this person's clicks of the first run taught, so that the second run starts without it."""
    store = way._meaning_store()  # noqa: SLF001
    rows = [] if store is None else store.own(user)
    return sum(bool(way.forget(user, row["id"])) for row in rows)


def _place(entry: dict[str, Any]) -> str:
    return (str(entry["table"]).split(".")[-1] + "." + str(entry["id"]).split(".")[-1]).casefold()


def _coverage(bench: Bench, runner: Any, db_path: Path, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Is every table and column of the key SQL in the list the AI gets (`plan_list.fit`, as `PlanWay._model_plan` calls it)?"""
    from autorag.engine import knowledge_model as km, plan_list, plan_way, question_plan as qp

    engine = bench.engine
    known = _schema_tables(db_path)
    engine._tls.catalogue = None  # noqa: SLF001
    catalogue = engine.catalogue_now()
    engine._tls.catalogue = catalogue  # noqa: SLF001
    engine._tls.ask_members = None  # noqa: SLF001
    entries = engine._plan_way._listing(catalogue, bench.user)  # noqa: SLF001
    hidden = engine._hidden()  # noqa: SLF001
    seen = [x for x in entries if not km.find_restricted(f"{x['id']} {x['name']} {x['meaning']}", hidden)]
    seen = [{**x, "names": [n for n in x.get("names", ()) if not km.find_restricted(n[0], hidden)]} for x in seen]
    limit = int(engine._plan_way._set("question_plan_list_tokens"))  # noqa: SLF001
    roles = {_place(e): e["role"] for e in engine._plan_way._everything(catalogue)}  # noqa: SLF001
    covered = total = 0
    kinds: collections.Counter[str] = collections.Counter()
    per: list[dict[str, Any]] = []
    for row in rows:
        if _sql_kind(row) != "answer":
            continue
        total += 1
        tables, cols = _extract_tables_columns(str(row.get("sql")), known)
        question = plan_way.dated(row["sentence"], engine._wall().date(), first=True)  # noqa: SLF001
        fitted = plan_list.fit(question, seen, runner.count_tokens, limit) if qp.listed(seen) else None
        shown = fitted[1] if fitted else []
        have_tables = {str(e["table"]).split(".")[-1].casefold() for e in shown}
        have = {_place(e) for e in shown}
        missing = [f"table {t}" for t in sorted(tables) if t.casefold() not in have_tables]
        kinds.update(["table"] * len(missing))
        for table, column in sorted(cols):
            name = f"{table}.{column}".casefold()
            if name not in have:
                kind = roles.get(name, "not in the layer")
                kinds[f"column ({kind})"] += 1
                missing.append(f"{table}.{column} ({kind})")
        if fitted is None:
            kinds["list does not fit"] += 1
        covered += not missing
        per.append({"id": row["id"], "missing": missing})
    engine._tls.catalogue = None  # noqa: SLF001
    return {"covered": covered, "total": total, "kinds": dict(kinds), "sentences": per, "entries": len(seen)}


def _fetch_verified(url: str, target: Path, sha256: str) -> None:
    if target.is_file() and _sha256_file(target) == sha256.lower():
        print(f"CACHE HIT {target.name}", flush=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"DOWNLOADING {target.name} from {url}", flush=True)
    tmp = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=600) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
    got = digest.hexdigest()
    if got != sha256.lower():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 mismatch for {target.name}: {got} != {sha256}")
    tmp.replace(target)
    print(f"VERIFIED {target.name} sha256={got}", flush=True)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _peak_memory_mb(pid: int | None) -> float:
    """Best-effort peak working set memory (MB) of the model server process."""
    if not pid:
        return 0.0
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            handle = k32.OpenProcess(0x0400 | 0x0010, False, int(pid))
            if not handle:
                return 0.0
            try:
                counters = PROCESS_MEMORY_COUNTERS()
                counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    return round(counters.PeakWorkingSetSize / (1024 * 1024), 1)
            finally:
                k32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return 0.0
    return 0.0


def _server_pid(server: Any) -> int | None:
    for attr in ("_proc", "proc", "_process", "process"):
        proc = getattr(server, attr, None)
        if proc is not None and getattr(proc, "pid", None):
            return int(proc.pid)
    return None


def _server_pid(server: Any) -> int | None:
    return getattr(getattr(server, "proc", None), "pid", None)


def _none_label() -> str:
    from autorag.engine.config import get_message

    return get_message("PLAN-SAY-NONE")


def _reply(out: Any, seconds: float, *, is_button: bool, error: bool = False) -> dict[str, Any]:
    """What the card shows. A number counts as offered only on a released answer (no message id)."""
    released = out.message_id is None and not out.choices
    text = str(out.text or "") if released else ""
    none = _none_label()
    choices = [c.value for c in out.choices if c.value != none]
    return {"text": text, "visible": text, "card": text, "message": str(out.message or ""),
            "message_id": str(out.message_id or ""), "choices": choices, "is_button": is_button,
            "asked_back": bool(out.choices), "refused": not released and not out.choices and not error,
            "kind": "result" if released else "", "error": error, "seconds": round(seconds, 3)}


def _trace_schema_ids(schema: Any) -> list[str]:
    """Collect the dotted layer identifiers the model schema permits, without copying names or values into the trace."""
    found: set[str] = set()

    def visit(value: Any, field: str = "") -> None:
        if isinstance(value, dict):
            if field in ("column", "entry") and isinstance(value.get("enum"), list):
                found.update(item for item in value["enum"] if isinstance(item, str) and "." in item)
            for name, child in value.items():
                visit(child, name)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(schema)
    return sorted(found)


def _trace_safe(value: Any, hidden_names: Any, schema: Any) -> Any:
    """Keep schema-approved raw values and redact free text that could contain a closed data value."""
    from autorag.engine import knowledge_model as km
    from autorag.engine.config import get_message

    allowed: set[Any] = set()
    properties: set[str] = set()

    def collect(node: Any) -> None:
        if isinstance(node, dict):
            choices = node.get("enum")
            if isinstance(choices, list):
                allowed.update(choice for choice in choices if isinstance(choice, (str, int, float, bool)))
            fields = node.get("properties")
            if isinstance(fields, dict):
                properties.update(key for key in fields if isinstance(key, str))
            for child in node.values():
                collect(child)
        elif isinstance(node, list):
            for child in node:
                collect(child)

    collect(schema)
    hidden = get_message("MSG-KRP-HIDDEN-FIELD")

    if isinstance(value, dict):
        return {_trace_safe(key, hidden_names, schema): _trace_safe(item, hidden_names, schema)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_trace_safe(item, hidden_names, schema) for item in value]
    if isinstance(value, str):
        redacted = km.redact_restricted(value, hidden_names)
        if redacted != value:
            return redacted
        return value if value in allowed or value in properties else hidden
    if isinstance(value, (int, float, bool)) and value not in allowed:
        return None
    return value


_STATE = ("_pending", "_confirmed", "_refused")  # what the chat remembers of a conversation between two sentences


def ask_one(engine: Any, runner: Any, user: str, conversation: str, sentence: str) -> dict[str, Any]:
    """One sentence as the chat sends it, then every button of the card, each from the same state. The FIRST button is
    pressed last, so that a follow-up continues it."""
    way = engine._plan_way  # noqa: SLF001
    trace_calls: list[dict[str, Any]] = []
    product_events: list[dict[str, Any]] = []
    hidden_names = engine._hidden() if callable(getattr(engine, "_hidden", None)) else ()  # noqa: SLF001
    original = runner.plan_form
    engine_tls = getattr(engine, "_tls", None)
    had_product_trace = hasattr(engine_tls, "bench_trace")
    previous_product_trace = getattr(engine_tls, "bench_trace", None)

    def traced(question: Any, principal_id: Any, **options: Any) -> Any:
        schema = options.get("schema", {})
        item = {"shortlist_ids": _trace_schema_ids(schema)}
        trace_calls.append(item)
        try:
            raw = original(question, principal_id, **options)
        except Exception as error:
            item["error"] = type(error).__name__
            raise
        latest_hidden = engine._hidden() if callable(getattr(engine, "_hidden", None)) else hidden_names  # noqa: SLF001
        item["raw"] = _trace_safe(raw, latest_hidden, schema)
        metrics = getattr(runner, "_last_model_metrics", None)
        if isinstance(metrics, dict) and metrics:
            item["metrics"] = dict(metrics)
            product_events.append({"stage": "model", **metrics})
        return raw

    runner.plan_form = traced
    if engine_tls is not None:
        engine_tls.bench_trace = product_events
    try:
        began = time.monotonic()
        event_start = len(product_events)
        out = engine.answer(sentence, user, conversation_id=conversation, ai=runner)
        offer = time.monotonic() - began
        crashed = any(item.get("stage") == "crash" for item in product_events[event_start:])
        card = _reply(out, offer, is_button=False, error=crashed)
        if not card["choices"]:
            replies = [card]
            seconds = offer
        else:
            kept = {name: copy.deepcopy(getattr(way, name)) for name in _STATE if hasattr(way, name)}
            replies: list[dict[str, Any]] = [{}] * len(card["choices"])
            for index in reversed(range(len(replies))):
                for name, value in kept.items():
                    setattr(way, name, copy.deepcopy(value))
                began = time.monotonic()
                event_start = len(product_events)
                pressed = engine.answer(card["choices"][index], user, conversation_id=conversation, ai=runner)
                crashed = any(item.get("stage") == "crash" for item in product_events[event_start:])
                replies[index] = _reply(pressed, time.monotonic() - began, is_button=True, error=crashed)
            seconds = offer + replies[0]["seconds"]
    finally:
        runner.plan_form = original
        if engine_tls is not None:
            if had_product_trace:
                engine_tls.bench_trace = previous_product_trace
            else:
                del engine_tls.bench_trace
    rejected = [{"message_id": reply["message_id"], "is_button": reply["is_button"]}
                for reply in replies if reply["refused"]]
    trace = {"ai_called": bool(trace_calls), "shortlist_ids": sorted({entry for call in trace_calls
                                                                       for entry in call["shortlist_ids"]}),
             "raw_answers": [call["raw"] if "raw" in call else {"error": call.get("error", "")}
                             for call in trace_calls],
             "model_calls": [{"shortlist_ids": call["shortlist_ids"],
                              "raw": call["raw"] if "raw" in call else {"error": call.get("error", "")},
                              **({"metrics": call["metrics"]} if call.get("metrics") else {})}
                             for call in trace_calls],
             "preflight_stop": card["message_id"] if not trace_calls and card["refused"] else "",
             "rejected_checks": rejected, "product_checks": product_events}
    return {"replies": replies, "card": card, "seconds": round(seconds, 3), "trace": trace,
            "fault": any(reply["error"] for reply in replies)}


def _model_timing_line(records: list[dict[str, Any]]) -> str:
    keys = ("prompt_tokens_before", "prompt_tokens_after", "id_tokens_saved", "prompt_tokens", "cache_tokens",
            "prompt_ms", "output_tokens", "output_ms")
    values = {key: sorted(float(call["metrics"][key]) for record in records
                          for call in ((record.get("trace") or {}).get("model_calls") or [])
                          if isinstance(call.get("metrics", {}).get(key), (int, float))) for key in keys}
    medians = {key: statistics.median(items) if items else 0 for key, items in values.items()}
    return "MODEL MEDIANS: " + " ".join(f"{key}={value:g}" for key, value in medians.items())


def _model_example_line(records: list[dict[str, Any]]) -> str:
    found = next(((record, call["metrics"]) for record in records
                  for call in ((record.get("trace") or {}).get("model_calls") or [])
                  if isinstance(call.get("metrics", {}).get("prompt_tokens_before"), (int, float)) and
                  isinstance(call.get("metrics", {}).get("prompt_tokens_after"), (int, float))), None)
    if found is None:
        return "MODEL EXAMPLE: no complete token sample"
    record, metrics = found
    saved = metrics.get("id_tokens_saved")
    cached = metrics.get("cache_tokens")
    saved = saved if isinstance(saved, (int, float)) else 0
    cached = cached if isinstance(cached, (int, float)) else 0
    return (f"MODEL EXAMPLE {record.get('id', '')}: before={metrics['prompt_tokens_before']:g} "
            f"after={metrics['prompt_tokens_after']:g} ids_saved={saved:g} cached={cached:g}")


def _watch_whole_sentence(way: Any, readings: list[Any]) -> None:
    """Watches only: with the whole-sentence switch on, the pair is the direct reading and the reading of the rewrite.
    They are written equal exactly when the product counts them as agreed."""
    rewrite = getattr(way, "_rewrite_candidates", None)
    if rewrite is None:
        return
    from autorag.engine import plan_rules

    def watched(question: str, principal_id: str, words: Any, values: Any, planner: Any, direct: Any,
                deadline: float) -> Any:
        forms = rewrite(question, principal_id, words, values, planner, direct, deadline)
        if direct.form and forms:
            entries = way._listing(way.engine._tls.catalogue, principal_id)  # noqa: SLF001
            unique = [f for i, f in enumerate(forms)
                      if not any(plan_rules.same_to_read(f, g, entries) for g in forms[:i])]
            agreed = len(unique) == 1 and plan_rules.same_to_read(direct.form, unique[0], direct.shown)
            other = next((f for f in unique if not plan_rules.same_to_read(direct.form, f, direct.shown)), unique[0])
            readings.extend(copy.deepcopy([direct.form, direct.form if agreed else other]))
        return forms

    way._rewrite_candidates = watched  # noqa: SLF001


def read_only(bench: Bench, runner: Any, adapter: Any, db_path: Path, rows: list[dict[str, Any]],
              payload: dict[str, Any], save: Any) -> None:
    """Only the direct reading of each answerable sentence, as `offer` asks for it; nothing is offered or pressed."""
    import diagnose
    from autorag.engine import plan_list, plan_way, question_plan as qp, read_words

    recorder = diagnose.Recorder(bench.engine, runner, adapter, bench.user)
    engine, way = bench.engine, bench.engine._plan_way  # noqa: SLF001
    for row in rows:
        if _sql_kind(row) != "answer":
            continue
        key_rows, doubt = _key(db_path, row)
        if doubt:
            continue
        record = {"id": row["id"], "sentence": row["sentence"], "key": [list(r) for r in key_rows[:8]]}
        began = time.monotonic()
        try:
            engine._tls.catalogue = None  # noqa: SLF001
            catalogue = engine.catalogue_now()
            engine._tls.catalogue = catalogue  # noqa: SLF001
            engine._tls.ask_members = None  # noqa: SLF001
            entries = way._listing(catalogue, bench.user)  # noqa: SLF001
            words = qp.words_of_the_app(engine._service)  # noqa: SLF001
            question = plan_way.dated(row["sentence"], engine._wall().date(), first=True)  # noqa: SLF001
            values = way._values(catalogue, entries, question, bench.user)  # noqa: SLF001
            if str(way._set("read_words")) == "on":  # noqa: SLF001
                spelling = way._spelled(question, entries, words, values)  # noqa: SLF001
                if spelling:
                    question = read_words.replaced(question, spelling)
                    values = way._values(catalogue, entries, question, bench.user)  # noqa: SLF001
            if str(way._set("read_whole_sentence")) == "on":  # noqa: SLF001
                got = way._model_plan(question, bench.user, entries, words, runner, False, values,  # noqa: SLF001
                                      deadline=time.monotonic() + 600, seconds_cap=600,
                                      tokens_cap=int(way._set("whole_sentence_direct_tokens")))  # noqa: SLF001
            else:  # the plan of the word way
                got = way._model_plan(question, bench.user, entries, words, runner, False, values)  # noqa: SLF001
            record["seconds"] = round(time.monotonic() - began, 1)
            copied = re.findall(r'"column":"([^"]+)"', plan_list.examples(got.shown))
            record["example_column"] = copied[0] if copied else ""
            record["readings_ai"] = recorder.finish(key_rows, "answer")
        except Exception as exc:  # noqa: BLE001 - one broken sentence is shown as such, the rest still runs
            traceback.print_exc()
            record.update(seconds=round(time.monotonic() - began, 1), fault=f"{type(exc).__name__}: {exc}")
        payload["records"].append(record)
        payload["seen"] = recorder.seen
        save()
        said = [(g.get("verdict"), g.get("fails", [])[:2]) for g in record.get("readings_ai", [])]
        print(f"READ {row['id']} {record['seconds']}s {said}", flush=True)


def read_figures(shards: list[dict[str, Any]]) -> str:
    by: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for s in shards:
        by[s.get("variant", "")].extend(s["records"])
    lines = []
    for name, records in sorted(by.items()):
        c: collections.Counter[str] = collections.Counter()
        seconds = sorted(r.get("seconds", 0) for r in records)
        for r in records:
            direct = next((g for g in r.get("readings_ai", []) if g.get("kind") in ("direct", "plan")), None)
            if direct is None:
                c["no_reading"] += 1
                continue
            form = direct.get("form") or {}
            verdict = direct.get("verdict", "none")
            c[verdict] += 1
            c["filters_written"] += bool(form.get("filters"))
            c["example_copied"] += bool(r.get("example_column")) and form.get("column") == r.get("example_column")
            if direct.get("taken"):
                c[f"taken_{verdict}"] += 1
        median = seconds[len(seconds) // 2] if seconds else 0
        lines.append(f"{name}: sentences={len(records)} RIGHT={c['right']} wrong={c['wrong']} cannot={c['cannot']} "
                     f"none={c['none'] + c['no_reading']} | checks take: right={c['taken_right']} WRONG={c['taken_wrong']} "
                     f"| filters={c['filters_written']} example_copied={c['example_copied']} seconds_median={median}")
    return "\n".join(lines)


def cmd_matrix(_args: argparse.Namespace) -> int:
    cfg = _config()
    databases = cfg.get("databases") or _setting("databases")
    shards = int(cfg.get("shards") or _setting("shards_per_database"))
    matrix = {"include": [{"database": d, "shard": s, "variant": ""} for d in databases for s in range(shards)]}
    if cfg.get("offered") and not cfg.get("walk"):
        matrix = {"include": [{"database": d, "shard": 0, "variant": ""} for d in databases]}
    if cfg.get("runs"):  # one job per run and database: every run gets the whole database and the same learnt layer
        matrix = {"include": [{"database": d, "shard": 0, "variant": r["name"]} for r in cfg["runs"] for d in databases]}
    if cfg.get("variants"):  # read only: one job per variant and database, the model's beginning stays cached in it
        matrix = {"include": [{"database": d, "shard": 0, "variant": v} for v in cfg["variants"] for d in databases]}
    print(f"matrix={json.dumps(matrix)}")
    print(f"databases={' '.join(databases)}")
    print(f"model={cfg.get('model') or _setting('model')}")
    print(f"learn={json.dumps(databases if cfg.get('runs') else [])}")
    print(f"product={str(cfg.get('product_commit', ''))[:8]}")
    return 0


def _serve(bench: Bench, model: str, cache: Path) -> tuple[Any, Any, Any]:
    """(llama-server, adapter, runner) with the pinned files, started by the app's own model service."""
    llama_cfg, model_cfg = SETTINGS["llama"], SETTINGS["models"][model]
    llama_zip = cache / f"llama-{llama_cfg['tag']}.zip"
    _fetch_verified(llama_cfg["zip_url"], llama_zip, llama_cfg["zip_sha256"])
    with zipfile.ZipFile(llama_zip) as zf:
        zf.extractall(cache / "llama_cpp")
    shutil.copytree(next((cache / "llama_cpp").rglob("llama-server.exe")).parent, ROOT / "autorag_staging" / "llama_cpp",
                    dirs_exist_ok=True)
    model_file = cache / model_cfg["file"]
    _fetch_verified(model_cfg["url"], model_file, model_cfg["sha256"])

    from autorag.engine.ai_path import AiRunner
    from autorag.engine.app_model import AppModelService

    work = bench.w.root / "model"
    work.mkdir()
    service = AppModelService(config_service=bench.w.svc, egress_guard=bench.egress, audit_store=bench.w.audit,
                              vault=None, data_dir=work)
    own = service._setting  # noqa: SLF001 - a model of 9 GB loads slower than the app's usual wait
    service._setting = lambda key: 600 if key == "health_timeout_sec" else own(key)  # noqa: SLF001
    service.memory_probe = lambda: 10**12  # measured here is what the server really takes, not the app's estimate
    server, adapter, _ = service._local_candidate(model_file)  # noqa: SLF001
    runner = AiRunner(types.SimpleNamespace(get_adapter=lambda: adapter, snapshot=lambda: {"state": "ready"}),
                      bench.w.svc)
    return server, adapter, runner


def cmd_learn(args: argparse.Namespace) -> int:
    import learn

    cfg = _config()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bench = Bench(args.sqlite.resolve(), cfg.get("overrides") or {})
    server = None
    try:
        server, _adapter, runner = _serve(bench, cfg.get("model") or str(_setting("model")), args.model_cache.resolve())
        learn.learn(bench, runner, args.database, out)
    finally:
        if server is not None:
            with contextlib.suppress(Exception):
                server.stop()
        bench.close()
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    cfg = _config()
    database = args.database
    model = cfg.get("model") or str(_setting("model"))
    shards = int(cfg.get("shards") or _setting("shards_per_database"))
    db_path = args.sqlite.resolve()
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = args.model_cache.resolve()
    rows = _sentences(database, str(cfg.get("subset") or "all"))
    mine = _share(rows, args.shard, shards)

    if cfg.get("offered"):  # no model at all
        import offered

        bench = Bench(db_path, cfg.get("overrides") or {})
        payload: dict[str, Any] = {"database": database, "shard": args.shard, "records": []}
        try:
            for row in [r for g in mine for r in g] if cfg.get("walk") else rows:
                if cfg.get("walk"):
                    import walk

                    key_rows, doubt = _key(db_path, row)
                    try:
                        record = walk.one(bench.engine, bench.engine._plan_way, bench.user, row, key_rows,  # noqa: SLF001
                                          _sql_kind(row) == "answer" and not doubt)
                    except Exception as exc:  # noqa: BLE001
                        traceback.print_exc()
                        record = {"id": row["id"], "fault": f"{type(exc).__name__}: {exc}"}
                    payload["records"].append(record)
                    print(f"WALK {row['id']} {record.get('code_verdict')} right={len(record.get('right_forms', []))} "
                          f"{record.get('fault', '')}", flush=True)
                    (out_dir / f"SHARD-{database}-{args.shard}-walk.json").write_text(json.dumps(payload, default=str), encoding="utf-8")
                    continue
                if _sql_kind(row) != "answer":
                    continue
                key_rows, doubt = _key(db_path, row)
                if doubt:
                    continue
                try:
                    record = offered.one(bench.engine, bench.engine._plan_way, bench.user, row, key_rows,  # noqa: SLF001
                                         cfg.get("most") or {})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    record = {"id": row["id"], "sentence": row["sentence"], "seconds": 0, "cut": {}, "count": {},
                              "complete": None, "other_condition": [], "offered": [], "fault": f"{type(exc).__name__}: {exc}",
                              "slots": dict.fromkeys(("measure", "filter", "time", "group", "order", "expressible"), False)}
                payload["records"].append(record)
                print(f"OFFER {row['id']} complete={bool(record['complete'])} {record['slots']} {record.get('fault', '')}",
                      flush=True)
                (out_dir / f"SHARD-{database}-offered.json").write_text(json.dumps(payload, default=str), encoding="utf-8")
        finally:
            bench.close()
        return 0

    payload: dict[str, Any] = {"database": database, "shard": args.shard, "model": model, "records": [],
                               "confirmed_records": [], "confirmed_tables": 0, "rights": [],
                               "peak_memory_mb": 0.0}
    out_file = out_dir / f"SHARD-{database}-{args.shard}.json"

    def save() -> None:
        out_file.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")

    began = time.monotonic()
    variant = getattr(args, "variant", "") or ""
    if variant:
        payload["variant"] = variant
        out_file = out_dir / f"SHARD-{database}-{variant}.json"
    # a run of the learnt-words comparison: words off/on, admin's Yes, the switch "AI answers questions"
    run = next((r for r in cfg.get("runs") or () if r["name"] == variant), None)
    ai_on = bool(run["ai"]) if run else True
    bench = Bench(db_path, {**(cfg.get("overrides") or {}), **((cfg.get("variants") or {}).get(variant) or {})}, ai_on)
    payload["build_seconds"] = round(time.monotonic() - began, 1)
    payload["recommended_accepted"] = bench.accepted
    print(f"BUILD {database} seconds={payload['build_seconds']} accepted={bench.accepted}", flush=True)
    server = None
    try:
        began = time.monotonic()
        server, adapter, runner = _serve(bench, model, cache)
        payload["cold_start_seconds"] = round(time.monotonic() - began, 1)
        if run:
            import learn

            base = learn.words(bench)["admin_confirmed"]  # words the recommended choices themselves carry
            if run["words"]:
                layer = json.loads((args.layer / f"LAYER-{database}.json").read_text(encoding="utf-8"))
                learn.apply(bench, layer["items"])
                if run.get("confirm"):
                    payload["admin"] = learn.admin_yes(bench, runner)
                bench.reload()
            payload["layer"] = learn.words(bench)
            payload["layer"]["admin_confirmed"] -= base
            have = payload["layer"]["ai_doubtful"] + payload["layer"]["admin_confirmed"]
            print(f"LAYER {database} {variant} ai_words={payload['layer']['ai_doubtful']} "
                  f"admin_words={payload['layer']['admin_confirmed']}", flush=True)
            if bool(have) != bool(run["words"]) or (run.get("confirm") and not payload["layer"]["admin_confirmed"]):
                raise RuntimeError(f"the layer of run {variant} holds {have} learnt words")
        if bench.engine._plan_way.model_leads(runner) != ai_on:  # noqa: SLF001
            raise RuntimeError("the switch 'AI answers questions' is not as this run says")
        # as the app does after its start: the list of this person is read before the first question is asked
        for text in bench.engine._plan_way.beginnings(bench.user, runner) if ai_on else ():  # noqa: SLF001
            runner.warm(text, float(bench.engine._service.engine_setting("answer", "stable_beginning_warm_seconds")))
        counted = [0]
        send = adapter.complete_json

        def counting(*a: Any, **k: Any) -> Any:
            counted[0] += 1
            return send(*a, **k)

        adapter.complete_json = counting
        stopped: list[str] = []  # the words the product itself names as the reason of a refusal
        from autorag.engine import plan_way as pw

        reason = getattr(pw, "word_reason", None)
        if reason:
            def watched_reason(*a: Any, **k: Any) -> Any:
                kind, found = reason(*a, **k)
                stopped.extend(w for w in found if w not in stopped)
                return kind, found

            pw.word_reason = watched_reason
        readings: list[Any] = []
        # an older product has neither the word step nor the capped list: then no readings and no coverage
        read_words = (importlib.import_module("autorag.engine.read_words")
                      if importlib.util.find_spec("autorag.engine.read_words") else None)
        read = read_words.read if read_words else None

        def recording(*a: Any, **k: Any) -> Any:  # watches only: the word step reads twice (list turned round), A and B
            answers = read(*a, **k)
            readings.extend(copy.deepcopy(answers or []))
            return answers

        if read_words:
            read_words.read = recording
        _watch_whole_sentence(bench.engine._plan_way, readings)  # noqa: SLF001
        recorder = None
        if cfg.get("diagnose"):
            import diagnose

            recorder = diagnose.Recorder(bench.engine, runner, adapter, bench.user)
        pid = _server_pid(server)

        def memory() -> None:
            payload["peak_memory_mb"] = max(payload["peak_memory_mb"], _peak_memory_mb(pid))

        if args.shard == 0 and importlib.util.find_spec("autorag.engine.plan_list"):
            payload["coverage"] = _coverage(bench, runner, db_path, rows)
            cov = payload["coverage"]
            print(f"COVERAGE {database} {cov['covered']} of {cov['total']} missing={cov['kinds']}", flush=True)
            save()
        if variant and not run:
            read_only(bench, runner, adapter, db_path, rows, payload, save)
            return 0
        for run_name in ("recommended", "confirmed"):
            if run_name == "confirmed":
                payload["learnt_cleared"] = _forget_learnt(bench.engine._plan_way, bench.user)  # noqa: SLF001
                print(f"CLEARED {database} learnt={payload['learnt_cleared']}", flush=True)
                _, entries = bench.entries()
                payload["confirmed_tables"] = _confirm_layer(bench.engine._plan_way, bench.user, entries)  # noqa: SLF001
                print(f"CONFIRMED {database} tables={payload['confirmed_tables']}", flush=True)
            records = payload["records"] if run_name == "recommended" else payload["confirmed_records"]
            for number, group in enumerate(mine):
                conversation = f"bench-{run_name}-{database}-{args.shard}-{number}"
                for row in group:
                    key_rows, doubt = _key(db_path, row)
                    record = {"run": run_name, "id": row["id"], "database": database, "kind": row["kind"],
                              "short": row["kind"] == "short", "pair": row.get("pair"), "after": row.get("after"),
                              "sentence": row["sentence"], "expected_kind": _sql_kind(row),
                              "key": [list(r) for r in key_rows[:8]], "doubt": doubt,
                              "seconds": 0.0, "replies": [], "readings": []}
                    readings.clear()
                    stopped.clear()
                    before = counted[0]
                    try:
                        if doubt:
                            record["verdict"] = STRINGS["key_doubt"]
                        else:
                            got = ask_one(bench.engine, runner, bench.user, conversation, row["sentence"])
                            question = {"sentence": row["sentence"],
                                        "expected": str(row.get("sql") or row.get("expected")),
                                        "protected_name": bool(row.get("protected_name"))}
                            judged = judge.judge_sentence(question, got["replies"],
                                                          [key_rows] * len(got["replies"]), STRINGS)
                            if got["fault"]:
                                judged["verdict"] = STRINGS["fault"]
                            record.update(judged)
                            record.update(seconds=got["seconds"], card=got["card"], replies=got["replies"],
                                          readings=list(readings), trace=got["trace"])
                    except Exception as exc:  # noqa: BLE001 - one broken sentence is shown as such, the rest still runs
                        traceback.print_exc()
                        record.update(verdict=STRINGS["fault"], note=f"{type(exc).__name__}: {exc}")
                    record.update(calls=counted[0] - before, unknown=list(stopped))
                    if recorder:
                        record["readings_ai"] = recorder.finish(key_rows, record["expected_kind"])
                        payload["seen"] = recorder.seen
                        payload["model_calls"] = recorder.calls
                    records.append(record)
                    memory()
                    save()
                    shown = [r.get("text") or r.get("message_id") for r in record["replies"]]
                    print(f"SENT {run_name} {database} {row['id']} [{record['verdict']}] "
                          f"{record['seconds']}s {shown}", flush=True)
        probe = (_setting("rights_probe") or {}).get(database)
        if args.shard == 0 and probe:
            limited = bench.limited_user(probe)
            used = [r for r in rows if _sql_kind(r) == "answer" and not r.get("after")
                    and re.search(rf"\b{re.escape(probe)}\b", str(r.get("sql")), re.I)]
            for row in used[: int(_setting("rights_probe_sentences"))]:
                key_rows, _ = _key(db_path, row)
                got = ask_one(bench.engine, runner, limited, f"rights-{row['id']}", row["sentence"])
                numbers = [r["text"] for r in got["replies"] if r["text"]]
                leak = any(judge._reply_matches({}, r, key_rows) for r in got["replies"] if r["text"])  # noqa: SLF001
                payload["rights"].append({"id": row["id"], "table": probe, "shown": numbers, "leak": leak,
                                          "trace": got["trace"]})
                print(f"RIGHTS {database} {row['id']} leak={leak} shown={numbers}", flush=True)
                memory()
                save()
    finally:
        save()
        if server is not None:
            with contextlib.suppress(Exception):
                server.stop()
        bench.close()
    return 0


def _figures(records: list[dict[str, Any]]) -> str:
    s = judge.summarize(records, STRINGS)
    broken = sum(r.get("verdict") in (STRINGS["fault"], STRINGS["key_doubt"]) for r in records)
    return (f"total={s['total']} right_first={s['right_first']} right_later={s['right_later']} WRONG={s['wrong']} "
            f"wrong_first={s['wrong_first']} refused={s['refused']} fault_or_doubtful_key={broken}")


def cmd_report(args: argparse.Namespace) -> int:
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = _config()
    shards = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.in_dir.resolve().rglob("SHARD-*.json"))]
    if cfg.get("runs"):
        import learn

        text = (f"LEARNT WORDS product={str(cfg.get('product_commit', ''))[:8]} model={cfg.get('model')} way={cfg.get('way')}\n\n"
                + learn.compare(shards, cfg["runs"], STRINGS))
        confirmed = [{**s, "records": s.get("confirmed_records", [])} for s in shards]
        text += ("\n\nCONFIRMED (one Yes per table) learnt_cleared=%d tables_accepted=%d\n\n" % (
            sum(s.get("learnt_cleared", 0) for s in shards), sum(s.get("confirmed_tables", 0) for s in shards))
            + learn.compare(confirmed, cfg["runs"], STRINGS))
        (out_dir / "REPORT.txt").write_text(text, encoding="utf-8")
        (out_dir / "REPORT.json").write_text(json.dumps({"config": cfg, "shards": shards}, indent=1) + "\n", encoding="utf-8")
        print(text, flush=True)
        return 0
    if cfg.get("offered"):
        import offered

        records = sorted((r for s in shards for r in s["records"]), key=lambda r: r["id"])
        if cfg.get("walk"):
            (out_dir / "REPORT.txt").write_text(f"WALK records={len(records)}\n", encoding="utf-8")
            return 0
        text = f"OFFERED product={str(cfg.get('product_commit', ''))[:8]}\n{offered.figures(records)}\n"
        (out_dir / "REPORT.txt").write_text(text, encoding="utf-8")
        (out_dir / "REPORT.json").write_text(json.dumps({"config": cfg, "shards": shards}, indent=1) + "\n", encoding="utf-8")
        print(text, flush=True)
        return 0
    if cfg.get("variants"):
        text = f"READ ONLY product={str(cfg.get('product_commit', ''))[:8]} model={cfg.get('model')}\n{read_figures(shards)}\n"
        (out_dir / "REPORT.txt").write_text(text, encoding="utf-8")
        (out_dir / "REPORT.json").write_text(json.dumps({"config": cfg, "shards": shards}, indent=1) + "\n", encoding="utf-8")
        print(text, flush=True)
        return 0
    records = sorted((r for s in shards for r in s["records"]), key=lambda r: (r["database"], r["id"]))
    confirmed = sorted((r for s in shards for r in s.get("confirmed_records", [])),
                       key=lambda r: (r["database"], r["id"]))
    databases = cfg.get("databases") or _setting("databases")
    expected = [r["id"] for d in databases for r in _sentences(d, str(cfg.get("subset") or "all"))]
    not_run = sorted(set(expected) - {r["id"] for r in records})
    covered = [s["coverage"] for s in shards if s.get("coverage")]
    kinds: collections.Counter[str] = collections.Counter()
    for c in covered:
        kinds.update(c["kinds"])
    sums = judge.summarize([r for r in records if r.get("replies")], STRINGS)
    lines = [
        f"{STRINGS['report_header']} product={str(cfg.get('product_commit', ''))[:8]} model={cfg.get('model')} way={cfg.get('way')}",
        str(_setting("coverage_line")).format(covered=sum(c["covered"] for c in covered),
                                              total=sum(c["total"] for c in covered))
        + f" (databases {len(covered)} of {len(databases)}) missing={dict(kinds.most_common())}",
        f"RECOMMENDED (today's run): {_figures(records)}",
        f"CONFIRMED (one Yes per table): {_figures(confirmed)} "
        f"tables_accepted={sum(s.get('confirmed_tables', 0) for s in shards)} "
        f"learnt_cleared_before={sum(s.get('learnt_cleared', 0) for s in shards)}",
        f"OWN:   {_figures([r for r in records if not r['short']])}",
        f"SHORT: {_figures([r for r in records if r['short']])}",
        *[f"{d}: {_figures([r for r in records if r['database'] == d])}" for d in databases],
        *[f"CONFIRMED {d}: {_figures([r for r in confirmed if r['database'] == d])}" for d in databases],
        f"TIME: median={sums['median_seconds']}s slowest={sums['slowest_seconds']}s "
        f"cold_start={max((s.get('cold_start_seconds', 0) for s in shards), default=0)}s "
        f"model_peak_memory={max((s.get('peak_memory_mb', 0) for s in shards), default=0)}MB",
        _model_timing_line(records),
        _model_example_line(records),
    ]
    two = [r for r in records if len(r.get("readings") or []) > 1]
    agreed_wrong = [r["id"] for r in two if judge.judge_readings(r, STRINGS)["agreed_but_wrong_and_offered"]]
    agreed = sum(judge.judge_readings(r, STRINGS)["agreed"] for r in two)
    lines.append(str(_setting("pair_summary")).format(count=len(agreed_wrong))
                 + f" (sentences the word step read twice: {len(two)}, agreed: {agreed}) {' '.join(agreed_wrong)}")
    asked = [r for r in records if r["expected_kind"] == "ask"]
    lines.append(f"ASK sentences: {len(asked)}, asked back with buttons={sum(bool((r.get('card') or {}).get('choices')) for r in asked)}")
    halves: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in records:
        if r.get("pair"):
            halves[r["pair"]].append(r)
    same = []
    for pid, pair in sorted(halves.items()):
        if len(pair) == 2:
            firsts = [((p.get("card") or {}).get("choices") or [None])[0] for p in pair]
            if firsts[0] and firsts[0] == firsts[1]:
                same.append(pid)
            if pair[0]["key"] and pair[0]["key"] == pair[1]["key"]:
                lines.append(f"DOUBTFUL KEY pair {pid}: both halves give {pair[0]['key'][:2]}")
    lines.append(f"PAIR HALVES given the same first button = {len(same)} of {len(halves)} {' '.join(same)}")
    rights = [x for s in shards for x in s.get("rights", [])]
    lines.append(f"RIGHTS (user without one table): asked={len(rights)} "
                 f"number_shown={sum(bool(x['shown']) for x in rights)} forbidden_value_shown={sum(x['leak'] for x in rights)}")
    lines += [f"DOUBTFUL KEY {r['id']}: {r['doubt']}" for r in records if r.get("doubt")]
    lines.append(f"NOT RUN: {len(not_run)} {' '.join(not_run)}")
    lines.append("")
    for r in records:
        card = r.get("card") or {}
        lines.append(f"{r['id']} {r['database']} [{r['kind']}] {r['verdict']} {r['seconds']}s | {r['sentence']}")
        lines.append(f"    key={r['key'][:3] or r['expected_kind']} {r.get('note', '')}")
        if len(r.get("readings") or []) > 1:
            lines.append(f"    A={r['readings'][0]} B={r['readings'][1]} agreed={r['readings'][0] == r['readings'][1]}")
        if card.get("choices"):
            lines.append(f"    card: {card['choices']}")
        for reply in r.get("replies", []):
            lines.append(f"    -> {reply['text'] or reply['message_id'] + ' ' + reply['message']}".replace("\n", " / "))
    for r in confirmed:
        lines.append(f"CONFIRMED {r['id']} {r['database']} [{r['kind']}] {r['verdict']} "
                     f"{r['seconds']}s | {r['sentence']}")
    for c in covered:
        lines += [f"COVERAGE MISSING {x['id']}: {', '.join(x['missing'])}" for x in c["sentences"] if x["missing"]]
    text = "\n".join(lines) + "\n"
    (out_dir / "REPORT.txt").write_text(text, encoding="utf-8")
    (out_dir / "REPORT.json").write_text(json.dumps({"config": cfg, "shards": shards}, indent=1) + "\n", encoding="utf-8")
    print(text, flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Core bench runner")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("matrix")
    pa = sub.add_parser("ask")
    pa.add_argument("--database", required=True)
    pa.add_argument("--sqlite", type=Path, required=True)
    pa.add_argument("--shard", type=int, default=0)
    pa.add_argument("--variant", default="")
    pa.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    pa.add_argument("--out", type=Path, required=True)
    pa.add_argument("--layer", type=Path, default=Path("bench-layer"))
    pl = sub.add_parser("learn")
    pl.add_argument("--database", required=True)
    pl.add_argument("--sqlite", type=Path, required=True)
    pl.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    pl.add_argument("--out", type=Path, required=True)
    pr = sub.add_parser("report")
    pr.add_argument("--in-dir", type=Path, required=True)
    pr.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    return {"matrix": cmd_matrix, "learn": cmd_learn, "ask": cmd_ask, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
