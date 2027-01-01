"""The admin's own values for the settings of the new core: which may be changed, what is allowed, and the file.

`config/core_settings.yaml` is the one list: every setting of SECTIONS stands there once, either as changeable with its
limits or as left out with the reason. The values are kept in a file beside the admin's settings file. That file is read
and checked once per change. A file or a value that cannot be used is never silently dropped: the last good version
(kept beside it) stays in force and the settings pages say so.
"""
from __future__ import annotations

import math
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from autorag.tools.config_loader import own_copy, shared_proof_config, shared_yaml

_CONFIG = Path(__file__).resolve().parents[1] / "config"
_G1 = _CONFIG / "g1_config.yaml"
_RULES = _CONFIG / "core_settings.yaml"
SECTIONS = ("build", "build_route", "web_read", "topic_table", "copy_writer", "generated_measures", "answer", "update",
            "doc_ingest", "doc_retrieval", "chat_history", "metadata_exchange",
            "report_rules", "business_figures")
PROMPTS = ("build_read_table_prompt", "build_read_text_prompt", "build_connect_columns_prompt",
           "build_connect_text_prompt", "build_question_wording_prompt")
LINE_ITEMS, LINE_LETTERS = 12, 100  # a "short list": the app's own limit for what one page can hold


@dataclass(frozen=True)
class Rule:
    section: str
    key: str
    kind: str  # switch | onoff | int | float | choice | multi | lines
    default: Any
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()
    protects: str = ""  # "numbers" or "privacy": a warning, and a second confirmation before a change
    rare: bool = False  # closed under "more"
    scale: float = 1  # the page shows value / scale
    unit: str = ""

    @property
    def dotted(self) -> str:
        return f"{self.section}.{self.key}"


@cache
def rules() -> dict[str, Rule]:
    """dotted name -> rule, in the order of the list."""
    listed = shared_yaml(_RULES)["shown"]
    defaults = shared_proof_config(_G1)
    out: dict[str, Rule] = {}
    for dotted, spec in listed.items():
        section, key = dotted.split(".", 1)
        default = defaults[section][key]
        choices = tuple(spec.get("choices", ()))
        if isinstance(default, bool):
            kind = "switch"
        elif set(choices) == {"on", "off"}:
            kind = "onoff"
        elif isinstance(default, list):
            kind = "multi" if choices else "lines"
        elif choices:
            kind = "choice"
        else:
            kind = "float" if isinstance(default, float) or spec.get("decimal") else "int"
        out[dotted] = Rule(section, key, kind, default, spec.get("min"), spec.get("max"), choices,
                           spec.get("protects", ""), bool(spec.get("rare")), float(spec.get("scale", 1)), spec.get("unit", ""))
    return out


def exact(value: float) -> Decimal:
    """A number as it is written, so that percent and the stored share turn into each other without a rest."""
    return Decimal(repr(value))


def as_shown(rule: Rule, value: float) -> str:
    """A stored number as the page writes it (stored / scale)."""
    return format((exact(value) / exact(rule.scale)).normalize(), "f")


def left_out() -> dict[str, str]:
    """dotted name -> why this setting is not on a page."""
    return {dotted: entry["reason"] for entry in shared_yaml(_RULES)["left_out"] for dotted in entry["settings"]}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def value_allowed(section: str, key: str, value: Any) -> bool:
    if section == "update" and key == "missing_rows_by_table":
        allowed_modes = rules()["update.missing_rows"].choices
        days = rules()["update.missing_rows_keeps_days"]
        return (isinstance(value, dict) and all(
            isinstance(table, str) and bool(table.strip()) and isinstance(choice, dict)
            and set(choice) <= {"mode", "keeps_days", "identity"}
            and ("mode" not in choice or choice["mode"] in allowed_modes)
            and ("keeps_days" not in choice or (isinstance(choice["keeps_days"], int)
                                                  and not isinstance(choice["keeps_days"], bool)
                                                  and days.low <= choice["keeps_days"] <= days.high))
            and ("identity" not in choice or (isinstance(choice["identity"], list)
                                               and all(isinstance(name, str) and bool(name.strip())
                                                       for name in choice["identity"])))
            for table, choice in value.items()))
    rule = rules().get(f"{section}.{key}")
    if rule is None:
        return False
    if rule.kind == "switch":
        return isinstance(value, bool)
    if rule.kind in ("onoff", "choice"):
        return isinstance(value, str) and value in rule.choices
    if rule.kind == "multi":
        return (isinstance(value, list) and bool(value) and all(item in rule.choices for item in value)
                and len(set(value)) == len(value))
    if rule.kind == "lines":
        if not isinstance(value, list) or len(value) > LINE_ITEMS:
            return False
        if rule.default and _number(rule.default[0]):
            return bool(value) and all(_number(item) and item > 0 for item in value)
        return all(isinstance(item, str) and 0 < len(item.strip()) <= LINE_LETTERS for item in value)
    if not _number(value) or (rule.kind == "int" and not isinstance(value, int)):
        return False
    scale = exact(rule.scale)  # the list states the limits as the page shows them
    return exact(rule.low) * scale <= exact(value) <= exact(rule.high) * scale


