"""person9: after a Build the local model reads, one table at a time, the table's name, its column names, types and a few SHAPES
of values (letters and digits replaced: never a value) and says which of the columns the rules LEFT OPEN tell about one person.
Only a text that is no key, no date, no figure and no short list of repeating values is asked, each column once. What it finds
goes to the admin: listed to look at, or - with the admin's switch on - closed at once by the ordinary "Keep hidden" decision,
which one button takes back. It never opens a column and no Build waits for it."""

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
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService

ONE_PERSON, GROUP, THING, UNSURE = "one_person", "shared_group", "thing", "unsure"
# what became of a find: listed only, closed by the app, or decided by the admin
SUGGESTED, CLOSED, OPENED, DISMISSED = "suggested", "closed", "opened", "dismissed"
BY_AI = "AI"  # who made the decision that closed a column
_SECTION = "generated_measures"
_LOG = logging.getLogger(__name__)
_provider: Callable[[], Any] | None = None
_memory: Path | None = None
_here = threading.local()  # `collecting`: this thread's scan notes what could be asked
_writing = threading.RLock()


def set_provider(provider: Callable[[], Any] | None, memory: Path | None = None) -> None:
    """`provider()`: the tested model adapter or None. `memory`: the file that keeps the answers and what became of them."""
    global _provider, _memory
    _provider, _memory = provider, memory


def ready(service: ConfigService) -> bool:
    return (_provider is not None and bool(service.engine_setting(_SECTION, "person_model_enabled"))
            and _provider() is not None)


@contextlib.contextmanager
def collecting() -> Iterator[list[dict[str, Any]]]:
    """Every scan of this thread notes, per table, the columns the model may be asked about."""
    _here.found = found = []
    try:
        yield found
    finally:
        _here.found = None


def shape(value: str, limit: int) -> str:
    """The form of a text: capitals A, small letters a, digits 9, a run of one of them written once with "+"."""
    form = "".join("9" if ch.isdigit() else "A" if ch.isupper() else "a" if ch.isalpha() else ch for ch in value.strip())
    return re.sub(r"([Aa9])\1+", r"\1+", form)[:limit]


def gather(at: Mapping[tuple[str, str], Any], values: Mapping[tuple[str, str, str], Sequence[Any]],
           persons: set[tuple[str, str]], pointing: Sequence[tuple[Any, Any]], keys: set[tuple[str, str, str]],
           service: ConfigService, read: Callable[[Any, Sequence[str], int], Sequence[Mapping[str, Any]]] | None) -> None:
    """Notes what could be asked (nothing unless `collecting`): changes no column."""
    out = getattr(_here, "found", None)
    if out is None:
        return
    get = lambda key: service.engine_setting(_SECTION, key)  # noqa: E731
    settings = gm.Settings.read(service)
    repeat, short = int(get("person_list_repeat")), int(get("person_list_max_values"))
    date_text, most = re.compile(str(get("person_date_pattern"))), int(get("person_key_rows"))
    keyed = keys | {a for a, _ in pointing}
    for place, t in at.items():
        rows = t.row_count or 0
        if not rows and read is not None and t.columns:  # a long table the catalogue could not count
            first = next((c.name for c in t.columns if not c.sensitive and not c.unreadable), "")
            rows = len(list(read(t, [first], most))) if first else 0
        unique = {c for key in (t.unique_keys or ()) if len(key) == 1 for c in key}
        wanted = []
        for c in t.columns:
            said = [v.strip() for v in values.get((*place, c.name), ()) if isinstance(v, str) and v.strip()]
            if (not said or c.sensitive or c.coded or c.unreadable or (*place, c.name) in keyed or c.name in unique
                    or mg.is_numeric_type(c.type_name) or gm.base_type(c.type_name) in settings.time_types
                    or c.date_form or c.type_inferred or c.looks in (gm.DATE_NUMBER, "number_text")
                    or sum(bool(date_text.match(v)) for v in said) * 2 >= len(said)
                    or gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)):
                continue
            filled = rows * (c.fill_rate if c.fill_rate is not None else 1)
            distinct = c.distinct_count or 0
            # a few values that come back: a list, and no single person is told by it
            if distinct and (distinct * repeat <= filled or distinct <= short and distinct < filled):
                continue
            forms = Counter(shape(v, int(get("person_model_shape_length"))) for v in said)
            wanted.append({"name": c.name, "type": str(c.type_name), "distinct": distinct,
                           "filled": None if c.fill_rate is None else round(100 * c.fill_rate),
                           "forms": [f for f, _ in forms.most_common(int(get("person_model_shapes")))]})
        if wanted:
            out.append({"schema": t.schema_name, "table": t.name, "rows": rows, "all": [c.name for c in t.columns],
                        "persons": place in persons,
                        "shared": [a[2] for a, b in pointing if a[:2] == place and b[:2] in persons], "columns": wanted})


