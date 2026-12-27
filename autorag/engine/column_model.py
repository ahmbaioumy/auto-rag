"""person6: at Build the local model reads one table's name, its column names, types and a few SHAPES of values (letters and
digits replaced: never a value) and says per column what it is about. It may CLOSE a column the rules left open, never open one.
Without a provider nothing happens. Kept in one small file (names and answers, never a value): the columns it closed (an update
while the model is not answering opens nothing), its answers by question (asked once), what the admin said about the columns it
could not tell, and whether the last scan was judged with the model or by the rules alone."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError

ONE_PERSON, GROUP, THING, UNSURE = "one_person", "shared_group", "thing", "unsure"
CLOSED, DOUBTED = "model_person", "model_unsure"  # what `ColumnInfo.person` says of a column the model closed
_SECTION = "generated_measures"
_LOG = logging.getLogger(__name__)
_provider: Callable[[], Any] | None = None
_memory: Path | None = None
_here = threading.local()  # `asking`: this thread's own way to ask (the learning, which gives way to people)
_writing = threading.RLock()


class GaveWay(RuntimeError):
    """People are waiting for the model: the scan stops here; what is answered is kept and not asked again."""


@contextlib.contextmanager
def asking(ask: Callable[[str, str, Mapping[str, Any], int], Any]) -> Iterator[None]:
    """`ask(prompt, system, schema, max_tokens)`: the reply, or None when people need the model (raises `GaveWay`)."""
    _here.ask = ask
    try:
        yield
    finally:
        _here.ask = None


def set_provider(provider: Callable[[], Any] | None, memory: Path | None = None) -> None:
    """`provider()`: the tested model adapter or None. `memory`: the folder that keeps the names of closed columns."""
    global _provider, _memory
    _provider, _memory = provider, memory


def shape(value: str, limit: int) -> str:
    """The form of a text: capitals A, small letters a, digits 9, a run of one of them written once with "+"."""
    form = "".join("9" if ch.isdigit() else "A" if ch.isupper() else "a" if ch.isalpha() else ch for ch in value.strip())
    return re.sub(r"([Aa9])\1+", r"\1+", form)[:limit]


def _schema(names: Sequence[str], length: int) -> dict[str, Any]:
    one = {"type": "object", "additionalProperties": False, "required": ["reason", "answer"], "properties": {
        "reason": {"type": "string", "maxLength": length}, "answer": {"type": "string", "enum": [ONE_PERSON, GROUP, THING, UNSURE]}}}
    return {"type": "object", "additionalProperties": False, "required": list(names), "properties": {n: one for n in names}}


def _describe(table: Any, wanted: Sequence[Any], values: Mapping[tuple[str, str, str], Sequence[Any]], persons_table: bool,
              shared: Sequence[str], get: Callable[[str], Any]) -> str:
    lines = [f"Table: {table.name} ({table.row_count or 0} rows)",
             "All columns: " + ", ".join(c.name for c in table.columns)]
    if persons_table:
        lines.append("Each row of this table is one person.")
    if shared:
        lines.append("Rows of this table belong to persons of another table, by: " + ", ".join(shared))
    lines.append("Columns to judge (name | type | different values | filled | forms of values, A/a letters, 9 digits):")
    for c in wanted:
        said = [v for v in values.get((table.schema_name, table.name, c.name), ()) if isinstance(v, str) and v.strip()]
        forms = Counter(shape(v, int(get("person_model_shape_length"))) for v in said).most_common(int(get("person_model_shapes")))
        filled = "?" if c.fill_rate is None else f"{round(100 * c.fill_rate)}%"
        lines.append(f"{c.name} | {c.type_name} | {c.distinct_count} | {filled} | " + "  ".join(f for f, _ in forms))
    return "\n".join(lines)


def _mark(table: Any, column: Any, get: Callable[[str], Any]) -> str:
    """One question per column, asked once: an answer must not change because other columns, rows or counts did."""
    held = [str(get("person_model_prompt")), table.schema_name, table.name, column.name, column.type_name]
    return hashlib.sha256(json.dumps(held).encode("utf-8")).hexdigest()


def _ask(adapter: Any, prompt: str, names: Sequence[str], get: Callable[[str], Any]) -> dict[str, str]:
    system, schema = str(get("person_model_prompt")), _schema(names, int(get("person_model_reason_length")))
    tokens = len(names) * int(get("person_model_tokens_per_column"))
    own = getattr(_here, "ask", None)
    if own is not None:
        parsed = own(prompt, system, schema, tokens)
        if parsed is None:
            raise GaveWay
    else:
        parsed = adapter.complete_json(
            prompt, set(names), system_prompt=system, schema_name="column_persons", schema=schema, retry_limit=1,
            max_tokens=tokens, call_timeout_sec=float(get("person_model_timeout_seconds")),
            template_args={"enable_thinking": False})["parsed"]
    return {n: str(parsed[n].get("answer")) for n in names if isinstance(parsed.get(n), Mapping)}


def _state() -> dict[str, Any]:
    try:
        held = json.loads(_memory.read_text(encoding="utf-8")) if _memory and _memory.is_file() else {}
    except (OSError, ValueError):
        held = {}
    held = held if isinstance(held, dict) else {}
    return {"closed": set(held.get("closed") or ()), "answers": dict(held.get("answers") or {}),
            "admin": dict(held.get("admin") or {}), "by_model": bool(held.get("by_model"))}


def _keep(state: Mapping[str, Any]) -> None:
    if not _memory:
        return
    try:
        with _writing:
            part = _memory.with_suffix(".part")
            part.write_text(json.dumps({**state, "closed": sorted(state["closed"])}), encoding="utf-8")
            os.replace(part, _memory)
    except OSError as error:
        _LOG.warning("column_model_memory error_type=%s", type(error).__name__)


def ready() -> bool:
    return _provider is not None and _provider() is not None


def by_rules_only(service: ConfigService) -> bool:
    """The last scan was judged without the model although one belongs to this app."""
    return _provider is not None and bool(service.engine_setting(_SECTION, "person_model_enabled")) and not _state()["by_model"]


def decided(column: str) -> str:
    """What the admin said of `schema.table.column`: "open", "closed" or "" (nothing yet)."""
    return str(_state()["admin"].get(column, ""))


def decide(columns: Sequence[str], one_person: bool) -> None:
    """The admin's answer for the columns of one table the model could not tell; every later scan follows it."""
    with _writing:
        state = _state()
        state["admin"].update(dict.fromkeys(columns, "closed" if one_person else "open"))
        if not one_person:
            state["closed"] -= set(columns)
        _keep(state)


