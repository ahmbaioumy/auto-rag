"""The boundary of a live calculation: what goes in (the map and packages of the Build), what comes out."""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any

import yaml

from autorag.engine.source_package import Envelope


class LiveRefusal(Exception):
    """No figure. `code` is the machine reason, the text is the sentence for the user."""

    def __init__(self, code: str, sentence: str):
        super().__init__(sentence)
        self.code = code


def refusal(code: str, **values: object) -> LiveRefusal:
    path = files("autorag").joinpath("engine", "live_strings.proposal.yaml")
    sentence = yaml.safe_load(path.read_text(encoding="utf-8"))["refusals"][code]
    return LiveRefusal(code, sentence.format(**values))


@dataclass(frozen=True)
class SourceColumn:
    name: str
    native: str  # the type as the server names it
    precision: int | None
    scale: int | None


@dataclass(frozen=True)
class SourceTable:
    """One table as the Build read it: taken from its package, never written by hand."""

    table_id: str
    source_id: str
    name: str
    columns: dict[str, SourceColumn]  # column id -> column, every column of the table


def tables_of(packages: Sequence[Envelope]) -> dict[str, SourceTable]:
    out = {}
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        out[package.resource_id] = SourceTable(
            package.resource_id, package.source_id, str(package.payload.table.name),
            {c.resource.id: SourceColumn(str(c.resource.name), c.type.native_name.casefold(), c.type.precision,
                                         c.type.scale) for c in package.payload.columns})
    return out


@dataclass(frozen=True)
class LivePlace:
    """Where one source of the map lives now. Sources with the same `server` (one login) are read by one statement."""

    source: Any  # knowledge_build.KnowledgeSource: connect(allowed tables), network()
    database: str
    server: str


@dataclass(frozen=True)
class LiveAnswer:
    rows: tuple[tuple[tuple[str | None, ...], Any], ...] = ()  # as the published layer gives them: (labels, figure)
    code: str = ""  # "" = a figure was given
    message: str = ""
    note: str = ""  # what the user must be told beside the figure
    read_from: dt.datetime | None = None
    read_to: dt.datetime | None = None
    seconds: float = 0.0
    sql: str = field(default="", repr=False)
    cause: str = field(default="", repr=False)  # for the log and the proof, never shown