def default_prompt(key: str) -> str:
    path = shared_proof_config(_G1)["paths"][key]
    return (_CONFIG.parents[1] / str(path)).read_text(encoding="utf-8").strip()


def prompt_allowed(key: str, text: Any) -> bool:
    # The app fills nothing into an instruction: braces in the shipped texts are only examples, so any words are taken.
    return key in PROMPTS and isinstance(text, str) and bool(text.strip())


def options_file(settings_file: Path | str) -> Path:
    return Path(str(settings_file) + str(shared_proof_config(_G1)["paths"]["core_options_suffix"]))


def good_file(path: Path) -> Path:
    return path.with_name(path.name + ".good")


@dataclass(frozen=True)
class State:
    values: dict[str, Any]  # dotted name -> the admin's value; "prompts.<key>" for instructions
    damaged: bool = False  # the whole file cannot be read
    bad: tuple[str, ...] = ()  # dotted names whose saved value cannot be used


def _read(path: Path) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """(usable values, unusable names), or None when the file as a whole cannot be read."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if raw is None:
        return {}, ()
    if not isinstance(raw, dict) or not all(isinstance(group, dict) for group in raw.values()):
        return None
    values, bad = {}, []
    for section, group in raw.items():
        for key, value in group.items():
            ok = prompt_allowed(key, value) if section == "prompts" else value_allowed(section, key, value)
            if ok:
                values[f"{section}.{key}"] = value
            else:
                bad.append(f"{section}.{key}")
    return values, tuple(bad)


def _replace(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".core-options-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


_LOCK = threading.RLock()
_SEEN: dict[Path, tuple[tuple[int, int], State]] = {}


def _signature(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def load(path: Path) -> State:
    """The values in force. No file = no own values."""
    signature = _signature(path)
    if signature is None:
        return State({})
    with _LOCK:
        held = _SEEN.get(path)
        if held is not None and held[0] == signature:
            return held[1]
        found = _read(path)
        last = _read(good_file(path)) if good_file(path).is_file() else None
        last_values = last[0] if last else {}
        if found is None:
            state = State(last_values, damaged=True)
        else:
            values, bad = found
            state = State({**{name: last_values[name] for name in bad if name in last_values}, **values}, bad=bad)
            if not bad:
                try:
                    text = path.read_text(encoding="utf-8")
                    if not good_file(path).is_file() or good_file(path).read_text(encoding="utf-8") != text:
                        _replace(good_file(path), text)
                except OSError:
                    pass  # the folder cannot be written now: the file itself is still in force
        _SEEN[path] = (signature, state)
        return state


def saved(path: Path, dotted: str) -> tuple[bool, Any]:
    values = load(path).values
    return (True, own_copy(values[dotted])) if dotted in values else (False, None)


def write(path: Path, changes: dict[str, Any]) -> None:
    """`changes`: dotted name -> new value, or None for "back to recommended". Every value was checked by the caller."""
    with _LOCK:
        state = load(path)
        if (state.damaged or state.bad) and path.is_file():
            path.with_name(path.name + ".damaged").write_bytes(path.read_bytes())  # what was there is kept
        values = dict(state.values)
        for dotted, value in changes.items():
            if value is None:
                values.pop(dotted, None)
            else:
                values[dotted] = value
        raw: dict[str, dict[str, Any]] = {}
        for dotted, value in values.items():
            section, key = dotted.split(".", 1)
            raw.setdefault(section, {})[key] = value
        _replace(path, yaml.safe_dump(raw, sort_keys=True, allow_unicode=True))
        _SEEN.pop(path, None)
        load(path)