def _schema(names: Sequence[str], length: int) -> dict[str, Any]:
    one = {"type": "object", "additionalProperties": False, "required": ["reason", "answer"], "properties": {
        "reason": {"type": "string", "maxLength": length}, "answer": {"type": "string", "enum": [ONE_PERSON, GROUP, THING, UNSURE]}}}
    return {"type": "object", "additionalProperties": False, "required": list(names), "properties": {n: one for n in names}}


def _prompt(item: Mapping[str, Any], columns: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"Table: {item['table']} ({item['rows']} rows)", "All columns: " + ", ".join(item["all"])]
    if item["persons"]:
        lines.append("Each row of this table is one person.")
    if item["shared"]:
        lines.append("Rows of this table belong to persons of another table, by: " + ", ".join(item["shared"]))
    lines.append("Columns to judge (name | type | different values | filled | forms of values, A/a letters, 9 digits):")
    for c in columns:
        filled = "?" if c["filled"] is None else f"{c['filled']}%"
        lines.append(f"{c['name']} | {c['type']} | {c['distinct']} | {filled} | " + "  ".join(c["forms"]))
    return "\n".join(lines)


def _mark(item: Mapping[str, Any], column: Mapping[str, Any], service: ConfigService) -> str:
    """One question per column: its answer must not change because other columns, rows or counts did."""
    held = [str(service.engine_setting(_SECTION, "person_model_prompt")), item["schema"], item["table"], column["name"],
            column["type"]]
    return hashlib.sha256(json.dumps(held).encode("utf-8")).hexdigest()


def judge_table(item: Mapping[str, Any], service: ConfigService,
                ask: Callable[[str, str, Mapping[str, Any], int], Any]) -> dict[str, str] | None:
    """column -> answer for one gathered table; only columns without a kept answer are asked. `ask(prompt, system, schema,
    max_tokens)`: the reply, or None when people need the model (then None: go on later)."""
    get = lambda key: service.engine_setting(_SECTION, key)  # noqa: E731
    held = _state()["answers"]
    answers = {c["name"]: held[m] for c in item["columns"] if (m := _mark(item, c, service)) in held}
    fresh = [c for c in item["columns"] if c["name"] not in answers]
    batch = int(get("person_model_columns_per_call"))
    for start in range(0, len(fresh), batch):
        part = fresh[start:start + batch]
        names = [c["name"] for c in part]
        reply = ask(_prompt(item, part), str(get("person_model_prompt")),
                    _schema(names, int(get("person_model_reason_length"))),
                    len(part) * int(get("person_model_tokens_per_column")))
        if reply is None:
            return None
        said = {c["name"]: str(reply[c["name"]].get("answer")) for c in part if isinstance(reply.get(c["name"]), Mapping)}
        answers.update(said)
        with _writing:
            state = _state()
            state["answers"].update({_mark(item, c, service): said[c["name"]] for c in part if c["name"] in said})
            _keep(state)
    return answers


def _state() -> dict[str, Any]:
    try:
        held = json.loads(_memory.read_text(encoding="utf-8")) if _memory and _memory.is_file() else {}
    except (OSError, ValueError):
        held = {}
    held = held if isinstance(held, dict) else {}
    return {key: dict(held.get(key) or {}) for key in ("answers", "judged", "found")}


def _keep(state: Mapping[str, Any]) -> None:
    if not _memory:
        return
    try:
        part = _memory.with_suffix(".part")
        part.write_text(json.dumps(state), encoding="utf-8")
        os.replace(part, _memory)
    except OSError as error:
        _LOG.warning("column_model_memory error_type=%s", type(error).__name__)


def found(source: str) -> dict[str, dict[str, Any]]:
    """subject (plan table.column) -> {"table", "column", "answer", "state"} of one data source."""
    return dict(_state()["found"].get(source) or {})


def note(source: str, subject: str, **what: Any) -> None:
    with _writing:
        state = _state()
        held = state["found"].setdefault(source, {})
        held[subject] = {**held.get(subject, {}), **what}
        _keep(state)


def judged(source: str, structure: str) -> bool:
    return _state()["judged"].get(source) == structure


def set_judged(source: str, structure: str) -> None:
    with _writing:
        state = _state()
        state["judged"][source] = structure
        _keep(state)


def by_rules_only(source: str, service: ConfigService) -> bool:
    """A model belongs to this app and has not yet looked at this source."""
    return (_provider is not None and bool(service.engine_setting(_SECTION, "person_model_enabled"))
            and source not in _state()["judged"])
