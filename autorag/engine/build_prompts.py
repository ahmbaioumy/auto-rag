"""The Build's instructions for the AI (editable, with reset), its settings and the reply schemas."""
from __future__ import annotations

import copy
import json
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

from autorag.engine.build_contract import ColumnReply, QuestionWording, TableReply, TextLinkReply, TextReply
from autorag.engine.config import SETTINGS_FILE

KINDS = ("read_table", "read_text", "connect_columns", "connect_text", "question_wording")
COMMON = "common"


@cache
def _config() -> dict[str, Any]:
    text = SETTINGS_FILE.read_text(encoding="utf-8")
    return yaml.safe_load(text)["build"]


def settings(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Every Build setting as name -> value; `overrides` are what the admin changed."""
    values = {name: entry["default"] for name, entry in _config().items()}
    unknown = set(overrides or {}) - set(values)
    if unknown:
        raise ValueError("unknown_build_setting")
    values.update(overrides or {})
    return values


@cache
def texts() -> dict[str, str]:
    return yaml.safe_load(files("autorag").joinpath("ui", "strings.proposal.yaml").read_text(encoding="utf-8"))


class Instructions:
    """Start values are files; the admin's own wording is kept in one JSON file and `reset` removes it.
    The checks of the app are code and cannot be changed here."""

    def __init__(self, override_file: Path | None = None, prompt_loader: Callable[[str], str] | None = None):
        self.override_file = Path(override_file) if override_file is not None else None
        self.prompt_loader = prompt_loader

    def _own(self) -> dict[str, str]:
        if self.override_file is None or not self.override_file.is_file():
            return {}
        return json.loads(self.override_file.read_text(encoding="utf-8"))

    @staticmethod
    def start_value(kind: str) -> str:
        if kind != COMMON and kind not in KINDS:
            raise ValueError("unknown_instruction")
        return files("autorag").joinpath("config", "prompts", f"build_{kind}.md").read_text(encoding="utf-8").strip()

    def get(self, kind: str) -> str:
        if self.prompt_loader is not None and kind != COMMON:
            if kind not in KINDS:
                raise ValueError("unknown_instruction")
            return self.prompt_loader("build_" + kind + "_prompt")
        start = self.start_value(kind)
        return self._own().get(kind) or start

    def set(self, kind: str, text: str) -> None:
        self.start_value(kind)
        if self.override_file is None or not text.strip():
            raise ValueError("instruction_not_saved")
        own = self._own()
        own[kind] = text.strip()
        self.override_file.parent.mkdir(parents=True, exist_ok=True)
        self.override_file.write_text(json.dumps(own, ensure_ascii=False), encoding="utf-8")

    def reset(self, kind: str) -> None:
        self.start_value(kind)
        own = self._own()
        if own.pop(kind, None) is not None:
            self.override_file.write_text(json.dumps(own, ensure_ascii=False), encoding="utf-8")

    def system(self, kind: str) -> str:
        return self.get(COMMON) + "\n\n" + self.get(kind)


_MODELS = {"read_table": TableReply, "read_text": TextReply, "connect_columns": ColumnReply,
           "connect_text": TextLinkReply, "question_wording": QuestionWording}


def _enum(values) -> dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def _by_relation(one: dict[str, Any], targets, defs: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A match names its candidate and may give a conversion; anything else has neither."""
    same, other = copy.deepcopy(one), copy.deepcopy(one)
    same["properties"]["relation"] = _enum(["same"])
    same["properties"]["target"] = _enum(targets)
    other["properties"]["relation"] = _enum(["different", "unknown"])
    other["properties"]["target"] = {"type": "null"}
    none = copy.deepcopy(defs["TransformAssertion"])
    none["properties"]["value"] = {"type": "null"}
    none["properties"]["evidence"] = {"type": "array", "items": {"$ref": "#/$defs/EvidenceQuote"}, "maxItems": 0}
    none["properties"]["unknown_reason"] = {"type": "string", "maxLength": 80}
    other["properties"]["transform"] = none
    return [same, other]


def schema(kind: str, call: Mapping[str, Any]) -> dict[str, Any]:
    """The JSON schema of the reply model, narrowed to the handles of exactly this call.

    `call`: slice, items (handles in order), evidence (handles); read_table: detail item -> (subject, field);
    connect_columns: detail item -> (source, targets); connect_text: detail item -> (statement, target)."""
    result = copy.deepcopy(_MODELS[kind].model_json_schema())
    if kind == "question_wording":
        result["properties"]["question"] = _enum([call["slice"]])
        return result
    defs = result["$defs"]
    items, evidence = list(call["items"]), list(call["evidence"])
    result["properties"]["slice"] = _enum([call["slice"]])
    if kind in ("read_table", "connect_columns"):  # the line is named by its handle; repeating its text costs time
        defs["EvidenceQuote"]["properties"]["quote"] = {"type": "null"}
    result["properties"]["remaining"] = {"type": "array", "items": _enum(items), "maxItems": len(items)}
    defs["EvidenceQuote"]["properties"]["ref"] = _enum(evidence)
    for name in ("Assertion", "TransformAssertion"):
        if name in defs:
            defs[name]["properties"]["evidence"]["maxItems"] = 3
    listing = result["properties"]["items"]
    listing["maxItems"] = len(items)
    base_name = {"read_table": "TableItem", "read_text": "TextItem", "connect_columns": "ColumnItem",
                 "connect_text": "TextLinkItem"}[kind]
    base = defs[base_name]
    if kind == "read_text":
        base["properties"]["item"] = _enum(items)
        base["properties"]["statements"]["maxItems"] = 4
        return result
    variants = []
    for handle in items:
        one = copy.deepcopy(base)
        props = one["properties"]
        props["item"] = _enum([handle])
        if kind == "read_table":
            subject, field = call["detail"][handle]
            props["subject"], props["field"] = _enum([subject]), _enum([field])
            assertion = copy.deepcopy(defs["Assertion"])
            if field == "identity":
                value = {"type": "array", "items": _enum(call["columns"]), "minItems": 1, "maxItems": len(call["columns"])}
            elif field == "row_kind":
                value = _enum(["event", "snapshot", "cumulative"])
            else:
                value = {"type": "string", "maxLength": 120}
            assertion["properties"]["value"] = {"anyOf": [value, {"type": "null"}]}
            if subject in call["columns"]:  # one line says what a column is; the same handle again costs time
                assertion["properties"]["evidence"]["maxItems"] = 1
            props["assertion"] = assertion
        elif kind == "connect_columns":
            source, targets = call["detail"][handle]
            props["source"] = _enum([source])
            variants.append({"anyOf": _by_relation(one, targets, defs)})
            continue
        else:
            statement, target = call["detail"][handle]
            props["statement"], props["target"] = _enum([statement]), _enum([target])
            # the app asks on the relation alone: words about it are not read, so none are written
            unasked = copy.deepcopy(defs["Assertion"])
            unasked["properties"]["value"] = {"type": "null"}
            unasked["properties"]["evidence"] = {"type": "array", "items": {"$ref": "#/$defs/EvidenceQuote"}, "maxItems": 0}
            unasked["properties"]["unknown_reason"] = _enum(["not asked"])
            props["applicability"], props["explanation"] = unasked, unasked
        variants.append(one)
    if kind == "connect_columns":
        # what a code stands for is read by the app from the data itself, never proposed here
        defs["Transform"]["properties"]["codes"] = {"type": "array", "items": {"$ref": "#/$defs/TransformCode"}, "maxItems": 0}
        # one place per column, in order: a model cannot answer a column twice (once per candidate) or leave one out
        result["properties"]["items"] = {"type": "array", "prefixItems": variants, "minItems": len(items), "maxItems": len(items)}
        result["properties"]["remaining"] = {"type": "array", "items": _enum(items), "maxItems": 0}
    else:
        listing["items"] = {"anyOf": variants}
    del defs[base_name]
    return result


def figures_instruction() -> str:
    """The one instruction for the list "Your business figures" (business_figures): the reply's form is its schema."""
    return files("autorag").joinpath("config", "prompts", "build_figures.md").read_text(encoding="utf-8").strip()
