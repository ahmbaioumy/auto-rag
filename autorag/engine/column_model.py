"""person6: at Build the local model reads one table's name, its column names, types and a few SHAPES of values (letters and
digits replaced: never a value) and says per column what it is about. It may CLOSE a column the rules left open, never open one.
Without a provider nothing happens. A column it closed once stays closed (names only, kept in a small file), so an update while
the model is not answering opens nothing."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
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


def _ask(adapter: Any, prompt: str, names: Sequence[str], get: Callable[[str], Any]) -> dict[str, str]:
    result = adapter.complete_json(
        prompt, set(names), system_prompt=str(get("person_model_prompt")), schema_name="column_persons",
        schema=_schema(names, int(get("person_model_reason_length"))), retry_limit=1,
        max_tokens=len(names) * int(get("person_model_tokens_per_column")),
        call_timeout_sec=float(get("person_model_timeout_seconds")), template_args={"enable_thinking": False})
    parsed = result["parsed"]
    return {n: str(parsed[n].get("answer")) for n in names if isinstance(parsed.get(n), Mapping)}


def _kept() -> set[str]:
    try:
        return set(json.loads(_memory.read_text(encoding="utf-8"))) if _memory and _memory.is_file() else set()
    except (OSError, ValueError):
        return set()


def close_more(at: Mapping[tuple[str, str], Any], values: Mapping[tuple[str, str, str], Sequence[Any]],
               persons: set[tuple[str, str]], pointing: Sequence[tuple[Any, Any]], keys: set[tuple[str, str, str]],
               service: ConfigService) -> None:
    """Writes `ColumnInfo.person` of columns the rules left open: `model_person` (about one person) or, in a table that is or
    points at persons, `model_unsure`. Never removes what is there."""
    get = lambda key: service.engine_setting(_SECTION, key)  # noqa: E731
    if _provider is None or not get("person_model_enabled"):
        return
    adapter = _provider()
    memory = _kept()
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
            if ".".join((*place, c.name)) in memory:
                close(c, CLOSED)
                continue
            said = any(isinstance(v, str) and v.strip() for v in values.get((*place, c.name), ()))
            filled = (t.row_count or 0) * (c.fill_rate if c.fill_rate is not None else 1)
            # a few values each shared by many rows of many is a list: no single person is told by it
            few = bool(c.distinct_count) and c.distinct_count <= int(get("person_list_max_values")) \
                and c.distinct_count * repeat <= filled
            if said and not few:
                wanted.append(c)
        if adapter is None or not wanted:
            continue
        for start in range(0, len(wanted), batch):
            part = wanted[start:start + batch]
            try:
                answers = _ask(adapter, _describe(t, part, values, place in persons, shared, get), [c.name for c in part], get)
            except EgressBlockedError:
                raise
            except Exception as error:  # noqa: BLE001 - no answer: what the rules said stays
                _LOG.warning("column_model_failed error_type=%s", type(error).__name__)
                answers = {c.name: UNSURE for c in part}
            for c in part:
                said_of = answers.get(c.name, UNSURE)
                if said_of == ONE_PERSON:
                    close(c, CLOSED)
                    memory.add(".".join((*place, c.name)))
                elif said_of == UNSURE and points:
                    close(c, DOUBTED)
    if _memory and memory:
        try:
            _memory.write_text(json.dumps(sorted(memory)), encoding="utf-8")
        except OSError as error:
            _LOG.warning("column_model_memory error_type=%s", type(error).__name__)
