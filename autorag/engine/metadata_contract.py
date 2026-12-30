"""Strict, source independent contract for descriptive metadata exchange."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


_CONTRACT_STRING_KEYS = {
    "item_name_required": "METADATA-CONTRACT-ITEM-NAME-REQUIRED",
    "identity_required": "METADATA-CONTRACT-IDENTITY-REQUIRED",
    "unicode_scalar_required": "METADATA-CONTRACT-UNICODE-SCALAR-REQUIRED",
    "taken_text_required": "METADATA-CONTRACT-TAKEN-TEXT-REQUIRED",
    "no_text_on_other_actions": "METADATA-CONTRACT-NO-TEXT-ON-OTHER-ACTIONS",
    "duplicate_decision_field": "METADATA-CONTRACT-DUPLICATE-DECISION-FIELD",
    "item_id_required": "METADATA-CONTRACT-ITEM-ID-REQUIRED",
    "invalid_comparison_hash": "METADATA-CONTRACT-INVALID-COMPARISON-HASH",
}


def _contract_message(key: str) -> str:
    from autorag.engine.loop_string_values import load
    return load()[_CONTRACT_STRING_KEYS[key]]


class StrictMetadataModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class MetadataField(StrictMetadataModel):
    value: str | None
    approved: bool


class MetadataEntry(StrictMetadataModel):
    item_id: str
    source: str
    place: str
    content_revision: str
    kind: Literal["TABLE", "TEXT", "RULES"]
    value_type: str | None
    item: MetadataField
    description: MetadataField
    example: MetadataField
    example_kind: Literal["sample", "quote", "worked_result", "admin_own"] | None
    unit: MetadataField
    code_meanings: MetadataField
    other_names: MetadataField
    state: Literal["proposal", "confirmed", "admin"]
    origin: Literal["source", "ai", "admin"]
    private: bool

    @model_validator(mode="after")
    def item_name_present(self):
        if self.item.value is None or not self.item.value.strip():
            raise ValueError(_contract_message("item_name_required"))
        return self

    @field_validator("item_id", "source", "place", "content_revision")
    @classmethod
    def nonempty_identity(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(_contract_message("identity_required"))
        return value

    @field_validator("item", "description", "example", "unit", "code_meanings", "other_names")
    @classmethod
    def valid_unicode(cls, value: MetadataField) -> MetadataField:
        for text in (value.value,):
            if text is not None and any(0xD800 <= ord(char) <= 0xDFFF for char in text):
                raise ValueError(_contract_message("unicode_scalar_required"))
        return value


class MetadataDecision(StrictMetadataModel):
    field_name: Literal["description", "example", "unit", "code_meanings", "other_names"]
    state: Literal["taken", "kept_old", "undecided", "cleared"]
    value: str | None

    @model_validator(mode="after")
    def action_value_matches(self):
        if self.state == "taken" and (self.value is None or self.value == ""):
            raise ValueError(_contract_message("taken_text_required"))
        if self.state in {"kept_old", "undecided", "cleared"} and self.value is not None:
            raise ValueError(_contract_message("no_text_on_other_actions"))
        return self


class MetadataRowDecision(StrictMetadataModel):
    item_id: str
    comparison_hash: str
    fields: tuple[MetadataDecision, ...]

    @model_validator(mode="after")
    def fields_are_unique(self):
        names = tuple(field.field_name for field in self.fields)
        if len(names) != len(set(names)):
            raise ValueError(_contract_message("duplicate_decision_field"))
        if not self.item_id.strip():
            raise ValueError(_contract_message("item_id_required"))
        return self

    @field_validator("comparison_hash")
    @classmethod
    def valid_hash(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError(_contract_message("invalid_comparison_hash"))
        return value


def comparison_hash(payload: object) -> str:
    """Hash a deterministic JSON representation used to bind admin decisions."""
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def structural_content_revision(*, kind: str, item: str, place: str, value_type: str | None) -> str:
    """Bind identity continuity to structure only; examples and daily data are excluded."""
    return comparison_hash({"kind": kind, "item": item, "place": place, "value_type": value_type})