def close_more(at: Mapping[tuple[str, str], Any], values: Mapping[tuple[str, str, str], Sequence[Any]],
               persons: set[tuple[str, str]], pointing: Sequence[tuple[Any, Any]], keys: set[tuple[str, str, str]],
               service: ConfigService) -> None:
    """Writes `ColumnInfo.person` of columns the rules left open: `model_person` (about one person) or, in a table that is or
    points at persons, `model_unsure`. Never removes what is there."""
    get = lambda key: service.engine_setting(_SECTION, key)  # noqa: E731
    if _provider is None or not get("person_model_enabled"):
        return
    adapter = _provider()
    state = _state()
    told = True  # every column that needed the model got its answer
    settings = gm.Settings.read(service)
    repeat, batch = int(get("person_list_repeat")), int(get("person_model_columns_per_call"))

    def close(c: Any, why: str) -> None:
        c.person, c.cleared, c.crowd = why, False, False

    for place, t in at.items():
        points = place in persons or any(a[:2] == place and b[:2] in persons for a, b in pointing)
        shared = [a[2] for a, b in pointing if a[:2] == place and b[:2] in persons]
        wanted = []
        for c in t.columns:
            if c.sensitive or c.unreadable or (*place, c.name) in keys or gm.is_personal(
                    c.name, settings, t.name, c.about_a_person, c.cleared):
                continue
            name = ".".join((*place, c.name))
            if state["admin"].get(name) == "open":
                continue
            if state["admin"].get(name) == "closed" or name in state["closed"] and _mark(t, c, get) not in state["answers"]:
                close(c, CLOSED)
                continue
            said = any(isinstance(v, str) and v.strip() for v in values.get((*place, c.name), ()))
            filled = (t.row_count or 0) * (c.fill_rate if c.fill_rate is not None else 1)
            # a few values each shared by many rows of many is a list: no single person is told by it
            few = bool(c.distinct_count) and c.distinct_count <= int(get("person_list_max_values")) \
                and c.distinct_count * repeat <= filled
            if said and not few:
                wanted.append(c)
        answers = {c.name: state["answers"][m] for c in wanted if (m := _mark(t, c, get)) in state["answers"]}
        fresh = [c for c in wanted if c.name not in answers]
        if adapter is None:
            told = told and not fresh
            fresh = []
        for start in range(0, len(fresh), batch):
            part = fresh[start:start + batch]
            try:
                found = _ask(adapter, _describe(t, part, values, place in persons, shared, get), [c.name for c in part], get)
            except (EgressBlockedError, GaveWay):
                raise
            except Exception as error:  # noqa: BLE001 - no answer: what the rules said stays
                _LOG.warning("column_model_failed error_type=%s", type(error).__name__)
                answers.update({c.name: UNSURE for c in part})
                told = False
                continue
            for c in part:
                answers[c.name] = found.get(c.name, UNSURE)
                state["answers"][_mark(t, c, get)] = answers[c.name]
            _keep(state)  # at once: a scan that gives way goes on after this part
        for c in wanted:
            if answers.get(c.name) == ONE_PERSON:
                close(c, CLOSED)
                state["closed"].add(".".join((*place, c.name)))
            elif answers.get(c.name) == UNSURE and points:
                close(c, DOUBTED)
    state["by_model"] = told
    _keep(state)
